# Architecture notes

The codebase is one package, thirteen small modules, no runtime dependencies.

```
src/crashlens/
  models.py       Frame, Segment, Crash  (dataclasses, no logic beyond properties)
  parsers.py      one state machine per runtime -> list[Crash]
  repo.py         Repo: path index + frame -> file resolution + normalise_path
  fingerprint.py  normalisation and sha256 fingerprint, actionable-frame choice
  cluster.py      Cluster, grouping, recency ranking, per-cluster analysis
  baseline.py     baseline files: load, write, compare fingerprints
  heuristics.py   12 rules, each with evidence and a concrete next step
  gitinfo.py      defensive git wrapper: blame, log, changed files, revisions
  annotate.py     source context window + blame rendering
  htmlreport.py   self-contained interactive HTML report (CSS/JS/SVG inline)
  report.py       terminal table, deterministic JSON, re-exports the renderers
  engine.py       the operations the CLI calls (analyse, annotate_first, blame_since)
  cli.py          argparse wiring, exit codes, friendly errors
```

## Data flow

`parse_paths` reads files (or walks a directory for `.log/.txt/.out/.err/.trace`),
`parse_text` normalises newlines and ANSI escapes, attaches the inherited
timestamp to each line, then scans for a recognised crash header. A header opens
a block whose end is found by the runtime-specific `_*_end` scanners; the block
is handed to the matching `_parse_*_lines` function. The result is a `Crash`
with a primary-first list of `Segment`s, each holding outermost-first `Frame`s.

`cluster_crashes` fingerprints every crash and buckets them; `rank` sorts by
`count * (1 + recency)` where recency is the cluster's last-seen position inside
the log's time window.

`Repo` indexes the checkout once (60k file cap) and resolves frame paths by exact
relative path, then suffix, then basename, skipping vendor directories.
`actionable_frame` walks the cause chain root-first and returns the innermost
frame that resolves and is not vendored; with no repository it returns the
innermost frame of the primary exception.

`annotate_crash` resolves that frame, reads the file, and slices a context window
(0-6 lines) around the target. `git blame --porcelain -L n,n` supplies the
attribution; the number of days between that commit and the crash's first
occurrence is computed in `days_between`.

## Invariants worth knowing

- **Frames are outermost-first, always.** Each parser reverses where its runtime
  prints innermost-first (Java, Node, Go). `Crash.site_frame` therefore returns
  the last frame that has a source location.
- **`segments[0]` is the exception the user saw; `chain` is root-cause-first.**
  `relation` lives on a segment and says why it is in the chain ("cause" /
  "context"), so `segments[1].relation == "cause"` means the second segment is
  the cause of the first.
- **Determinism.** No `datetime.now()` in reports except the explicit HTML footer
  stamp (which the API accepts as an argument for tests), no set iteration in
  output, JSON keys sorted.
- **Failure is a message, not a traceback.** `engine` raises `UserError`; the CLI
  catches it, prints one line and exits 2.

## HTML report

`htmlreport.render_html(clusters, crashes, repo, title, generated_at, new_keys)`
returns one HTML document with inline CSS, inline JS and inline SVG. Nothing is
fetched at view time, so the file works from disk, a CI artefact or an email
attachment. The render is deterministic for a fixed `generated_at`.

Per cluster the report renders a `<details>` block: the summary row carries the
rank, an SVG count bar, the fingerprint label, the redacted message, runtime
pills and the rank score; the open body carries the heuristic diagnosis, the
source window of the actionable frame with git blame (via
`annotate.annotate_crash`, the same path `annotate` uses) and the sample
traceback. The first cluster starts open, the rest collapsed. Every value that
comes from a log passes through `html.escape` in both text and attribute
contexts; the filter text lives in a lower-cased `data-search` attribute.

The list is capped at `MAX_HTML_CLUSTERS` (50) and says so when truncated; the
JSON output carries every cluster. `new_keys` is the set of fingerprints missing
from a baseline: those blocks get a NEW pill and an `is-new` class.

## Baseline files

`baseline.py` reads and writes the fingerprint set used by
`cluster --baseline` / `--write-baseline`. The stored document is
`{"fingerprints": [...], "tool": ..., "version": ...}`; the output of
`cluster --json` is also accepted (its `clusters[].fingerprint` values are
read). Files are decoded as UTF-8 with or without a BOM, and as UTF-16, because
PowerShell's `>` redirection writes UTF-16.

`compare(clusters, baseline)` returns the split `known` / `new` / `gone`. The
CLI computes it after `--min-count` filtering and before `--top` truncation, so
a new cluster that sits outside the displayed top N still fails the gate:
`cluster` exits 1 when any cluster is new, 0 when all are known.

## Boundary cases

- A cluster whose frame does not resolve in the checkout still renders: the
  source card says so and the blame block is omitted, instead of showing a
  source window for the wrong file.
- Log text reaches the report only through `html.escape`, including the
  `data-search` attribute and the copy button's `data-copy` value, so a message
  containing quotes, `<script>` or an ampersand cannot break the markup.
- ANSI escapes are stripped from tracebacks before they are escaped, so a
  coloured log never leaks terminal control bytes into the HTML.
- The cluster list is capped at `MAX_HTML_CLUSTERS`; the page states the cut and
  points at `--json` for the rest. Tracebacks longer than `MAX_TRACE_LINES` are
  trimmed with the number of hidden lines.
- A baseline that is empty, missing, not JSON, or a JSON array is a usage error
  (exit 2) with a one-line reason, never a silent "no new clusters".
- `--baseline` with `--min-count` compares the filtered set; a baseline written
  with `--min-count 2` therefore stays consistent with a later run that uses the
  same filter.
