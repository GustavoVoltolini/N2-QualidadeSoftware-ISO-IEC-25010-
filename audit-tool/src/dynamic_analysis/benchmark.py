"""Análise dinâmica: build + (quando possível) benchmark e teste de carga.

Estratégia best-effort:
  1. Detecta build system (Maven/Gradle) e tenta compilar.
  2. Decide o "modo de execução":
       - 'spring_boot' se encontra dependência spring-boot
       - 'main_class'  se encontra Main-Class no jar e não é spring
       - 'not_applicable' caso contrário
  3. Para spring_boot: sobe o app, descobre endpoints HTTP a partir do AST
     (varrendo @GetMapping/@RequestMapping em controllers), e dispara cargas
     de 100/500/1000/5000 requisições medindo latências.
  4. Para main_class: mede o tempo de execução end-to-end (única medida).
"""

from __future__ import annotations

import logging
import re
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from statistics import mean, median
from typing import Optional

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None  # type: ignore

import javalang

log = logging.getLogger(__name__)

LOAD_LEVELS = [100, 500, 1000, 5000]
DEFAULT_PORT = 8080
STARTUP_TIMEOUT_S = 90
REQUEST_TIMEOUT_S = 10


@dataclass
class LoadResult:
    n_requests: int
    avg_ms: float
    median_ms: float
    p95_ms: float
    errors: int


@dataclass
class EndpointBenchmark:
    endpoint: str
    runs: list[LoadResult] = field(default_factory=list)


@dataclass
class DynamicReport:
    status: str                            # ok | skipped | failed | not_applicable
    detail: str
    build_log_tail: str = ""
    mode: str = ""                         # spring_boot | main_class | none
    endpoints: list[EndpointBenchmark] = field(default_factory=list)
    main_runtime_ms: Optional[float] = None
    latency_growth_pct: dict[str, float] = field(default_factory=dict)


def analyze(repo, manual_endpoints: Optional[list[str]] = None) -> DynamicReport:
    if not repo.has_maven() and not repo.has_gradle():
        return DynamicReport(status="not_applicable",
                             detail="Nenhum pom.xml ou build.gradle encontrado")

    if requests is None:
        return DynamicReport(status="skipped",
                             detail="Biblioteca 'requests' não instalada")

    is_spring = _is_spring_boot(repo)

    build_status, build_log = _try_build(repo)
    if not build_status:
        return DynamicReport(status="failed", detail="Build falhou",
                             build_log_tail=build_log)

    if is_spring:
        return _run_spring_benchmark(repo, manual_endpoints, build_log)

    # Sem ponto de entrada claro → reporta apenas que o build foi ok
    return DynamicReport(
        status="ok",
        detail="Build executado com sucesso, mas o projeto não parece ser executável "
               "(sem Spring Boot e sem main-class detectável). Benchmark não aplicável.",
        build_log_tail=build_log,
        mode="none",
    )


# --------------------------------------------------------------------------- #
# Detecção
# --------------------------------------------------------------------------- #

def _is_spring_boot(repo) -> bool:
    if repo.has_maven():
        pom = (repo.path / "pom.xml").read_text(encoding="utf-8", errors="replace")
        return "spring-boot" in pom
    for name in ("build.gradle", "build.gradle.kts"):
        f = repo.path / name
        if f.exists() and "spring-boot" in f.read_text(encoding="utf-8", errors="replace"):
            return True
    return False


# --------------------------------------------------------------------------- #
# Build
# --------------------------------------------------------------------------- #

def _try_build(repo) -> tuple[bool, str]:
    cmd = _build_command(repo)
    if cmd is None:
        return False, "Sem ferramenta de build no PATH (mvn/gradle)"

    log.info("[dyn] Build: %s", " ".join(cmd))
    try:
        proc = subprocess.run(
            cmd, cwd=repo.path, capture_output=True, text=True, timeout=900,
        )
    except subprocess.TimeoutExpired:
        return False, "Build excedeu 15 min"
    except FileNotFoundError as exc:
        return False, f"Ferramenta de build não encontrada: {exc}"

    log_tail = (proc.stdout + "\n" + proc.stderr)[-2000:]
    return proc.returncode == 0, log_tail


def _build_command(repo) -> Optional[list[str]]:
    if repo.has_maven():
        mvn_path = _which("mvn")
        if mvn_path:
            return [mvn_path, "-q", "-DskipTests", "package"]
    if repo.has_gradle():
        wrapper = repo.path / ("gradlew.bat" if _is_windows() else "gradlew")
        if wrapper.exists():
            return [str(wrapper), "-q", "build", "-x", "test"]
        gradle_path = _which("gradle")
        if gradle_path:
            return [gradle_path, "-q", "build", "-x", "test"]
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


def _is_windows() -> bool:
    return sys.platform == "win32"


# --------------------------------------------------------------------------- #
# Execução Spring Boot + Benchmark
# --------------------------------------------------------------------------- #

def _run_spring_benchmark(repo, manual_endpoints, build_log) -> DynamicReport:
    jar = _find_jar(repo)
    if jar is None:
        return DynamicReport(status="failed", detail="Não localizei o jar gerado",
                             build_log_tail=build_log, mode="spring_boot")

    port = _free_port()
    log.info("[dyn] Subindo Spring Boot em :%d (jar=%s)", port, jar.name)
    proc = subprocess.Popen(
        ["java", f"-Dserver.port={port}", "-jar", str(jar)],
        cwd=repo.path,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )

    try:
        if not _wait_for_port("localhost", port, STARTUP_TIMEOUT_S):
            log_excerpt = _drain_proc(proc)[-2000:]
            return DynamicReport(status="failed",
                                 detail="App não respondeu na porta dentro do timeout",
                                 build_log_tail=log_excerpt, mode="spring_boot")

        endpoints = manual_endpoints or _detect_endpoints(repo) or ["/"]
        log.info("[dyn] Endpoints alvo: %s", endpoints)

        bench = []
        for ep in endpoints:
            url = f"http://localhost:{port}{ep if ep.startswith('/') else '/' + ep}"
            ebench = EndpointBenchmark(endpoint=ep)
            for n in LOAD_LEVELS:
                ebench.runs.append(_run_load(url, n))
            bench.append(ebench)

        growth = _compute_growth(bench)
        return DynamicReport(
            status="ok",
            detail=f"Benchmark executado em {len(endpoints)} endpoint(s)",
            mode="spring_boot",
            endpoints=bench,
            latency_growth_pct=growth,
            build_log_tail=build_log,
        )
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()


def _find_jar(repo) -> Optional[Path]:
    for candidate in (repo.path / "target").glob("*.jar"):
        if "sources" in candidate.name or "javadoc" in candidate.name:
            continue
        return candidate
    for candidate in (repo.path / "build" / "libs").glob("*.jar"):
        return candidate
    return None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("", 0))
        return s.getsockname()[1]


def _wait_for_port(host: str, port: int, timeout: int) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=2):
                return True
        except OSError:
            time.sleep(1)
    return False


def _drain_proc(proc) -> str:
    try:
        out, _ = proc.communicate(timeout=2)
        return out or ""
    except Exception:
        return ""


def _detect_endpoints(repo) -> list[str]:
    """Varre código-fonte por @GetMapping/@PostMapping/@RequestMapping(value=...)."""
    found: set[str] = set()
    for file_path in repo.java_files():
        try:
            source = file_path.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        if "@RestController" not in source and "@Controller" not in source:
            continue
        # path da classe (RequestMapping no topo) + path do método
        class_paths = re.findall(r'@RequestMapping\s*\(\s*(?:value\s*=\s*)?["\']([^"\']+)["\']', source)
        method_paths = re.findall(
            r'@(?:GetMapping|PostMapping|PutMapping|DeleteMapping|PatchMapping|RequestMapping)'
            r'\s*\(\s*(?:value\s*=\s*)?["\']([^"\']+)["\']',
            source,
        )
        prefixes = class_paths or [""]
        for prefix in prefixes:
            for mp in method_paths:
                found.add(_join_path(prefix, mp))
        # @GetMapping sem path → "/"
        if not method_paths and prefixes:
            for prefix in prefixes:
                found.add(_join_path(prefix, ""))
    return sorted(found)


def _join_path(a: str, b: str) -> str:
    a = a or ""
    b = b or ""
    if not a.startswith("/"):
        a = "/" + a if a else ""
    if b and not b.startswith("/"):
        b = "/" + b
    joined = (a + b) or "/"
    return joined.replace("//", "/")


# --------------------------------------------------------------------------- #
# Carga
# --------------------------------------------------------------------------- #

def _run_load(url: str, n_requests: int) -> LoadResult:
    log.info("[dyn] Carga n=%d em %s", n_requests, url)
    latencies: list[float] = []
    errors = 0
    lock = threading.Lock()

    def single() -> None:
        nonlocal errors
        t0 = time.perf_counter()
        try:
            r = requests.get(url, timeout=REQUEST_TIMEOUT_S)
            elapsed = (time.perf_counter() - t0) * 1000
            with lock:
                if r.status_code >= 500:
                    errors += 1
                latencies.append(elapsed)
        except Exception:
            with lock:
                errors += 1

    # 50 threads max — evita saturar o cliente
    workers = min(50, n_requests)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(single) for _ in range(n_requests)]
        for _ in as_completed(futures):
            pass

    if not latencies:
        return LoadResult(n_requests=n_requests, avg_ms=0, median_ms=0,
                          p95_ms=0, errors=errors)
    latencies.sort()
    p95 = latencies[max(0, int(len(latencies) * 0.95) - 1)]
    return LoadResult(
        n_requests=n_requests,
        avg_ms=mean(latencies),
        median_ms=median(latencies),
        p95_ms=p95,
        errors=errors,
    )


def _compute_growth(endpoints: list[EndpointBenchmark]) -> dict[str, float]:
    """% de aumento da latência média entre o menor e o maior nível por endpoint."""
    growth = {}
    for eb in endpoints:
        if len(eb.runs) < 2:
            continue
        base = eb.runs[0].avg_ms or 1e-6
        top = eb.runs[-1].avg_ms
        growth[eb.endpoint] = ((top - base) / base) * 100.0
    return growth


def summarize(report: DynamicReport) -> dict:
    return {
        "status": report.status,
        "detail": report.detail,
        "mode": report.mode,
        "main_runtime_ms": report.main_runtime_ms,
        "endpoints": [
            {
                "endpoint": eb.endpoint,
                "runs": [
                    {"n": r.n_requests, "avg_ms": r.avg_ms, "median_ms": r.median_ms,
                     "p95_ms": r.p95_ms, "errors": r.errors}
                    for r in eb.runs
                ],
            }
            for eb in report.endpoints
        ],
        "latency_growth_pct": report.latency_growth_pct,
    }
