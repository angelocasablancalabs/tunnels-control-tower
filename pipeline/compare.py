"""Confronto shadow: snapshot v1 (produzione) contro snapshot v2, giorno per corridoio.

    python -m pipeline.compare                     # stampa il report in Markdown
    python -m pipeline.compare --summary FILE      # lo accoda anche al riepilogo del job CI

Ogni confronto viene salvato in data/compare/AAAA-MM-GG/HHMM.json (ora della run v2),
così la decisione di passare alla v2 si prende su settimane di dati, non su una run.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from pipeline.publish import write_json_atomic

CORRIDORS = ("frejus", "monte_bianco")
CORRIDOR_LABEL = {"frejus": "Fréjus", "monte_bianco": "Monte Bianco"}
DEFAULT_V1 = Path("public") / "traffic_data.json"
DEFAULT_V2 = Path("public") / "traffic_data_v2.json"
DEFAULT_DIR = Path("data") / "compare"


def _section(day: dict | None, corridor: str) -> dict:
    section = (day or {}).get(corridor)
    return section if isinstance(section, dict) else {}


def compare_snapshots(v1: dict, v2: dict) -> dict:
    """Allinea i giorni della v2 (la finestra di riferimento) con quelli della v1."""
    v1_days = {d.get("date"): d for d in v1.get("days", []) if isinstance(d, dict)}
    rows = []
    for day in v2.get("days", []):
        other = v1_days.get(day["date"])
        for corridor in CORRIDORS:
            old, new = _section(other, corridor), _section(day, corridor)
            rows.append(
                {
                    "date": day["date"],
                    "corridor": corridor,
                    "v1_status": old.get("status"),
                    "v2_status": new.get("status"),
                    "match": old.get("status") == new.get("status"),
                    "v1_title": old.get("title", ""),
                    "v2_title": new.get("title", ""),
                }
            )
    return {
        "v1_last_updated": v1.get("last_updated"),
        "v2_last_updated": v2.get("last_updated"),
        "v2_generated_at": v2.get("generated_at"),
        "cells": len(rows),
        "matches": sum(r["match"] for r in rows),
        "rows": rows,
    }


def to_markdown(report: dict) -> str:
    lines = [
        "## Shadow v1 / v2",
        "",
        f"v1 aggiornata {report['v1_last_updated']} · v2 aggiornata {report['v2_last_updated']}",
        "",
        f"**Stato identico: {report['matches']}/{report['cells']}**",
    ]
    diffs = [r for r in report["rows"] if not r["match"]]
    if diffs:
        lines += ["", "| Giorno | Corridoio | v1 | v2 | Titolo v2 |", "| --- | --- | --- | --- | --- |"]
        for r in diffs:
            title = (r["v2_title"] or "").replace("|", "/")[:120]
            lines.append(
                f"| {r['date']} | {CORRIDOR_LABEL[r['corridor']]} | {r['v1_status'] or '—'} "
                f"| {r['v2_status'] or '—'} | {title} |"
            )
    return "\n".join(lines) + "\n"


def report_path(out_dir: Path, report: dict) -> Path:
    stamp = datetime.fromisoformat(report["v2_generated_at"])
    return out_dir / f"{stamp:%Y-%m-%d}" / f"{stamp:%H%M}.json"


def run(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m pipeline.compare", description="Confronto v1/v2")
    parser.add_argument("--v1", type=Path, default=DEFAULT_V1)
    parser.add_argument("--v2", type=Path, default=DEFAULT_V2)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--summary", type=Path, help="file Markdown a cui accodare il report (CI)")
    args = parser.parse_args(argv)

    try:
        v1 = json.loads(args.v1.read_text(encoding="utf-8"))
        v2 = json.loads(args.v2.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        print(f"❌ Snapshot non leggibile: {err}")
        return 2

    report = compare_snapshots(v1, v2)
    path = report_path(args.out_dir, report)
    write_json_atomic(path, report)
    markdown = to_markdown(report)
    print(markdown)
    print(f"🗂️ confronto salvato in {path}")
    if args.summary:
        with args.summary.open("a", encoding="utf-8") as handle:
            handle.write(markdown)
    return 0


if __name__ == "__main__":
    sys.exit(run())
