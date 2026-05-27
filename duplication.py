"""Detecção de duplicação de código (Type-1 clones).

Janela deslizante de N linhas (default 5) com hash MD5 após normalização
(strip de espaços, remoção de linhas vazias e comentários simples).
Cada bloco distinto com 2+ ocorrências conta 1 ponto.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

log = logging.getLogger(__name__)


@dataclass
class DuplicatedBlock:
    block_hash: str
    line_count: int
    occurrences: list[tuple[str, int]]  # (arquivo_relativo, linha_inicial)
    sample: str                          # primeiras linhas para o relatório


def analyze(java_files: Iterable[Path], repo_root: Path, window: int = 5) -> list[DuplicatedBlock]:
    """Retorna a lista de blocos duplicados encontrados."""
    blocks: dict[str, dict] = {}

    for file_path in java_files:
        try:
            raw_lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception as exc:
            log.warning("Dup: falha ao ler %s: %s", file_path, exc)
            continue

        normalized = [_normalize(line) for line in raw_lines]
        rel = str(file_path.relative_to(repo_root))

        for i in range(len(normalized) - window + 1):
            chunk = normalized[i:i + window]
            if any(line is None for line in chunk):
                continue
            block_text = "\n".join(chunk)
            digest = hashlib.md5(block_text.encode("utf-8")).hexdigest()

            entry = blocks.setdefault(digest, {
                "line_count": window,
                "occurrences": [],
                "sample": block_text,
            })
            entry["occurrences"].append((rel, i + 1))

    return [
        DuplicatedBlock(
            block_hash=h,
            line_count=data["line_count"],
            occurrences=data["occurrences"],
            sample=data["sample"],
        )
        for h, data in blocks.items()
        if len(data["occurrences"]) >= 2
    ]


def _normalize(line: str) -> str | None:
    s = line.strip()
    if not s:
        return None
    if s.startswith("//") or s.startswith("/*") or s.startswith("*") or s == "*/":
        return None
    # remove comentário inline simples (não trata strings com //)
    if "//" in s and not _inside_string_literal(s, s.find("//")):
        s = s[:s.find("//")].rstrip()
        if not s:
            return None
    return s


def _inside_string_literal(s: str, idx: int) -> bool:
    """Heurística: número ímpar de aspas duplas não escapadas antes do índice."""
    count = 0
    i = 0
    while i < idx:
        ch = s[i]
        if ch == "\\":
            i += 2
            continue
        if ch == '"':
            count += 1
        i += 1
    return count % 2 == 1


def summarize(blocks: list[DuplicatedBlock]) -> dict:
    if not blocks:
        return {"duplicated_blocks": 0, "total_occurrences": 0, "hotspots": []}
    total_occ = sum(len(b.occurrences) for b in blocks)
    hot = sorted(blocks, key=lambda b: len(b.occurrences), reverse=True)[:10]
    return {
        "duplicated_blocks": len(blocks),
        "total_occurrences": total_occ,
        "hotspots": [
            {
                "occurrences": len(b.occurrences),
                "lines": b.line_count,
                "locations": b.occurrences,
                "sample": b.sample,
            }
            for b in hot
        ],
    }
