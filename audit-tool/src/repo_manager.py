"""Gerenciamento do repositório alvo: clone e descoberta de arquivos."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator


@dataclass
class Repository:
    """Representa o repositório sob análise."""

    path: Path
    is_temporary: bool = False
    source: str = ""
    _java_files: list[Path] = field(default_factory=list, init=False)

    def cleanup(self) -> None:
        if self.is_temporary and self.path.exists():
            shutil.rmtree(self.path, ignore_errors=True)

    def java_files(self) -> list[Path]:
        """Retorna todos os arquivos .java do projeto, exceto código de teste."""
        if not self._java_files:
            self._java_files = list(self._iter_java_files())
        return self._java_files

    def test_files(self) -> list[Path]:
        return [p for p in self._iter_all_java() if _looks_like_test(p)]

    def _iter_java_files(self) -> Iterator[Path]:
        for p in self._iter_all_java():
            if _looks_like_test(p):
                continue
            yield p

    def _iter_all_java(self) -> Iterator[Path]:
        for root, dirs, files in os.walk(self.path):
            # Não desce em build outputs / vendored deps
            dirs[:] = [d for d in dirs if d not in _IGNORED_DIRS]
            for f in files:
                if f.endswith(".java"):
                    yield Path(root) / f

    def has_maven(self) -> bool:
        return (self.path / "pom.xml").exists()

    def has_gradle(self) -> bool:
        return any((self.path / name).exists() for name in (
            "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts"
        ))


_IGNORED_DIRS = {
    ".git", "target", "build", "out", "bin",
    "node_modules", ".idea", ".gradle", ".mvn",
}


def _looks_like_test(path: Path) -> bool:
    parts = {p.lower() for p in path.parts}
    if "test" in parts or "tests" in parts:
        return True
    name = path.name
    return name.endswith("Test.java") or name.endswith("Tests.java") or name.endswith("IT.java")


def prepare_repository(source: str) -> Repository:
    """Aceita URL git ou caminho local. Clona se necessário."""
    if _looks_like_url(source):
        target = Path(tempfile.mkdtemp(prefix="audit_repo_"))
        _git_clone(source, target)
        return Repository(path=target, is_temporary=True, source=source)

    local = Path(source).expanduser().resolve()
    if not local.exists() or not local.is_dir():
        raise FileNotFoundError(f"Caminho local inválido: {local}")
    return Repository(path=local, is_temporary=False, source=str(local))


def _looks_like_url(s: str) -> bool:
    return s.startswith(("http://", "https://", "git@", "ssh://", "git://"))


def _git_clone(url: str, target: Path) -> None:
    print(f"[repo] Clonando {url} em {target} ...")
    try:
        subprocess.run(
            ["git", "clone", "--depth", "1", url, str(target)],
            check=True,
            capture_output=True,
            text=True,
            timeout=300,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("git não encontrado no PATH") from exc
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f"Falha ao clonar repositório: {exc.stderr}") from exc
