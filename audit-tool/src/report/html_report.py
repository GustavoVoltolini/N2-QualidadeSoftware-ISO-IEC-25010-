"""Renderiza o relatório final em HTML usando Jinja2."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

TEMPLATES_DIR = Path(__file__).resolve().parents[2] / "templates"


def render(metrics: dict, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)

    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=select_autoescape(["html"]),
    )
    template = env.get_template("report.html.j2")
    html = template.render(
        m=metrics,
        generated_at=datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
    )

    html_path = output_dir / "report.html"
    html_path.write_text(html, encoding="utf-8")

    json_path = output_dir / "metrics.json"
    json_path.write_text(json.dumps(metrics, indent=2, default=str), encoding="utf-8")

    return html_path
