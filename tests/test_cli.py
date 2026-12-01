import json

from pipeline.__main__ import load_secrets, missing_corridors, run, too_many_rejected
from pipeline.extract import Extraction
from pipeline.ingest import SourceReport
from pipeline.publish import write_json_atomic
from tests.test_extract import raw_event


def test_write_json_atomic_leaves_no_temp_file(tmp_path):
    target = tmp_path / "sub" / "out.json"
    write_json_atomic(target, {"città": "Modane"})
    assert json.loads(target.read_text(encoding="utf-8")) == {"città": "Modane"}
    assert [p.name for p in target.parent.iterdir()] == ["out.json"]


def test_missing_corridors():
    reports = [SourceReport("sftrf_t4", "u", ok=True), SourceReport("tmb_geie", "u", ok=False)]
    assert missing_corridors(reports) == ["monte_bianco"]
    reports.append(SourceReport("atmb", "u", ok=True))
    assert missing_corridors(reports) == []


def test_too_many_rejected():
    assert not too_many_rejected(Extraction(events=[], rejected=[]))
    assert too_many_rejected(Extraction(events=[], rejected=[{"reason": "x"}]))


def test_from_raw_writes_snapshot_without_api(tmp_path, capsys):
    raw = tmp_path / "raw.json"
    raw.write_text(json.dumps({"events": [raw_event()]}), encoding="utf-8")
    out = tmp_path / "traffic_data_v2.json"

    assert run(["--from-raw", str(raw), "--out", str(out)]) == 0
    snapshot = json.loads(out.read_text(encoding="utf-8"))
    assert snapshot["schema_version"] == 3
    assert len(snapshot["days"]) == 10
    assert "nessuna chiamata API" in capsys.readouterr().out


def test_from_raw_refuses_mostly_invalid_response(tmp_path):
    raw = tmp_path / "raw.json"
    raw.write_text(json.dumps({"events": [raw_event(end="2026-11-30T20:00")]}), encoding="utf-8")
    out = tmp_path / "out.json"
    assert run(["--from-raw", str(raw), "--out", str(out)]) == 1
    assert not out.exists()


def test_secrets_file_is_read_but_native_env_wins(tmp_path, monkeypatch):
    secrets = tmp_path / "secrets.env"
    secrets.write_text("TCT_TEST_KEY=dal-file\nTCT_TEST_OTHER=dal-file\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)  # nessun .env locale
    monkeypatch.delenv("TCT_TEST_KEY", raising=False)
    monkeypatch.setenv("TCT_TEST_OTHER", "nativa")

    load_secrets(secrets)

    import os
    assert os.environ["TCT_TEST_KEY"] == "dal-file"
    assert os.environ["TCT_TEST_OTHER"] == "nativa"
    monkeypatch.delenv("TCT_TEST_KEY")


def test_missing_secrets_file_is_not_an_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    load_secrets(tmp_path / "assente.env")


def test_empty_placeholder_does_not_hide_local_env(tmp_path, monkeypatch):
    secrets = tmp_path / "secrets.env"
    secrets.write_text("TCT_TEST_KEY=\n", encoding="utf-8")
    (tmp_path / ".env").write_text("TCT_TEST_KEY=dal-env-locale\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TCT_TEST_KEY", raising=False)

    load_secrets(secrets)

    import os
    assert os.environ["TCT_TEST_KEY"] == "dal-env-locale"
    monkeypatch.delenv("TCT_TEST_KEY")


def test_min_interval_skips_recent_snapshot_without_network(tmp_path, monkeypatch, capsys):
    from datetime import datetime, timedelta

    from pipeline.models import ROME

    out = tmp_path / "v2.json"
    recent = datetime.now(ROME) - timedelta(minutes=30)
    out.write_text(json.dumps({"generated_at": recent.isoformat()}), encoding="utf-8")

    def no_network(**_):
        raise AssertionError("la raccolta non doveva partire")

    monkeypatch.setattr("pipeline.__main__.ingest_all", no_network)
    assert run(["--out", str(out), "--min-interval", "100"]) == 0
    assert "run saltata" in capsys.readouterr().out


def test_fresh_minutes_handles_missing_or_bad_files(tmp_path):
    from datetime import datetime

    from pipeline.__main__ import fresh_minutes
    from pipeline.models import ROME

    now = datetime.now(ROME)
    assert fresh_minutes(tmp_path / "assente.json", now) is None
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    assert fresh_minutes(bad, now) is None


# --------------------------------------------------------------------------
# Riuso degli eventi quando le fonti non sono cambiate (nessuna chiamata API)
# --------------------------------------------------------------------------


def _fake_corpus(text="Testo di prova, non è un comunicato reale."):
    from pipeline.ingest import Corpus, Document
    from pipeline.sources import SOURCES

    docs = [Document(s["key"], s["label"], s["url"], "html", text=text) for s in SOURCES]
    reports = [SourceReport(s["key"], s["url"], ok=True) for s in SOURCES]
    return Corpus(documents=docs, reports=reports)


RAW_OK = json.dumps({"events": [raw_event()]})


def _write_record(history_dir, day, hhmm, fingerprint, raw=RAW_OK, published=True):
    path = history_dir / f"{day:%Y-%m-%d}" / f"{hhmm}.json"
    write_json_atomic(path, {
        "published": published,
        "input_fingerprint": fingerprint,
        "raw_response": raw,
    })
    return path


def test_fingerprint_changes_with_sources_and_day():
    from datetime import date

    from pipeline.extract import input_fingerprint

    day = date(2026, 12, 1)
    base = input_fingerprint(_fake_corpus(), today=day, window_days=10)
    assert base == input_fingerprint(_fake_corpus(), today=day, window_days=10)
    assert base != input_fingerprint(_fake_corpus("Testo cambiato."), today=day, window_days=10)
    assert base != input_fingerprint(_fake_corpus(), today=date(2026, 12, 2), window_days=10)


def test_reusable_response_only_from_latest_published_run_of_today(tmp_path):
    from datetime import date

    from pipeline.publish import reusable_response

    day = date(2026, 12, 1)
    first = _write_record(tmp_path, day, "1015", "aaa")

    assert reusable_response(tmp_path, "aaa", day) == (first, RAW_OK)
    assert reusable_response(tmp_path, "bbb", day) is None                # fonti cambiate
    assert reusable_response(tmp_path, "aaa", date(2026, 12, 2)) is None  # altro giorno
    assert reusable_response(tmp_path, "", day) is None

    _write_record(tmp_path, day, "1115", "aaa", raw="", published=False)  # run scartata: ignorata
    assert reusable_response(tmp_path, "aaa", day) == (first, RAW_OK)
    _write_record(tmp_path, day, "1215", "ccc")                           # l'ultima pubblicata è diversa
    assert reusable_response(tmp_path, "aaa", day) is None
    _write_record(tmp_path, day, "1315", "aaa", raw="")                   # risposta assente
    assert reusable_response(tmp_path, "aaa", day) is None


def test_reusable_response_follows_reused_from(tmp_path):
    from datetime import date

    from pipeline.publish import reusable_response

    day = date(2026, 12, 1)
    original = _write_record(tmp_path, day, "1015", "aaa")
    light = tmp_path / "2026-12-01" / "1115.json"
    write_json_atomic(light, {"published": True, "input_fingerprint": "aaa", "raw_response": "",
                              "reused_from": original.as_posix()})
    assert reusable_response(tmp_path, "aaa", day) == (original, RAW_OK)

    original.unlink()  # originale sparito: nessun riuso, si chiama Gemini
    assert reusable_response(tmp_path, "aaa", day) is None


def test_unchanged_sources_publish_without_calling_gemini(tmp_path, monkeypatch, capsys):
    from datetime import datetime

    from pipeline.derive import WINDOW_DAYS
    from pipeline.extract import input_fingerprint
    from pipeline.models import ROME

    corpus = _fake_corpus()
    today = datetime.now(ROME).date()
    history = tmp_path / "history"
    fingerprint = input_fingerprint(corpus, today=today, window_days=WINDOW_DAYS)
    source = _write_record(history, today, "0001", fingerprint)

    def no_gemini(*_, **__):
        raise AssertionError("Gemini non doveva essere chiamato")

    monkeypatch.setattr("pipeline.__main__.ingest_all", lambda **_: corpus)
    monkeypatch.setattr("pipeline.__main__.extract", no_gemini)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    out = tmp_path / "traffic_data.json"

    assert run(["--out", str(out), "--history-dir", str(history)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["schema_version"] == 3
    records = sorted((history / f"{today:%Y-%m-%d}").glob("*.json"))
    latest = json.loads(records[-1].read_text(encoding="utf-8"))
    assert latest["reused_from"] == source.as_posix()
    assert latest["input_fingerprint"] == fingerprint
    assert latest["raw_response"] == "" and latest["events"] == []  # record leggero

    from pipeline.publish import reusable_response

    # la run successiva risale all'originale attraverso il rimando
    assert reusable_response(history, fingerprint, today) == (source, RAW_OK)
    assert "nessuna chiamata API" in capsys.readouterr().out


def test_changed_sources_still_call_gemini(tmp_path, monkeypatch):
    from datetime import datetime

    from pipeline.models import ROME

    today = datetime.now(ROME).date()
    history = tmp_path / "history"
    _write_record(history, today, "0001", "impronta-vecchia")
    called = []

    def fake_extract(*_, **__):
        called.append(True)
        raise RuntimeError("estrazione finta")

    monkeypatch.setattr("pipeline.__main__.ingest_all", lambda **_: _fake_corpus())
    monkeypatch.setattr("pipeline.__main__.extract", fake_extract)
    monkeypatch.setattr("pipeline.__main__.load_secrets", lambda: None)
    monkeypatch.setenv("GEMINI_API_KEY", "chiave-finta-per-test")

    assert run(["--out", str(tmp_path / "out.json"), "--history-dir", str(history)]) == 1
    assert called == [True]
