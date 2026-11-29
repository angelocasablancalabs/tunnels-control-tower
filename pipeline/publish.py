"""Passo 5 — scrittura atomica dello snapshot e dello storico della run."""

from __future__ import annotations

import json
import os
from dataclasses import asdict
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


def history_record(snapshot: Snapshot, extraction: Extraction, reports: list[SourceReport], published: bool) -> dict:
    return {
        "schema_version": snapshot.schema_version,
        "generated_at": snapshot.generated_at.isoformat(),
        "model": MODEL_ID,
        "attempts": extraction.attempts,
        "published": published,
        "sources": [asdict(r) for r in reports],
        "events": [e.model_dump(mode="json") for e in extraction.events],
        "rejected": extraction.rejected,
        "unverified_quotes": extraction.unverified_quotes,
        "raw_response": extraction.raw_text,
    }


def write_snapshot(path: Path, snapshot: Snapshot) -> int:
    return write_json_atomic(path, snapshot.model_dump(mode="json"))
