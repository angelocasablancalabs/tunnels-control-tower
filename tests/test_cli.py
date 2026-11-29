import json

from pipeline.__main__ import missing_corridors, run, too_many_rejected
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
