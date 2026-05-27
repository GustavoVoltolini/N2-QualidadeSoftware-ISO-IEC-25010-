"""Acoplamento entre Objetos (CBO).

Para cada classe, conta-se quantas classes únicas ela referencia. São consideradas
referências:
  - Tipos usados em campos, parâmetros, retorno, declarações locais
  - Construções `new Tipo(...)`
  - Argumentos genéricos
  - Tipos em casts e throws

Tipos primitivos, void, a própria classe e tipos genéricos como `T`/`E`/`K`/`V`
são descartados. Não tentamos resolver imports → o número é uma aproximação,
mas suficiente para ranquear acoplamento alto.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import javalang

log = logging.getLogger(__name__)

_PRIMITIVES = {"int", "long", "short", "byte", "float", "double",
               "boolean", "char", "void"}
_LIKELY_GENERIC = {"T", "E", "K", "V", "R", "U", "S"}


@dataclass
class ClassCoupling:
    file: str
    class_name: str
    cbo: int
    used_types: list[str]


def analyze(java_files: Iterable[Path], repo_root: Path) -> list[ClassCoupling]:
    results: list[ClassCoupling] = []
    for file_path in java_files:
        try:
            source = file_path.read_text(encoding="utf-8", errors="replace")
            tree = javalang.parse.parse(source)
        except Exception as exc:
            log.warning("CBO: falha ao parsear %s: %s", file_path, exc)
            continue

        rel = str(file_path.relative_to(repo_root))
        for _, type_decl in tree.filter(javalang.tree.ClassDeclaration):
            results.append(_compute_class(type_decl, rel))
        for _, type_decl in tree.filter(javalang.tree.EnumDeclaration):
            results.append(_compute_class(type_decl, rel))
    return results


def _compute_class(type_decl, rel_file: str) -> ClassCoupling:
    used: set[str] = set()

    for _, node in type_decl:
        if isinstance(node, javalang.tree.ReferenceType):
            _add_type(used, node)
        elif isinstance(node, javalang.tree.ClassCreator):
            _add_type(used, node.type)
        elif isinstance(node, javalang.tree.Cast):
            _add_type(used, node.type)
        elif isinstance(node, javalang.tree.TypeArgument):
            if node.type is not None:
                _add_type(used, node.type)

    # Superclasse e interfaces implementadas também acoplam
    extends = getattr(type_decl, "extends", None)
    if extends:
        if isinstance(extends, list):
            for e in extends:
                _add_type(used, e)
        else:
            _add_type(used, extends)
    for impl in getattr(type_decl, "implements", []) or []:
        _add_type(used, impl)

    used.discard(type_decl.name)
    used -= _PRIMITIVES
    used -= _LIKELY_GENERIC

    return ClassCoupling(
        file=rel_file,
        class_name=type_decl.name,
        cbo=len(used),
        used_types=sorted(used),
    )


def _add_type(bag: set[str], type_node) -> None:
    name = getattr(type_node, "name", None)
    if not name:
        return
    bag.add(name)
    # Walk em type arguments aninhados (List<Foo<Bar>>, etc.)
    args = getattr(type_node, "arguments", None) or []
    for arg in args:
        inner = getattr(arg, "type", None)
        if inner is not None:
            _add_type(bag, inner)


def summarize(results: list[ClassCoupling]) -> dict:
    if not results:
        return {"total_classes": 0, "avg_cbo": 0.0, "max_cbo": 0, "top_offenders": []}
    top = sorted(results, key=lambda c: c.cbo, reverse=True)[:10]
    return {
        "total_classes": len(results),
        "avg_cbo": sum(c.cbo for c in results) / len(results),
        "max_cbo": max(c.cbo for c in results),
        "top_offenders": [
            {"file": c.file, "class": c.class_name, "cbo": c.cbo, "used_types": c.used_types}
            for c in top
        ],
    }
