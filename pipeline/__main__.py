"""Comando della pipeline v2.

    python -m pipeline                      # run completa: raccolta + Gemini + pubblicazione
                                            # (Gemini saltato se le fonti sono identiche
                                            #  all'ultima run pubblicata oggi)
    python -m pipeline --dry-run            # solo raccolta fonti, nessuna chiamata API
    python -m pipeline --from-raw FILE      # ricalcola da una risposta salvata, senza API

Exit code: 0 pubblicato; 1 non pubblicato (fonti mancanti, estrazione fallita o
troppi eventi scartati: lo snapshot precedente resta intatto).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from pipeline.derive import WINDOW_DAYS, build_snapshot
from pipeline.extract import Extraction, extract, input_fingerprint, parse_events
from pipeline.ingest import ingest_all
from pipeline.models import ROME
from pipeline.publish import history_path, history_record, reusable_response, write_json_atomic, write_snapshot
from pipeline.sources import SOURCES

DEFAULT_OUT = Path("public") / "traffic_data.json"
DEFAULT_HISTORY = Path("data") / "history"
SECRETS_FILE = Path.home() / ".config" / "tunnels-control-tower" / "secrets.env"


def load_secrets(secrets_file: Path = SECRETS_FILE) -> None:
    """Ordine: variabili d'ambiente native (CI), poi secrets.env esterno, poi .env locale.

    Vince il primo che definisce la variabile; i valori vuoti (il modello "CHIAVE=")
    non contano, così un segnaposto vuoto non nasconde una chiave scritta altrove.
    """
    from dotenv import dotenv_values, find_dotenv

    candidates = [secrets_file] if secrets_file.is_file() else []
    local = find_dotenv(usecwd=True)
    if local:
        candidates.append(Path(local))
    for path in candidates:
        for key, value in dotenv_values(path).items():
            if value and not os.environ.get(key):
                os.environ[key] = value


def _utf8_console():
    # Windows: la console usa cp1252 e gli emoji sollevano UnicodeEncodeError.
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and getattr(stream, "encoding", "").lower() != "utf-8":
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


def parse_args(argv=None):
    parser = argparse.ArgumentParser(prog="python -m pipeline", description="Pipeline dati v2")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="solo raccolta fonti")
    mode.add_argument("--from-raw", type=Path, metavar="FILE", help="risposta del modello salvata (JSON o storico)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help=f"snapshot (default {DEFAULT_OUT})")
    parser.add_argument("--history-dir", type=Path, default=DEFAULT_HISTORY, help=f"storico (default {DEFAULT_HISTORY})")
    parser.add_argument(
        "--min-interval",
        type=int,
        metavar="MIN",
        help="salta la run se lo snapshot --out è stato generato meno di MIN minuti fa",
    )
    return parser.parse_args(argv)


def fresh_minutes(out: Path, now: datetime) -> float | None:
    """Minuti trascorsi dalla generazione dello snapshot, None se assente o illeggibile."""
    try:
        generated = datetime.fromisoformat(json.loads(out.read_text(encoding="utf-8"))["generated_at"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return (now - generated).total_seconds() / 60


def missing_corridors(reports) -> list[str]:
    """Corridoi senza nemmeno una fonte raccolta: pubblicarli come 'regolari' sarebbe falso."""
    ok_keys = {r.key for r in reports if r.ok}
    corridors = {s["corridor"] for s in SOURCES}
    return sorted(c for c in corridors if not any(s["key"] in ok_keys for s in SOURCES if s["corridor"] == c))


def too_many_rejected(extraction: Extraction) -> bool:
    return len(extraction.rejected) > len(extraction.events)


def _summary(snapshot, extraction):
    print(f"\n📊 Eventi validi: {len(extraction.events)} · scartati: {len(extraction.rejected)}"
          f" · citazioni HTML non ritrovate: {len(extraction.unverified_quotes)}")
    for item in extraction.rejected[:5]:
        print(f"   ✗ {item['reason'][:200]}")
    print(f"   Fréjus: {snapshot.quick_status.frejus_next_block}")
    print(f"   Monte Bianco: {snapshot.quick_status.monte_bianco_next_block}")


def run_from_raw(args, now) -> int:
    content = args.from_raw.read_text(encoding="utf-8")
    try:
        content = json.loads(content).get("raw_response", content)  # accetta anche un file di storico
    except (json.JSONDecodeError, AttributeError):
        pass
    try:
        events, rejected = parse_events(content)
    except ValueError as err:
        print(f"❌ Risposta salvata non utilizzabile: {err}")
        return 1
    extraction = Extraction(events=events, rejected=rejected, raw_text=content)
    snapshot = build_snapshot(events, now, WINDOW_DAYS)
    _summary(snapshot, extraction)
    if too_many_rejected(extraction):
        print("\n❌ Più eventi scartati che validi: snapshot non scritto.")
        return 1
    size = write_snapshot(args.out, snapshot)
    print(f"\n✅ Scritto {args.out} ({size // 1024} kB) da risposta salvata, nessuna chiamata API.")
    return 0


def publish_reused(args, now, corpus, fingerprint, source_path, raw_text) -> int | None:
    """Fonti identiche all'ultima run pubblicata oggi: stessa risposta, nessuna chiamata API.

    Lo snapshot viene comunque ricalcolato con l'ora attuale, quindi "Aggiornato" dice
    il vero: le fonti sono state ricontrollate adesso e non è cambiato nulla.
    None = risposta salvata non più valida o non pubblicabile: si chiama Gemini.
    """
    try:
        events, rejected = parse_events(raw_text)
    except ValueError:
        return None
    extraction = Extraction(events=events, rejected=rejected, raw_text=raw_text)
    if too_many_rejected(extraction):
        return None
    snapshot = build_snapshot(events, now, WINDOW_DAYS)
    record_path = history_path(args.history_dir, snapshot)
    record = history_record(snapshot, extraction, corpus.reports, True, fingerprint, reused_from=source_path.as_posix())
    # Record leggero: eventi e risposta stanno già nella run originale (~2 kB invece di ~33 kB).
    record.update(events=[], raw_response="")
    if record_path != source_path:  # stesso minuto dell'originale: non sovrascriverlo
        write_json_atomic(record_path, record)
    _summary(snapshot, extraction)
    print(f"   🗂️ storico: {record_path}")
    size = write_snapshot(args.out, snapshot)
    print(f"\n✅ Fonti invariate rispetto a {source_path.as_posix()}: eventi riusati, nessuna chiamata API. "
          f"Scritto {args.out} ({size // 1024} kB).")
    return 0


def run(argv=None) -> int:
    _utf8_console()
    args = parse_args(argv)
    now = datetime.now(ROME)

    if args.from_raw:
        return run_from_raw(args, now)

    if args.min_interval and not args.dry_run:
        age = fresh_minutes(args.out, now)
        if age is not None and age < args.min_interval:
            print(f"⏭️ {args.out} generato {age:.0f} min fa (< {args.min_interval}): run saltata, nessuna chiamata API.")
            return 0

    print(f"🚦 Pipeline v2 — {'DRY-RUN' if args.dry_run else 'run completa'} ({now:%Y-%m-%d %H:%M})")
    corpus = ingest_all(today=now.date())
    ok = sum(1 for r in corpus.reports if r.ok)
    pdfs = [d for d in corpus.documents if d.kind == "pdf"]
    images = sum(1 for d in corpus.documents if d.kind == "image")
    print(f"\n📚 Fonti raggiunte {ok}/{len(corpus.reports)} · {len(pdfs)} PDF "
          f"({sum(len(d.data) for d in pdfs) // 1024} kB) · {images} immagini · "
          f"{sum(len(d.text) for d in corpus.documents)} caratteri di testo")

    missing = missing_corridors(corpus.reports)
    if missing:
        print(f"\n❌ Nessuna fonte raggiunta per: {', '.join(missing)}. Snapshot non scritto.")
        return 1
    fingerprint = input_fingerprint(corpus, today=now.date(), window_days=WINDOW_DAYS)
    if args.dry_run:
        print(f"\n🔑 Impronta fonti: {fingerprint[:16]}")
        print("✅ Dry-run completato: nessuna chiamata API, nessun file scritto.")
        return 0

    reusable = reusable_response(args.history_dir, fingerprint, now.date())
    if reusable:
        outcome = publish_reused(args, now, corpus, fingerprint, *reusable)
        if outcome is not None:
            return outcome

    from google import genai

    load_secrets()
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        print(f"\n❌ GEMINI_API_KEY non impostata: inseriscila in {SECRETS_FILE} (o nel secret della CI).")
        return 1

    try:
        extraction = extract(corpus, today=now.date(), window_days=WINDOW_DAYS, client=genai.Client(api_key=api_key))
    except Exception as err:
        print(f"\n❌ Estrazione fallita: {type(err).__name__}: {str(err)[:300]}. Snapshot non scritto.")
        return 1

    snapshot = build_snapshot(extraction.events, now, WINDOW_DAYS)
    publish = not too_many_rejected(extraction)
    record_path = history_path(args.history_dir, snapshot)
    write_json_atomic(record_path, history_record(snapshot, extraction, corpus.reports, publish, fingerprint))
    _summary(snapshot, extraction)
    print(f"   🗂️ storico: {record_path}")

    if not publish:
        print("\n❌ Più eventi scartati che validi: snapshot non scritto (vedi storico).")
        return 1
    size = write_snapshot(args.out, snapshot)
    print(f"\n✅ Scritto {args.out} ({size // 1024} kB).")
    return 0


if __name__ == "__main__":
    sys.exit(run())
