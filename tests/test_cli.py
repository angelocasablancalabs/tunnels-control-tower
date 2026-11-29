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
    assert snapshot["schema_version"] == 2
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
