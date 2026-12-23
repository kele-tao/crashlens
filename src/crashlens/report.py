"""Renderers: terminal summary, deterministic JSON and a self-contained HTML report."""

from __future__ import annotations

import json
import textwrap
from datetime import datetime

from . import __version__
from .cluster import Cluster, summary
from .fingerprint import fingerprint_parts, normalise_message, normalise_type
from .htmlreport import MAX_HTML_CLUSTERS, render_html, short_time
from .models import Crash
from .repo import Repo
from .style import Painter

BAR_WIDTH = 34
DETAIL_LABEL_WIDTH = 12
WRAP_WIDTH = 98

__all__ = [
    "BAR_WIDTH",
    "MAX_HTML_CLUSTERS",
    "cluster_payload",
    "dump_json",
    "render_html",
    "render_terminal",
    "report_payload",
    "short_time",
]


def _local_iso(stamp: datetime | None) -> str | None:
    return stamp.isoformat() if stamp is not None else None


def cluster_payload(cluster: Cluster, repo: Repo | None) -> dict[str, object]:
    """JSON-safe description of one cluster."""
    sample = cluster.sample
    assert sample is not None
    actionable, deepest = cluster.actionable(repo)
    payload: dict[str, object] = {
        "fingerprint": cluster.key,
        "label": cluster.label,
        "count": cluster.count,
        "languages": cluster.languages,
        "exception": normalise_type(sample.exception_type),
        "message": normalise_message(sample.message),
        "chain": cluster.signature_chain(),
        "first_seen": _local_iso(cluster.first_seen),
        "last_seen": _local_iso(cluster.last_seen),
        "sources": cluster.sources,
        "signature": list(fingerprint_parts(sample)),
        "diagnoses": [diagnosis.as_dict() for diagnosis in cluster.diagnoses()],
        "sample_traceback": sample.raw,
    }
    if actionable is not None:
        payload["actionable"] = {
            "file": actionable.file,
            "line": actionable.line,
            "function": actionable.function,
            "location": actionable.location,
            "owned": bool(repo is not None and repo.is_owned(actionable)),
        }
    else:
        payload["actionable"] = None
    payload["deepest"] = (
        {
            "file": deepest.file,
            "line": deepest.line,
            "function": deepest.function,
        }
        if deepest is not None
        else None
    )
    return payload


def report_payload(
    clusters: list[Cluster],
    crashes: list[Crash],
    repo: Repo | None,
    limit: int | None = None,
) -> dict[str, object]:
    """Full JSON document produced by `cluster --json`."""
    selected = clusters if limit is None else clusters[:limit]
    return {
        "tool": "crashlens",
        "version": __version__,
        "generated_by": "crashlens cluster",
        "summary": summary(crashes),
        "repo": str(repo.root) if repo is not None else None,
        "clusters": [cluster_payload(cluster, repo) for cluster in selected],
        "omitted_clusters": max(0, len(clusters) - len(selected)),
    }


def _detail_rows(
    label: str, value: str, painter: Painter, width: int, colour: str | None = None
) -> list[str]:
    """One label/value detail row, wrapped with a hanging indent under the value."""
    gutter = " " * 3
    pad = label.ljust(DETAIL_LABEL_WIDTH) if label else " " * DETAIL_LABEL_WIDTH
    indent = gutter + " " * (DETAIL_LABEL_WIDTH + 2)
    wrapped = textwrap.wrap(
        value,
        width=max(30, width - len(indent)),
        break_long_words=False,
        break_on_hyphens=False,
    ) or [""]
    first_value = painter.paint(wrapped[0], colour) if colour else wrapped[0]
    rows = [gutter + painter.dim(pad) + "  " + first_value]
    for extra in wrapped[1:]:
        rows.append(indent + (painter.paint(extra, colour) if colour else extra))
    return rows


def render_terminal(
    clusters: list[Cluster],
    crashes: list[Crash],
    repo: Repo | None,
    painter: Painter,
    limit: int | None = None,
    show_hints: bool = True,
    width: int = WRAP_WIDTH,
    new_keys: set[str] | None = None,
) -> str:
    """Terminal report: one ranked table followed by per-cluster details."""
    out: list[str] = []
    data = summary(crashes)
    languages = data["languages"]
    language_text = ", ".join(
        key + " " + str(value) for key, value in sorted(languages.items())  # type: ignore[union-attr]
    )
    out.append(
        painter.bold(str(data["crashes"]))
        + (" crash in " if data["crashes"] == 1 else " crashes in ")
        + painter.bold(str(len(clusters)))
        + (" cluster" if len(clusters) == 1 else " clusters")
        + (("  [" + language_text + "]") if language_text else "")
    )
    if data["first_seen"] and data["last_seen"]:
        out.append(
            painter.dim("window  ")
            + str(data["first_seen"]).replace("T", " ")[:19]
            + " .. "
            + str(data["last_seen"]).replace("T", " ")[:19]
        )
    out.append("")
    selected = clusters if limit is None else clusters[:limit]
    if not selected:
        out.append(painter.yellow("no crashes found"))
        out.append("hint: pass a log file or a directory containing *.log files")
        return "\n".join(out)
    fresh = set(new_keys or ())
    peak = max(cluster.count for cluster in selected)
    out.append(
        painter.dim("  #  count  bar") + painter.dim(" " * (BAR_WIDTH - 2)) + painter.dim("fingerprint   cluster")
    )
    for rank, cluster in enumerate(selected, 1):
        filled = max(1, round(BAR_WIDTH * cluster.count / peak))
        ink = "\x1b[33m" if rank == 1 else "\x1b[36m"
        bar = painter.paint("#" * filled, ink) + painter.dim("-" * (BAR_WIDTH - filled))
        badge = painter.paint(" NEW ", "\x1b[1m", "\x1b[41m", "\x1b[97m") if cluster.key in fresh else ""
        out.append(
            "  "
            + str(rank).rjust(1)
            + "  "
            + painter.bold(str(cluster.count).rjust(5))
            + "  "
            + bar
            + "  "
            + painter.dim(cluster.key)
            + "  "
            + cluster.label
            + badge
        )
    out.append("")
    for rank, cluster in enumerate(selected, 1):
        sample = cluster.sample
        assert sample is not None
        actionable, _ = cluster.actionable(repo)
        out.append(
            painter.cyan("#" + str(rank))
            + " "
            + painter.bold(cluster.label)
            + "  "
            + painter.yellow(str(cluster.count) + "x")
            + painter.dim(
                "  "
                + short_time(cluster.first_seen)
                + " -> "
                + short_time(cluster.last_seen)
                + "  "
                + ", ".join(cluster.languages)
            )
            + (painter.red("  [new]") if cluster.key in fresh else "")
        )
        if sample.message:
            message = normalise_message(sample.message)
            out.extend(_detail_rows("message", message, painter, width))
        if len(sample.segments) > 1:
            out.extend(_detail_rows("chain", " <- ".join(cluster.signature_chain()), painter, width))
        if actionable is not None:
            out.extend(_detail_rows("actionable", actionable.location, painter, width))
        if show_hints:
            for diagnosis in cluster.diagnoses()[:1]:
                out.extend(
                    _detail_rows(
                        "root cause",
                        diagnosis.title + "  [" + diagnosis.rule + "]",
                        painter,
                        width,
                        "\x1b[1m",
                    )
                )
                out.extend(_detail_rows("next step", diagnosis.next_step, painter, width))
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def dump_json(payload: dict[str, object]) -> str:
    """Deterministic JSON: sorted keys, two space indent, trailing newline."""
    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
