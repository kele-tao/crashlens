"""Baseline file tests: write, load, compare, and the CLI gate contract."""

from __future__ import annotations

import json
import pathlib

import pytest

from crashlens import __version__
from crashlens.baseline import (
    BaselineError,
    baseline_document,
    compare,
    fingerprints_from_document,
    load_baseline,
    write_baseline,
)
from crashlens.cli import main
from crashlens.engine import analyse

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"
PY_LOG = str(EXAMPLES / "python_error.log")
GO_LOG = str(EXAMPLES / "go_panic.log")


def run(argv: list[str], capsys) -> tuple[int, str, str]:
    code = main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_write_then_load_round_trips(tmp_path: pathlib.Path) -> None:
    analysis = analyse([str(EXAMPLES)])
    target = tmp_path / "nested" / "baseline.json"
    written, count = write_baseline(target, analysis.clusters, __version__)
    assert written == target
    assert count == len(analysis.clusters)
    assert load_baseline(target) == {cluster.key for cluster in analysis.clusters}


def test_baseline_document_is_sorted_and_deduplicated() -> None:
    document = baseline_document(["bbb", "aaa", "aaa"], "9.9.9")
    assert document["fingerprints"] == ["aaa", "bbb"]
    assert document["tool"] == "crashlens"
    assert document["version"] == "9.9.9"


def test_compare_splits_known_new_and_gone(tmp_path: pathlib.Path) -> None:
    analysis = analyse([str(EXAMPLES)])
    keys = [cluster.key for cluster in analysis.clusters]
    diff = compare(analysis.clusters, {keys[0], "ffffffffffff"})
    assert diff.known == frozenset({keys[0]})
    assert diff.new == frozenset(keys[1:])
    assert diff.gone == frozenset({"ffffffffffff"})
    assert diff.is_new(analysis.clusters[1])


def test_cluster_json_output_is_accepted_as_a_baseline(tmp_path: pathlib.Path) -> None:
    document = {"tool": "crashlens", "clusters": [{"fingerprint": "abc123def456"}, {"x": 1}]}
    path = tmp_path / "report.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    assert load_baseline(path) == {"abc123def456"}


def test_utf16_and_bom_encoded_baselines_load(tmp_path: pathlib.Path) -> None:
    payload = json.dumps({"fingerprints": ["abc123def456"]})
    utf16 = tmp_path / "powershell.json"
    utf16.write_bytes(payload.encode("utf-16"))
    bom = tmp_path / "bom.json"
    bom.write_bytes(b"\xef\xbb\xbf" + payload.encode("utf-8"))
    assert load_baseline(utf16) == {"abc123def456"}
    assert load_baseline(bom) == {"abc123def456"}


def test_bad_baselines_raise_actionable_errors(tmp_path: pathlib.Path) -> None:
    with pytest.raises(BaselineError, match="not found"):
        load_baseline(tmp_path / "nope.json")
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(BaselineError, match="not valid JSON"):
        load_baseline(broken)
    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"fingerprints": []}), encoding="utf-8")
    with pytest.raises(BaselineError, match="no fingerprints"):
        load_baseline(empty)
    with pytest.raises(BaselineError, match="no 'fingerprints' list"):
        fingerprints_from_document({"tool": "crashlens"})
    with pytest.raises(BaselineError, match="JSON object"):
        fingerprints_from_document(["abc"])


def test_cli_write_baseline_then_compare_clean(capsys, tmp_path: pathlib.Path) -> None:
    baseline = tmp_path / "run.json"
    code, _, err = run(
        ["cluster", PY_LOG, "--write-baseline", str(baseline), "--no-color"], capsys
    )
    assert code == 0
    assert "wrote baseline" in err
    assert len(load_baseline(baseline)) == 1
    code, out, _ = run(["cluster", PY_LOG, "--baseline", str(baseline), "--no-color"], capsys)
    assert code == 0
    assert "NEW" not in out
    assert "0 new clusters" in out
    assert "1 known" in out


def test_cli_baseline_flags_a_new_cluster(capsys, tmp_path: pathlib.Path) -> None:
    baseline = tmp_path / "run.json"
    run(["cluster", PY_LOG, "--write-baseline", str(baseline), "--no-color"], capsys)
    code, out, _ = run(
        ["cluster", str(EXAMPLES), "--baseline", str(baseline), "--no-color"], capsys
    )
    assert code == 1
    assert "[new]" in out
    assert "new clusters" in out
    assert "gone since the baseline" not in out


def test_cli_baseline_json_block_and_exit_code(capsys, tmp_path: pathlib.Path) -> None:
    baseline = tmp_path / "run.json"
    run(["cluster", PY_LOG, "--write-baseline", str(baseline), "--no-color"], capsys)
    code, out, _ = run(["cluster", str(EXAMPLES), "--baseline", str(baseline), "--json"], capsys)
    assert code == 1
    payload = json.loads(out)
    block = payload["baseline"]
    assert block["new_count"] == len(block["new"])
    assert block["new_count"] >= 1
    assert block["known_count"] == 1
    assert block["new"] == sorted(block["new"])
    assert block["gone"] == []


def test_cli_without_baseline_keeps_json_exit_zero(capsys) -> None:
    code, _, _ = run(["cluster", str(EXAMPLES), "--json"], capsys)
    assert code == 0


def test_cli_html_marks_new_clusters(capsys, tmp_path: pathlib.Path) -> None:
    baseline = tmp_path / "run.json"
    report = tmp_path / "report.html"
    run(["cluster", PY_LOG, "--write-baseline", str(baseline), "--no-color"], capsys)
    code, _, _ = run(
        ["cluster", str(EXAMPLES), "--baseline", str(baseline), "--html", str(report), "--json"],
        capsys,
    )
    assert code == 1
    html = report.read_text(encoding="utf-8")
    assert 'class="new"' in html
    assert 'class="cluster is-new"' in html


def test_cli_missing_or_broken_baseline_is_a_usage_error(capsys, tmp_path: pathlib.Path) -> None:
    code, _, err = run(["cluster", PY_LOG, "--baseline", str(tmp_path / "nope.json")], capsys)
    assert code == 2
    assert "baseline not found" in err
    broken = tmp_path / "broken.json"
    broken.write_text("nope", encoding="utf-8")
    code, _, err = run(["cluster", PY_LOG, "--baseline", str(broken)], capsys)
    assert code == 2
    assert "not valid JSON" in err


def test_cli_write_baseline_ignores_rare_clusters_below_min_count(capsys, tmp_path: pathlib.Path) -> None:
    baseline = tmp_path / "run.json"
    code, _, _ = run(
        ["cluster", str(EXAMPLES), "--min-count", "2", "--write-baseline", str(baseline)],
        capsys,
    )
    assert code == 0
    assert len(load_baseline(baseline)) == 3


def test_cli_baseline_flags_a_new_cluster_below_top(capsys, tmp_path: pathlib.Path) -> None:
    baseline = tmp_path / "run.json"
    run(["cluster", str(EXAMPLES), "--write-baseline", str(baseline), "--no-color"], capsys)
    analysis = analyse([str(EXAMPLES)])
    dropped = analysis.clusters[1].key
    kept = [cluster.key for cluster in analysis.clusters if cluster.key != dropped]
    baseline.write_text(json.dumps({"fingerprints": kept}), encoding="utf-8")
    # --top 1 shows only the already-known #1 cluster, yet the new one still fails the gate.
    code, out, _ = run(
        ["cluster", str(EXAMPLES), "--baseline", str(baseline), "--top", "1", "--no-color"],
        capsys,
    )
    assert code == 1
    assert "NEW" not in out
    assert "1 new cluster" in out
    assert "compared with " + str(baseline) in out


def test_baseline_gate_is_quiet_when_the_same_crash_is_gone(capsys, tmp_path: pathlib.Path) -> None:
    baseline = tmp_path / "run.json"
    run(["cluster", GO_LOG, "--write-baseline", str(baseline), "--no-color"], capsys)
    code, out, _ = run(["cluster", PY_LOG, "--baseline", str(baseline), "--no-color"], capsys)
    assert code == 1
    assert "1 gone since the baseline" in out
