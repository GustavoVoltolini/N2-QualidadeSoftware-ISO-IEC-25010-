"""Cobertura de testes via JaCoCo.

Estratégia:
  - Maven: invoca `mvn test org.jacoco:jacoco-maven-plugin:0.8.12:prepare-agent
    test org.jacoco:jacoco-maven-plugin:0.8.12:report` para não exigir alteração
    do pom.xml do alvo.
  - Gradle: se já houver plugin jacoco aplicado, roda `gradlew test jacocoTestReport`;
    senão, registra que a cobertura não pôde ser calculada (modificar build.gradle
    do alvo é arriscado).
  - Parseia `target/site/jacoco/jacoco.xml` ou `build/reports/jacoco/test/jacocoTestReport.xml`.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)

JACOCO_VERSION = "0.8.12"


@dataclass
class FileCoverage:
    file: str
    covered_lines: int
    missed_lines: int

    @property
    def total(self) -> int:
        return self.covered_lines + self.missed_lines

    @property
    def percentage(self) -> float:
        return (self.covered_lines / self.total * 100.0) if self.total else 0.0


@dataclass
class CoverageReport:
    status: str                       # ok | skipped | failed | no_tests
    detail: str
    overall_pct: float = 0.0
    covered_lines: int = 0
    missed_lines: int = 0
    files: list[FileCoverage] = field(default_factory=list)


def analyze(repo) -> CoverageReport:
    if not repo.test_files():
        return CoverageReport(status="no_tests", detail="Nenhum arquivo de teste encontrado")

    if repo.has_maven():
        return _run_maven(repo)
    if repo.has_gradle():
        return _run_gradle(repo)
    return CoverageReport(status="skipped", detail="Sem Maven/Gradle disponível")


# --------------------------------------------------------------------------- #
# Maven
# --------------------------------------------------------------------------- #

def _run_maven(repo) -> CoverageReport:
    mvn_path = _which("mvn")
    if not mvn_path:
        return CoverageReport(status="skipped", detail="mvn não está no PATH")

    cmd = [
        mvn_path, "-q", "-fae",
        f"org.jacoco:jacoco-maven-plugin:{JACOCO_VERSION}:prepare-agent",
        "test",
        f"org.jacoco:jacoco-maven-plugin:{JACOCO_VERSION}:report",
    ]
    log.info("[cov] %s", " ".join(cmd))
    try:
        proc = subprocess.run(cmd, cwd=repo.path, capture_output=True, text=True, timeout=1200)
    except subprocess.TimeoutExpired:
        return CoverageReport(status="failed", detail="Execução de testes excedeu 20 min")

    if proc.returncode != 0:
        tail = (proc.stdout + "\n" + proc.stderr)[-1500:]
        return CoverageReport(status="failed", detail=f"Falha rodando testes:\n{tail}")

    report_xml = _find_first(repo.path, "jacoco.xml") or \
                 _find_first(repo.path, "jacocoTestReport.xml")
    if report_xml is None:
        return CoverageReport(status="failed", detail="jacoco.xml não foi gerado")

    return _parse_jacoco_xml(report_xml)


# --------------------------------------------------------------------------- #
# Gradle
# --------------------------------------------------------------------------- #

def _run_gradle(repo) -> CoverageReport:
    gradle_files = ["build.gradle", "build.gradle.kts"]
    has_jacoco_plugin = any(
        (repo.path / f).exists() and "jacoco" in (repo.path / f).read_text(encoding="utf-8", errors="replace")
        for f in gradle_files
    )
    if not has_jacoco_plugin:
        return CoverageReport(
            status="skipped",
            detail="Plugin jacoco não está aplicado no build.gradle; "
                   "não modificamos o arquivo do alvo automaticamente",
        )

    # No Windows o wrapper se chama gradlew.bat
    wrapper_name = "gradlew.bat" if sys.platform == "win32" else "gradlew"
    wrapper = repo.path / wrapper_name

    if wrapper.exists():
        cmd = [str(wrapper), "test", "jacocoTestReport"]
    else:
        gradle_path = _which("gradle")
        if not gradle_path:
            return CoverageReport(status="failed", detail="gradle não está no PATH e não há wrapper")
        cmd = [gradle_path, "test", "jacocoTestReport"]

    try:
        proc = subprocess.run(cmd, cwd=repo.path, capture_output=True, text=True, timeout=1200)
    except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
        return CoverageReport(status="failed", detail=str(exc))

    if proc.returncode != 0:
        return CoverageReport(status="failed", detail=(proc.stdout + proc.stderr)[-1500:])

    report_xml = _find_first(repo.path, "jacocoTestReport.xml") or _find_first(repo.path, "jacoco.xml")
    if report_xml is None:
        return CoverageReport(status="failed", detail="Relatório jacoco XML não foi encontrado")
    return _parse_jacoco_xml(report_xml)


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #

def _parse_jacoco_xml(xml_path: Path) -> CoverageReport:
    try:
        # Desabilita o load de DTD (jacoco usa DOCTYPE externo)
        parser = ET.XMLParser()
        tree = ET.parse(xml_path, parser=parser)
    except ET.ParseError as exc:
        return CoverageReport(status="failed", detail=f"XML inválido: {exc}")

    root = tree.getroot()
    total_covered = 0
    total_missed = 0
    files: list[FileCoverage] = []

    for package in root.findall("package"):
        pkg_path = package.get("name", "")
        for sourcefile in package.findall("sourcefile"):
            line_counter = _find_counter(sourcefile, "LINE")
            if line_counter is None:
                continue
            covered = int(line_counter.get("covered", "0"))
            missed = int(line_counter.get("missed", "0"))
            total_covered += covered
            total_missed += missed
            files.append(FileCoverage(
                file=f"{pkg_path}/{sourcefile.get('name','')}",
                covered_lines=covered,
                missed_lines=missed,
            ))

    total = total_covered + total_missed
    pct = (total_covered / total * 100.0) if total else 0.0
    return CoverageReport(
        status="ok",
        detail=f"{len(files)} arquivo(s) analisado(s)",
        overall_pct=pct,
        covered_lines=total_covered,
        missed_lines=total_missed,
        files=files,
    )


def _find_counter(elem, ctype: str):
    for c in elem.findall("counter"):
        if c.get("type") == ctype:
            return c
    return None


def _find_first(root: Path, name: str) -> Optional[Path]:
    for p in root.rglob(name):
        return p
    return None


def _which(cmd: str) -> Optional[str]:
    """Retorna o caminho do executável, considerando extensões do Windows.

    No Windows, ferramentas como Maven e Gradle são instaladas como `mvn.cmd`
    e `gradle.bat`. O `shutil.which` em teoria resolve via PATHEXT, mas em
    alguns cenários (PATH herdado de processo pai, PATHEXT customizado) falha.
    Aqui tentamos extensões explicitamente como fallback.
    """
    from shutil import which
    found = which(cmd)
    if found:
        return found
    if sys.platform == "win32":
        for ext in (".cmd", ".bat", ".exe"):
            found = which(cmd + ext)
            if found:
                return found
    return None


def summarize(report: CoverageReport) -> dict:
    return {
        "status": report.status,
        "detail": report.detail,
        "overall_pct": report.overall_pct,
        "covered_lines": report.covered_lines,
        "missed_lines": report.missed_lines,
        "worst_files": sorted(
            [
                {"file": f.file, "pct": f.percentage, "covered": f.covered_lines, "missed": f.missed_lines}
                for f in report.files if f.total > 0
            ],
            key=lambda x: x["pct"],
        )[:10],
    }
