"""Complexidade Ciclomática (McCabe).

Pelo enunciado, conta-se apenas if / if-else / if-else-if-else. Cada `if`
encontrado (incluindo `else if`, que em Java é um IfStatement aninhado dentro
do else_statement) soma 1 à complexidade do método. A base é 1.

Escala de risco adotada (referência clássica de McCabe):
    1-10  : Baixo
   11-20  : Moderado
   21-50  : Alto
    >50   : Muito Alto (intestável)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import javalang

log = logging.getLogger(__name__)


@dataclass
class MethodComplexity:
    file: str
    class_name: str
    method: str
    complexity: int

    @property
    def risk(self) -> str:
        return classify_risk(self.complexity)


@dataclass
class FileComplexity:
    file: str
    methods: list[MethodComplexity]

    @property
    def total(self) -> int:
        return sum(m.complexity for m in self.methods)

    @property
    def max_method(self) -> int:
        return max((m.complexity for m in self.methods), default=0)

    @property
    def avg_method(self) -> float:
        return (self.total / len(self.methods)) if self.methods else 0.0


def classify_risk(score: int) -> str:
    if score <= 10:
        return "baixo"
    if score <= 20:
        return "moderado"
    if score <= 50:
        return "alto"
    return "muito_alto"


def analyze(java_files: Iterable[Path], repo_root: Path) -> list[FileComplexity]:
    """Calcula a complexidade ciclomática de cada método de cada arquivo."""
    results: list[FileComplexity] = []
    for file_path in java_files:
        try:
            source = file_path.read_text(encoding="utf-8", errors="replace")
            tree = javalang.parse.parse(source)
        except (javalang.parser.JavaSyntaxError, javalang.tokenizer.LexerError, Exception) as exc:
            log.warning("Falha ao parsear %s: %s", file_path, exc)
            continue

        methods: list[MethodComplexity] = []
        rel = str(file_path.relative_to(repo_root))

        for _, type_decl in tree.filter(javalang.tree.ClassDeclaration):
            methods.extend(_methods_of(type_decl, rel))
        for _, type_decl in tree.filter(javalang.tree.InterfaceDeclaration):
            methods.extend(_methods_of(type_decl, rel))
        for _, type_decl in tree.filter(javalang.tree.EnumDeclaration):
            methods.extend(_methods_of(type_decl, rel))

        results.append(FileComplexity(file=rel, methods=methods))
    return results


def _methods_of(type_decl, rel_file: str) -> list[MethodComplexity]:
    out: list[MethodComplexity] = []
    for method in getattr(type_decl, "methods", []) or []:
        score = _method_complexity(method)
        out.append(MethodComplexity(
            file=rel_file,
            class_name=type_decl.name,
            method=method.name,
            complexity=score,
        ))
    # Construtores também contam
    for ctor in getattr(type_decl, "constructors", []) or []:
        score = _method_complexity(ctor)
        out.append(MethodComplexity(
            file=rel_file,
            class_name=type_decl.name,
            method=f"<init>{ctor.name}",
            complexity=score,
        ))
    return out


def _method_complexity(method) -> int:
    """Conta todos os IfStatement no corpo do método (cada um = +1)."""
    if method.body is None:
        return 1
    count = 1
    for stmt in method.body:
        if hasattr(stmt, "filter"):
            for _, _node in stmt.filter(javalang.tree.IfStatement):
                count += 1
        # else_statement aninhado já é IfStatement quando vira `else if`
    return count


# --- Funções de agregação para uso pelo relatório ---

def summarize(file_results: list[FileComplexity]) -> dict:
    all_methods = [m for f in file_results for m in f.methods]
    if not all_methods:
        return {
            "total_methods": 0,
            "avg_complexity": 0.0,
            "max_complexity": 0,
            "distribution": {"baixo": 0, "moderado": 0, "alto": 0, "muito_alto": 0},
            "top_offenders": [],
        }
    dist = {"baixo": 0, "moderado": 0, "alto": 0, "muito_alto": 0}
    for m in all_methods:
        dist[m.risk] += 1
    top = sorted(all_methods, key=lambda m: m.complexity, reverse=True)[:10]
    return {
        "total_methods": len(all_methods),
        "avg_complexity": sum(m.complexity for m in all_methods) / len(all_methods),
        "max_complexity": max(m.complexity for m in all_methods),
        "distribution": dist,
        "top_offenders": [
            {"file": m.file, "class": m.class_name, "method": m.method, "complexity": m.complexity, "risk": m.risk}
            for m in top
        ],
    }
