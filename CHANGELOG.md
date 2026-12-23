# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.1.0] - 2026-12-23

### Added

- Interactive single-file HTML report: summary cards, search box, per-runtime
  filter, expandable clusters with the exception chain, the failing source line
  with its blame, inline traceback, copyable fingerprint and a dark/light
  switch. Still one file with inline CSS, JS and SVG and no external assets.
- `cluster --baseline PATH` marks clusters that are absent from an earlier run
  as NEW (terminal, HTML and JSON) and exits 1 when any appear, so CI can fail
  on new bugs only. `cluster --write-baseline PATH` saves the fingerprints of
  the current run; the output of `cluster --json` is accepted as a baseline too.
  UTF-8, UTF-8 with BOM and UTF-16 files all load.
- The report shows the source window and git blame of each cluster's actionable
  frame, reusing the same annotation path as the `annotate` command.
- 32 new tests (146 total) covering the dashboard markup, XSS escaping,
  determinism, cluster cap, baseline round trip, encoding tolerance and the
  baseline exit-code contract.

### Changed

- Terminal detail rows align on a 12 character label column and wrap long
  values with a hanging indent instead of falling back to column 0; the top
  ranked bar is drawn in amber; single-cluster runs read "1 crash in 1 cluster"
  instead of "1 clusters".
- `cluster` JSON now reports the running package version instead of a literal.

### Removed

- `cluster.blame_clusters` / `ClusterBlame`: unused helper whose docstring
  claimed the HTML report consumed it; the report now annotates through
  `annotate.annotate_crash`, which returns source lines and blame together.

## [1.0.0] - 2026-02-14

### Added

- Parsers for Python (including chained exceptions with cause and context
  markers), Node.js (including `node:internal` and bare `at <fn>` frames),
  Java (`Caused by:`, `... N more`, native frames), Go `panic:` with goroutine
  frames and `created by`, and Rust panics with or without a backtrace.
- Deterministic fingerprinting of crashes: language, normalised exception chain
  and up to six call sites per segment, with line numbers, addresses, temp paths
  and numeric message values removed.
- Crash clustering with first/last seen, per-cluster sample traceback, language
  mix and a frequency-times-recency ranking.
- Root-cause heuristics: twelve exception patterns mapped to a concrete next
  step, with the matched rule exposed in terminal, JSON and HTML output.
- Actionable frame selection: the deepest frame inside the checkout that is not
  vendored.
- `annotate` command: context window with arrows around the failing line and
  `git blame` attribution, including the number of days between the blamed
  commit and the first crash.
- `blame-since` command: correlates crash clusters with the files and commits
  that changed in a deploy window.
- Terminal, JSON and self-contained HTML renderers; the HTML report contains
  inline SVG bars and no external assets.
- Documented exit codes: 0 report produced, 1 nothing matched, 2 usage error.
- Benchmark harness (`benchmarks/run.py`) that writes `results.json` and
  `RESULTS.md`; 10k crash records parse and cluster in about one second.
- 114 pytest tests covering all five parsers, clustering, heuristics, repository
  matching, CLI contract and renderers.

[Unreleased]: https://github.com/kele-tao/crashlens/compare/v1.1.0...HEAD
[1.1.0]: https://github.com/kele-tao/crashlens/releases/tag/v1.1.0
[1.0.0]: https://github.com/kele-tao/crashlens/releases/tag/v1.0.0
