"""Baseline fingerprints: remember yesterday's noise so CI fails only on new bugs.

A baseline is a small JSON document listing fingerprint keys:

    {"fingerprints": ["44e2098e24b9", ...], "tool": "crashlens", "version": "1.1.0"}

`crashlens cluster logs --write-baseline .crashlens.json` creates it and a later
`crashlens cluster logs --baseline .crashlens.json` marks every cluster that is
not in the file as NEW (exit code 1).  The output of `cluster --json` is
accepted as a baseline too, so an archived JSON report works without conversion.
"""

from __future__ import annotations

import json
import pathlib
from collections.abc import Iterable
from dataclasses import dataclass

from .cluster import Cluster


class BaselineError(ValueError):
    """A baseline file is missing, unreadable or contains no fingerprints."""


@dataclass(frozen=True)
class BaselineDiff:
    """Set arithmetic between a baseline and the clusters of this run."""

    known: frozenset[str]
    new: frozenset[str]
    gone: frozenset[str]

    def is_new(self, cluster: Cluster) -> bool:
        return cluster.key in self.new


def read_text(path: str | pathlib.Path) -> str:
    """Decode a baseline file the way a shell writes it (UTF-8, BOM, or UTF-16).

    PowerShell's `>` writes UTF-16 with a BOM, so a hand-redirected JSON report
    must still load instead of failing with a confusing decode error.
    """
    raw = pathlib.Path(path).read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig")


def fingerprints_from_document(document: object) -> set[str]:
    """Read fingerprints from a compact baseline or from `cluster --json` output."""
    if not isinstance(document, dict):
        raise BaselineError("baseline must be a JSON object (see --write-baseline)")
    values = document.get("fingerprints")
    if values is None:
        clusters = document.get("clusters")
        if isinstance(clusters, list):
            values = [item.get("fingerprint") for item in clusters if isinstance(item, dict)]
    if not isinstance(values, list):
        raise BaselineError(
            "baseline has no 'fingerprints' list; create one with cluster --write-baseline"
        )
    keys = {value for value in values if isinstance(value, str) and value}
    if not keys:
        raise BaselineError("baseline contains no fingerprints")
    return keys


def load_baseline(path: str | pathlib.Path) -> set[str]:
    """Fingerprint keys stored in *path*, raising BaselineError when unusable."""
    target = pathlib.Path(path)
    if not target.is_file():
        raise BaselineError("baseline not found: " + str(path))
    try:
        document = json.loads(read_text(target))
    except OSError as exc:
        raise BaselineError("cannot read baseline " + str(path) + ": " + str(exc)) from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BaselineError("baseline is not valid JSON (" + str(path) + "): " + str(exc)) from exc
    return fingerprints_from_document(document)


def baseline_document(fingerprints: Iterable[str], version: str) -> dict[str, object]:
    """JSON-safe baseline document with sorted, de-duplicated fingerprints."""
    return {
        "tool": "crashlens",
        "version": version,
        "fingerprints": sorted(set(fingerprints)),
    }


def write_baseline(
    path: str | pathlib.Path, clusters: list[Cluster], version: str
) -> tuple[pathlib.Path, int]:
    """Write the fingerprints of *clusters* to *path*; returns (path, count)."""
    target = pathlib.Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    document = baseline_document((cluster.key for cluster in clusters), version)
    target.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return target, len(document["fingerprints"])  # type: ignore[arg-type]


def compare(clusters: list[Cluster], baseline: set[str]) -> BaselineDiff:
    """Split this run's clusters into known / new, and note baseline keys that vanished."""
    current = {cluster.key for cluster in clusters}
    return BaselineDiff(
        known=frozenset(current & baseline),
        new=frozenset(current - baseline),
        gone=frozenset(baseline - current),
    )
