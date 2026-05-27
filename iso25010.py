"""Mapeia métricas brutas para pontuações nas características da ISO/IEC 25010.

Cada característica recebe nota 0-100 e um veredito (aprovado/atenção/reprovado).
A escala é heurística e está documentada para revisão.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class CharacteristicScore:
    name: str
    score: float                 # 0-100
    verdict: str                 # aprovado | atencao | reprovado | nao_avaliado
    rationale: str
    sub_metrics: dict


THRESHOLDS = {
    "complexity": {
        "avg_excellent": 5, "avg_acceptable": 10, "avg_poor": 20,
        "max_acceptable": 20, "max_poor": 50,
    },
    "cbo": {"avg_excellent": 5, "avg_acceptable": 10, "max_acceptable": 25},
    "duplication": {"per_kloc_acceptable": 1.0, "per_kloc_poor": 5.0},
    "coverage": {"good_pct": 80, "acceptable_pct": 60, "poor_pct": 40},
    "latency_growth_pct_acceptable": 200,
    "latency_growth_pct_poor": 500,
}


def score_maintainability(complexity_sum, cbo_sum, dup_sum, total_loc: int) -> CharacteristicScore:
    """Combina complexidade, CBO e duplicação."""
    sub = {
        "complexity": complexity_sum,
        "cbo": cbo_sum,
        "duplication": dup_sum,
        "total_loc": total_loc,
    }
    score = 100.0

    avg_c = complexity_sum.get("avg_complexity", 0.0)
    max_c = complexity_sum.get("max_complexity", 0)
    if avg_c > THRESHOLDS["complexity"]["avg_poor"]:
        score -= 30
    elif avg_c > THRESHOLDS["complexity"]["avg_acceptable"]:
        score -= 15
    if max_c > THRESHOLDS["complexity"]["max_poor"]:
        score -= 15
    elif max_c > THRESHOLDS["complexity"]["max_acceptable"]:
        score -= 7

    avg_cbo = cbo_sum.get("avg_cbo", 0.0)
    max_cbo = cbo_sum.get("max_cbo", 0)
    if avg_cbo > THRESHOLDS["cbo"]["avg_acceptable"]:
        score -= 15
    if max_cbo > THRESHOLDS["cbo"]["max_acceptable"]:
        score -= 10

    dup_per_kloc = (dup_sum.get("duplicated_blocks", 0) / max(total_loc, 1)) * 1000
    if dup_per_kloc > THRESHOLDS["duplication"]["per_kloc_poor"]:
        score -= 20
    elif dup_per_kloc > THRESHOLDS["duplication"]["per_kloc_acceptable"]:
        score -= 10

    score = max(0.0, score)
    rationale = (
        f"Complexidade média {avg_c:.1f} (máx {max_c}); "
        f"CBO médio {avg_cbo:.1f} (máx {max_cbo}); "
        f"{dup_sum.get('duplicated_blocks', 0)} blocos duplicados "
        f"(~{dup_per_kloc:.2f} por KLOC)."
    )
    return CharacteristicScore(
        name="Manutenibilidade",
        score=score,
        verdict=_verdict(score),
        rationale=rationale,
        sub_metrics=sub,
    )


def score_reliability(coverage_sum: dict) -> CharacteristicScore:
    status = coverage_sum.get("status")
    if status == "no_tests":
        return CharacteristicScore(
            name="Confiabilidade",
            score=0.0,
            verdict="reprovado",
            rationale="Nenhum teste unitário encontrado no projeto.",
            sub_metrics=coverage_sum,
        )
    if status != "ok":
        return CharacteristicScore(
            name="Confiabilidade",
            score=0.0,
            verdict="nao_avaliado",
            rationale=f"Não foi possível medir cobertura ({coverage_sum.get('detail','')}).",
            sub_metrics=coverage_sum,
        )

    pct = coverage_sum.get("overall_pct", 0.0)
    if pct >= THRESHOLDS["coverage"]["good_pct"]:
        score = 100.0
    elif pct >= THRESHOLDS["coverage"]["acceptable_pct"]:
        score = 70.0
    elif pct >= THRESHOLDS["coverage"]["poor_pct"]:
        score = 40.0
    else:
        score = 15.0
    return CharacteristicScore(
        name="Confiabilidade",
        score=score,
        verdict=_verdict(score),
        rationale=f"Cobertura de linhas: {pct:.1f}%.",
        sub_metrics=coverage_sum,
    )


def score_performance(dynamic_sum: dict) -> CharacteristicScore:
    status = dynamic_sum.get("status")
    if status in ("not_applicable", "skipped"):
        return CharacteristicScore(
            name="Eficiência de Desempenho",
            score=0.0,
            verdict="nao_avaliado",
            rationale=dynamic_sum.get("detail", "Análise dinâmica não aplicável."),
            sub_metrics=dynamic_sum,
        )
    if status == "failed":
        return CharacteristicScore(
            name="Eficiência de Desempenho",
            score=0.0,
            verdict="nao_avaliado",
            rationale=f"Falha na análise dinâmica: {dynamic_sum.get('detail','')}",
            sub_metrics=dynamic_sum,
        )

    growth = dynamic_sum.get("latency_growth_pct", {})
    if not growth:
        return CharacteristicScore(
            name="Eficiência de Desempenho",
            score=70.0,
            verdict="atencao",
            rationale="Build executado, mas sem endpoints carregados para medir latência.",
            sub_metrics=dynamic_sum,
        )

    worst = max(growth.values())
    if worst < THRESHOLDS["latency_growth_pct_acceptable"]:
        score = 90.0
    elif worst < THRESHOLDS["latency_growth_pct_poor"]:
        score = 60.0
    else:
        score = 25.0
    return CharacteristicScore(
        name="Eficiência de Desempenho",
        score=score,
        verdict=_verdict(score),
        rationale=f"Pior crescimento de latência observado: {worst:.0f}% "
                  f"(de 100 → 5000 requisições).",
        sub_metrics=dynamic_sum,
    )


def _verdict(score: float) -> str:
    if score >= 75:
        return "aprovado"
    if score >= 50:
        return "atencao"
    return "reprovado"


def overall(scores: list[CharacteristicScore]) -> dict:
    avaliados = [s for s in scores if s.verdict != "nao_avaliado"]
    if not avaliados:
        return {"score": 0.0, "verdict": "nao_avaliado",
                "narrative": "Nenhuma característica pôde ser avaliada."}
    avg = sum(s.score for s in avaliados) / len(avaliados)
    failed = [s.name for s in scores if s.verdict == "reprovado"]
    if failed:
        narrative = "Este código FALHA na ISO 25010 por: " + ", ".join(failed) + "."
    else:
        narrative = "Este código atende aos critérios mínimos da ISO 25010 nas dimensões avaliadas."
    return {
        "score": avg,
        "verdict": _verdict(avg),
        "narrative": narrative,
    }
