"""Interactive HTML dashboard tests: structure, escaping, interactivity hooks, blame."""

from __future__ import annotations

import pathlib

from crashlens.cluster import Cluster, cluster_crashes, rank
from crashlens.engine import analyse
from crashlens.htmlreport import MAX_HTML_CLUSTERS, render_html
from crashlens.parsers import parse_paths, parse_text

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"
DEMO = EXAMPLES / "demo_repo"
STAMP = "2025-01-01T00:00:00"


def analysis():
    return analyse([str(EXAMPLES)], repo_path=str(DEMO))


def test_report_is_a_self_contained_document() -> None:
    data = analysis()
    text = render_html(data.clusters, data.crashes, data.repo, generated_at=STAMP)
    assert text.startswith("<!doctype html>")
    assert text.rstrip().endswith("</html>")
    for banned in ("http://", "https://", "<link", "<script src", " src="):
        assert banned not in text
    assert "<style>" in text and "<script>" in text


def test_report_exposes_the_interaction_hooks() -> None:
    data = analysis()
    text = render_html(data.clusters, data.crashes, data.repo, generated_at=STAMP)
    for marker in (
        'id="q"',
        'id="count"',
        'id="empty"',
        'id="expand"',
        'id="collapse"',
        'id="theme"',
        'data-theme="dark"',
        'data-filter="all"',
        'data-filter="python"',
        'data-lang="rust"',
        'data-copy="',
    ):
        assert marker in text, "missing hook: " + marker


def test_first_cluster_is_open_and_the_rest_start_collapsed() -> None:
    data = analysis()
    text = render_html(data.clusters, data.crashes, data.repo, generated_at=STAMP)
    assert text.count("<details class=\"cluster") == len(data.clusters)
    assert text.count("<details class=\"cluster") - text.count(' open>') == len(data.clusters) - 1
    assert text.count("<details class=\"cluster") == text.count("</details>")


def test_detail_panels_carry_diagnosis_source_and_blame() -> None:
    data = analysis()
    text = render_html(data.clusters, data.crashes, data.repo, generated_at=STAMP)
    assert "Code indexes a mapping key that the payload does not contain" in text
    assert "next step" in text
    assert "Priya Nair" in text
    assert "a56bbe2" in text
    assert "days after that commit" in text
    assert "document[&quot;items&quot;]" in text
    assert "sample traceback" in text


def test_exception_chain_is_rendered_for_chained_crashes() -> None:
    data = analysis()
    text = render_html(data.clusters, data.crashes, data.repo, generated_at=STAMP)
    assert '<span class="eyebrow">chain</span>' in text
    assert "<code>KeyError</code><span class=\"arrow\">→</span><code>RuntimeError</code>" in text


def test_report_without_repository_asks_for_one() -> None:
    crashes = parse_paths([str(EXAMPLES / "go_panic.log")])
    text = render_html(cluster_crashes(crashes), crashes, None, generated_at=STAMP)
    assert "not provided" in text
    assert "No repository given" in text
    assert "source not found" not in text


def test_search_attribute_matches_title_case_message_and_file() -> None:
    data = analysis()
    text = render_html(data.clusters, data.crashes, data.repo, generated_at=STAMP)
    attributes = [
        chunk.split('"', 1)[0]
        for chunk in text.split('data-search="')[1:]
    ]
    joined = "\n".join(attributes)
    assert "order enrichment failed for checkout" in joined
    assert "pipeline.py" in joined
    assert "not in the original case" not in joined
    assert "Order Enrichment" not in joined


def test_hostile_text_is_escaped_in_text_and_attributes() -> None:
    crash = parse_paths([str(EXAMPLES / "node_async_error.log")])[0]
    crash.segments[0] = crash.segments[0].__class__(
        exception_type="Error",
        message='<script>alert("x")</script> and <img src=x>',
        frames=crash.segments[0].frames,
    )
    clusters = rank(cluster_crashes([crash]))
    text = render_html(clusters, [crash], None, generated_at=STAMP)
    assert "<script>alert" not in text
    assert "<img src=x>" not in text
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in text
    # The summary block must stay a single well-formed attributes pair.
    assert text.count('data-search="') == 1


def test_ansi_escapes_are_stripped_from_tracebacks() -> None:
    crash = parse_text(
        "Traceback (most recent call last):\n"
        '  File "/srv/app/x.py", line 1, in f\n'
        "    boom()\n"
        "\x1b[31mValueError: bad\x1b[0m\n"
    )[0]
    crash.raw = "\x1b[31mraw\x1b[0m line"
    text = render_html(cluster_crashes([crash]), [crash], None, generated_at=STAMP)
    assert "\x1b" not in text


def test_new_badge_is_opt_in() -> None:
    data = analysis()
    plain = render_html(data.clusters, data.crashes, data.repo, generated_at=STAMP)
    assert 'class="new"' not in plain
    first_key = data.clusters[0].key
    marked = render_html(
        data.clusters, data.crashes, data.repo, generated_at=STAMP, new_keys={first_key}
    )
    assert marked.count('class="new"') == 1
    assert 'class="cluster is-new"' in marked


def test_report_is_byte_identical_for_the_same_input() -> None:
    first = analysis()
    second = analysis()
    a = render_html(first.clusters, first.crashes, first.repo, generated_at=STAMP)
    b = render_html(second.clusters, second.crashes, second.repo, generated_at=STAMP)
    assert a == b


def test_long_cluster_lists_are_capped_with_a_note() -> None:
    crash = parse_paths([str(EXAMPLES / "go_panic.log")])[0]
    clusters = [
        Cluster(key=f"{index:012x}", crashes=[crash], sample=crash)
        for index in range(MAX_HTML_CLUSTERS + 1)
    ]
    text = render_html(clusters, [crash], None, generated_at=STAMP)
    assert text.count("<details class=\"cluster") == MAX_HTML_CLUSTERS
    assert "Showing the top " + str(MAX_HTML_CLUSTERS) + " of " + str(MAX_HTML_CLUSTERS + 1) in text


def test_empty_input_renders_a_helpful_empty_state() -> None:
    text = render_html([], [], None, generated_at=STAMP)
    assert "No crash clusters found" in text
    assert "<details" not in text
