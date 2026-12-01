"""Passo 5 — scrittura atomica dello snapshot e dello storico della run."""

from __future__ import annotations

import json
import os
from dataclasses import asdict
from datetime import date
from pathlib import Path

from pipeline.extract import MODEL_ID, Extraction
from pipeline.ingest import SourceReport
from pipeline.models import Snapshot


def write_json_atomic(path: Path, data) -> int:
    """Scrive su file temporaneo nella stessa cartella e poi rinomina: mai file a metà."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(payload, encoding="utf-8")
    os.replace(temporary, path)
    return len(payload.encode("utf-8"))


def history_path(history_dir: Path, snapshot: Snapshot) -> Path:
    stamp = snapshot.generated_at
    return history_dir / f"{stamp:%Y-%m-%d}" / f"{stamp:%H%M}.json"


def history_record(
    snapshot: Snapshot,
    extraction: Extraction,
    reports: list[SourceReport],
    published: bool,
    fingerprint: str = "",
    reused_from: str = "",
) -> dict:
    return {
        "schema_version": snapshot.schema_version,
        "generated_at": snapshot.generated_at.isoformat(),
        "model": MODEL_ID,
        "attempts": extraction.attempts,
        "published": published,
        "input_fingerprint": fingerprint,
        "reused_from": reused_from,  # run da cui sono stati ripresi gli eventi, "" se Gemini è stato chiamato
        "sources": [asdict(r) for r in reports],
        "events": [e.model_dump(mode="json") for e in extraction.events],
        "rejected": extraction.rejected,
        "unverified_quotes": extraction.unverified_quotes,
        "raw_response": extraction.raw_text,
    }


def reusable_response(history_dir: Path, fingerprint: str, today: date) -> tuple[Path, str] | None:
    """Risposta grezza del modello dell'ultima run pubblicata oggi, se aveva la stessa impronta.

    Si guarda solo l'ultima run pubblicata: è quella che il sito sta mostrando. Si riusa la
    risposta grezza (non gli eventi salvati) così validazione e regole restano quelle di
    `parse_events`. Le run che hanno riusato una risposta salvano solo un rimando
    (`reused_from`, stessa cartella del giorno) all'originale, che contiene la risposta.
    Qualsiasi dubbio (file illeggibile, impronta diversa, risposta assente) -> None, e si
    chiama Gemini.
    """
    day_dir = history_dir / f"{today:%Y-%m-%d}"
    if not fingerprint or not day_dir.is_dir():
        return None
    for path in sorted(day_dir.glob("*.json"), reverse=True):
        record = _read_record(path)
        if record is None:
            return None
        if not record.get("published"):
            continue
        if record.get("input_fingerprint") != fingerprint:
            return None
        if record.get("reused_from"):
            path = day_dir / Path(record["reused_from"]).name
            record = _read_record(path)
            if record is None or record.get("input_fingerprint") != fingerprint:
                return None
        raw = record.get("raw_response")
        return (path, raw) if isinstance(raw, str) and raw.strip() else None
    return None


def _read_record(path: Path) -> dict | None:
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def write_snapshot(path: Path, snapshot: Snapshot) -> int:
    return write_json_atomic(path, snapshot.model_dump(mode="json"))
