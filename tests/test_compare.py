import json

from pipeline.compare import compare_snapshots, run, to_markdown


def snapshot(statuses, updated="2026-11-29 22:09", generated="2026-11-29T22:09:00+01:00"):
    return {
        "last_updated": updated,
        "generated_at": generated,
        "days": [
            {"date": d, "frejus": {"status": f, "title": f"F {d}"}, "monte_bianco": {"status": m, "title": f"M {d}"}}
            for d, f, m in statuses
        ],
    }


def test_compare_counts_matches_and_handles_missing_v1_days():
    v1 = snapshot([("2026-11-30", "BLOCCO_TOTALE", "RESTRIZIONE")])
    v2 = snapshot([("2026-11-30", "BLOCCO_TOTALE", "REGOLARE"), ("2026-12-01", "REGOLARE", "REGOLARE")])
    report = compare_snapshots(v1, v2)
    assert (report["matches"], report["cells"]) == (1, 4)
    missing = [r for r in report["rows"] if r["date"] == "2026-12-01"]
    assert all(r["v1_status"] is None and not r["match"] for r in missing)

    md = to_markdown(report)
    assert "**Stato identico: 1/4**" in md
    assert "| 2026-11-30 | Monte Bianco | RESTRIZIONE | REGOLARE | M 2026-11-30 |" in md
    assert "| 2026-12-01 | Fréjus | — | REGOLARE |" in md


def test_compare_cli_writes_report_and_summary(tmp_path):
    v1, v2 = tmp_path / "v1.json", tmp_path / "v2.json"
    v1.write_text(json.dumps(snapshot([("2026-11-30", "REGOLARE", "REGOLARE")])), encoding="utf-8")
    v2.write_text(json.dumps(snapshot([("2026-11-30", "REGOLARE", "REGOLARE")])), encoding="utf-8")
    summary = tmp_path / "summary.md"

    assert run(["--v1", str(v1), "--v2", str(v2), "--out-dir", str(tmp_path / "cmp"), "--summary", str(summary)]) == 0
    saved = json.loads((tmp_path / "cmp" / "2026-11-29" / "2209.json").read_text(encoding="utf-8"))
    assert saved["matches"] == 2
    assert "Stato identico: 2/2" in summary.read_text(encoding="utf-8")


def test_compare_cli_reports_unreadable_input(tmp_path):
    assert run(["--v1", str(tmp_path / "x.json"), "--v2", str(tmp_path / "y.json")]) == 2
