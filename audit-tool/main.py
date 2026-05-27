"""ISO 25010 Audit Tool — CLI principal.

Uso:
    python main.py <git_url_ou_caminho_local> [--output reports/] [--static-only]
                                               [--endpoints /api/x /api/y]
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from src.repo_manager import prepare_repository
from src.static_analysis import complexity as cmp_mod
from src.static_analysis import coupling as cbo_mod
from src.static_analysis import duplication as dup_mod
from src.dynamic_analysis import benchmark as dyn_mod
from src.coverage import coverage_analyzer as cov_mod
from src.report import iso25010, html_report


def main() -> int:
    args = _parse_args()
    _configure_logging(args.verbose)

    repo = prepare_repository(args.source)
    try:
        return _run(repo, args)
    finally:
        repo.cleanup()


def _run(repo, args) -> int:
    java_files = repo.java_files()
    print(f"[main] Repositório: {repo.path}")
    print(f"[main] {len(java_files)} arquivo(s) Java de produção encontrados")

    if not java_files:
        print("[main] Nada para analisar — abortando.")
        return 2

    # ----- MÓDULO I -----
    print("[main] Módulo I: análise estática...")
    cmp_files = cmp_mod.analyze(java_files, repo.path)
    cbo_results = cbo_mod.analyze(java_files, repo.path)
    dup_results = dup_mod.analyze(java_files, repo.path)

    cmp_sum = cmp_mod.summarize(cmp_files)
    cbo_sum = cbo_mod.summarize(cbo_results)
    dup_sum = dup_mod.summarize(dup_results)

    # ----- MÓDULO II e III -----
    if args.static_only:
        dyn_report = dyn_mod.DynamicReport(status="skipped", detail="Pulado por flag --static-only")
        cov_report = cov_mod.CoverageReport(status="skipped", detail="Pulado por flag --static-only")
    else:
        print("[main] Módulo II: análise dinâmica...")
        dyn_report = dyn_mod.analyze(repo, manual_endpoints=args.endpoints)
        print("[main] Módulo III: cobertura de testes...")
        cov_report = cov_mod.analyze(repo)

    dyn_sum = dyn_mod.summarize(dyn_report)
    cov_sum = cov_mod.summarize(cov_report)

    # ----- Inventário e cálculo de LOC -----
    inventory = _compute_inventory(repo, java_files, cmp_files, cbo_results)

    # ----- ISO 25010 scoring -----
    maint = iso25010.score_maintainability(cmp_sum, cbo_sum, dup_sum, inventory["loc"])
    reli = iso25010.score_reliability(cov_sum)
    perf = iso25010.score_performance(dyn_sum)
    scores = [maint, reli, perf]
    overall = iso25010.overall(scores)

    # ----- Per-file aggregation (para o detalhe do relatório) -----
    per_file = _per_file_view(cmp_files, cov_report)

    # ----- Relatório -----
    output_dir = Path(args.output).resolve()
    metrics = {
        "repo": {"source": repo.source, "path": str(repo.path)},
        "inventory": inventory,
        "complexity": cmp_sum,
        "coupling": cbo_sum,
        "duplication": dup_sum,
        "dynamic": dyn_sum,
        "coverage": cov_sum,
        "scores": [_score_dict(s) for s in scores],
        "overall": overall,
        "per_file": per_file,
    }
    html_path = html_report.render(metrics, output_dir)
    print(f"[main] Relatório HTML: {html_path}")
    print(f"[main] Métricas JSON:  {output_dir / 'metrics.json'}")

    # ----- Status de saída (resumo no console) -----
    _print_exit_status(metrics)

    # Código de saída: 0 = aprovado/atenção, 1 = reprovado
    return 0 if overall["verdict"] != "reprovado" else 1


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _compute_inventory(repo, java_files, cmp_files, cbo_results) -> dict:
    loc = 0
    for f in java_files:
        try:
            loc += sum(1 for _ in f.read_text(encoding="utf-8", errors="replace").splitlines())
        except Exception:
            pass
    methods_total = sum(len(f.methods) for f in cmp_files)
    return {
        "files": len(java_files),
        "classes": len(cbo_results),
        "methods": methods_total,
        "loc": loc,
        "test_files": len(repo.test_files()),
    }


def _per_file_view(cmp_files, cov_report) -> list[dict]:
    # Mapeia caminho relativo do arquivo → percentual de cobertura
    cov_by_basename: dict[str, float] = {}
    for f in cov_report.files:
        # No XML do JaCoCo o nome é "Classe.java"; usamos como sufixo de match
        cov_by_basename[Path(f.file).name] = f.percentage

    out = []
    for f in cmp_files:
        pct = cov_by_basename.get(Path(f.file).name)
        out.append({
            "file": f.file,
            "methods": len(f.methods),
            "cc_total": f.total,
            "cc_max": f.max_method,
            "coverage_pct": pct,
        })
    return sorted(out, key=lambda x: x["cc_max"], reverse=True)


def _score_dict(s) -> dict:
    return {
        "name": s.name,
        "score": s.score,
        "verdict": s.verdict,
        "rationale": s.rationale,
    }


def _print_exit_status(metrics: dict) -> None:
    print("\n========== STATUS DE SAÍDA ==========")
    print(f"  Repositório:      {metrics['repo']['source']}")
    print(f"  Arquivos:         {metrics['inventory']['files']}")
    print(f"  LOC:              {metrics['inventory']['loc']}")
    print(f"  Complexidade méd: {metrics['complexity']['avg_complexity']:.2f}")
    print(f"  Complexidade máx: {metrics['complexity']['max_complexity']}")
    print(f"  CBO médio:        {metrics['coupling']['avg_cbo']:.2f}")
    print(f"  Duplicações:      {metrics['duplication']['duplicated_blocks']}")
    if metrics["coverage"]["status"] == "ok":
        print(f"  Cobertura:        {metrics['coverage']['overall_pct']:.1f}%")
    else:
        print(f"  Cobertura:        {metrics['coverage']['status']}")
    print(f"  Pontuação geral:  {metrics['overall']['score']:.1f}/100 "
          f"[{metrics['overall']['verdict'].upper()}]")
    print(f"  Veredicto:        {metrics['overall']['narrative']}")
    print("=====================================\n")


def _parse_args():
    p = argparse.ArgumentParser(description="Auditoria ISO 25010 para projetos Java")
    p.add_argument("source", help="URL do repositório git ou caminho local")
    p.add_argument("--output", default="./reports", help="Diretório de saída do relatório")
    p.add_argument("--static-only", action="store_true",
                   help="Pula análise dinâmica e cobertura (apenas Módulo I)")
    p.add_argument("--endpoints", nargs="+", default=None,
                   help="Endpoints HTTP a benchmarcar (ex: /api/users)")
    p.add_argument("-v", "--verbose", action="store_true", help="Log detalhado")
    return p.parse_args()


def _configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


if __name__ == "__main__":
    sys.exit(main())
