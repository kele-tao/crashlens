"""Self-contained HTML report: one file, inline CSS/JS/SVG, no external assets.

`crashlens cluster --html report.html` writes this document.  It is a static
file that opens from disk, from a CI artefact or from an email attachment:
search box, per-runtime filter, expandable cluster details, the failing source
line with its blame, a light/dark switch.  Nothing is fetched at view time.

Determinism: identical input produces identical bytes for a fixed
`generated_at` value (the only clock read in the whole renderer).
"""

from __future__ import annotations

import html
import pathlib
from datetime import datetime

from . import __version__
from .annotate import Annotation, annotate_crash, days_between
from .cluster import Cluster, recency_score, summary
from .fingerprint import normalise_message, normalise_type
from .models import Crash
from .parsers import strip_ansi
from .repo import Repo

BAR_WIDTH = 132
MAX_HTML_CLUSTERS = 50
MAX_TRACE_LINES = 60
SOURCE_CONTEXT = 3

# Language keys come from the parsers; unknown keys simply get no colour class.
LANG_CLASS = {"python": "py", "node": "js", "java": "jv", "go": "go", "rust": "rs"}


def short_time(stamp: datetime | None) -> str:
    """Compact timestamp used in tables."""
    if stamp is None:
        return "-"
    return stamp.strftime("%Y-%m-%d %H:%M")


def esc(value: object) -> str:
    """HTML-escape any value for text and attribute contexts."""
    return html.escape(str(value), quote=True)


def attr(value: str) -> str:
    """Escape text for a double-quoted attribute and collapse whitespace."""
    return html.escape(" ".join(value.split()), quote=True)


def _window_label(first: datetime | None, last: datetime | None) -> tuple[str, str]:
    """(headline, caption) describing the observed time window."""
    if first is None or last is None:
        return "no timestamps", ""
    if first.date() == last.date():
        return first.strftime("%H:%M:%S") + " → " + last.strftime("%H:%M:%S"), first.strftime("%Y-%m-%d")
    days = max(0, (last.date() - first.date()).days)
    return (
        first.strftime("%Y-%m-%d %H:%M") + " → " + last.strftime("%Y-%m-%d %H:%M"),
        str(days) + " day" + ("" if days == 1 else "s"),
    )


def _repo_label(repo: Repo | None) -> tuple[str, str]:
    """(displayed text, full path) for the repository chip."""
    if repo is None:
        return "not provided", ""
    full = str(repo.root)
    name = repo.root.name or full
    return (full if len(full) <= 42 else name), full


def _annotation(cluster: Cluster, repo: Repo | None) -> Annotation | None:
    """Source context and blame for the cluster's actionable frame."""
    if cluster.sample is None or repo is None:
        return None
    frame, _ = cluster.actionable(repo)
    return annotate_crash(
        cluster.sample,
        repo,
        context=SOURCE_CONTEXT,
        use_blame=True,
        frame=frame or cluster.sample.deepest_frame,
    )


def _bar_svg(count: int, peak: int, hot: bool) -> str:
    width = max(6, int(BAR_WIDTH * count / peak)) if peak else 6
    label = str(count) + (" occurrence" if count == 1 else " occurrences")
    return (
        '<svg class="barc" viewBox="0 0 ' + str(BAR_WIDTH) + ' 10" width="' + str(BAR_WIDTH)
        + '" height="10" role="img" aria-label="' + esc(label) + '">'
        '<rect class="track" x="0" y="0" width="' + str(BAR_WIDTH) + '" height="10" rx="5"/>'
        '<rect class="' + ("fill hot" if hot else "fill") + '" x="0" y="0" width="' + str(width)
        + '" height="10" rx="5"/>'
        "</svg>"
    )


def _lang_pills(languages: list[str]) -> str:
    out: list[str] = []
    for language in languages:
        css = LANG_CLASS.get(language, "")
        out.append(
            '<span class="pill lg-' + esc(css or "other") + '">' + esc(language) + "</span>"
        )
    return "".join(out)


def _chain_html(chain: list[str]) -> str:
    """Render a signature chain root-cause-first: `KeyError → RuntimeError`."""
    if not chain:
        return ""
    links = list(reversed(chain))
    return (
        '<div class="chain"><span class="eyebrow">chain</span>'
        + '<span class="arrow">→</span>'.join('<code>' + esc(link) + "</code>" for link in links)
        + "</div>"
    )


def _diag_card(cluster: Cluster) -> str:
    diagnoses = cluster.diagnoses()
    body: list[str] = []
    if not diagnoses:
        body.append(
            '<p class="muted">No heuristic rule matched this exception shape. '
            "Read the traceback and the source line below.</p>"
        )
    for index, diagnosis in enumerate(diagnoses):
        conf = esc(diagnosis.confidence)
        body.append(
            '<div class="diag-item">'
            + ("" if index == 0 else '<div class="card-head"><span class="eyebrow">also</span></div>')
            + '<div class="card-head"><span class="rule">' + esc(diagnosis.rule) + "</span>"
            + '<span class="conf ' + conf + '">' + conf + " confidence</span></div>"
            + '<p class="diag-title">' + esc(diagnosis.title) + "</p>"
            + '<p class="next"><span class="nk">next step</span>' + esc(diagnosis.next_step) + "</p>"
            + "</div>"
        )
    return (
        '<section class="card diag" aria-label="Root cause">'
        '<div class="card-head"><span class="eyebrow">root cause</span></div>'
        + "".join(body)
        + "</section>"
    )


def _source_html(annotation: Annotation) -> str:
    width = len(str(annotation.lines[-1].number)) if annotation.lines else 1
    rows: list[str] = []
    for line in annotation.lines:
        number = str(line.number).rjust(width)
        if line.is_target:
            rows.append(
                '<div class="line hit"><span class="ln">' + esc(number) + '</span><span class="tx">'
                + esc(line.text) + '<span class="mark">&lt;- ' + esc(annotation.marker) + "</span></span></div>"
            )
        else:
            rows.append(
                '<div class="line"><span class="ln">' + esc(number) + '</span><span class="tx">'
                + esc(line.text) + "</span></div>"
            )
    return '<div class="code" role="group" aria-label="Source context">' + "".join(rows) + "</div>"


def _where_card(cluster: Cluster, repo: Repo | None, annotation: Annotation | None) -> str:
    sample = cluster.sample
    assert sample is not None
    actionable, _ = cluster.actionable(repo)
    location = actionable.location if actionable is not None else "no frame resolved"
    labels: list[str] = ['<div class="card-head"><span class="eyebrow">where</span>']
    if actionable is not None:
        labels.append('<span class="fn">' + esc(actionable.function) + "</span>")
        if repo is not None and actionable.file:
            owned = repo.is_owned(actionable)
            labels.append(
                '<span class="conf' + (" high" if owned else "") + '">'
                + ("project file" if owned else "external file")
                + "</span>"
            )
    labels.append("</div>")
    parts: list[str] = ['<section class="card where" aria-label="Where">']
    parts.extend(labels)
    parts.append('<div class="loc"><code>' + esc(location) + "</code></div>")

    if repo is None:
        parts.append(
            '<p class="muted">No repository given. Pass <code>--repo &lt;checkout&gt;</code> '
            "to resolve this frame to a source line and the commit that introduced it.</p>"
        )
    elif annotation is None or not annotation.resolved:
        parts.append(
            '<p class="muted">Frame not found in this repository: '
            + esc(actionable.file if actionable is not None and actionable.file else "<unknown>")
            + "</p>"
        )
    else:
        parts.append(_source_html(annotation))
        blame = annotation.blame
        if blame is not None:
            parts.append(
                '<div class="blame"><span class="sha">' + esc(blame.short_commit) + "</span>"
                + esc(blame.author or "unknown")
                + " · "
                + esc(blame.day)
                + ((" — " + esc(blame.summary)) if blame.summary else "")
                + "</div>"
            )
            delta = days_between(blame, sample.timestamp)
            if delta is not None and delta >= 0:
                parts.append(
                    '<div class="timing">first seen '
                    + esc(sample.timestamp.strftime("%Y-%m-%d %H:%M:%S") if sample.timestamp else "-")
                    + " — "
                    + str(delta)
                    + " day"
                    + ("" if delta == 1 else "s")
                    + " after that commit</div>"
                )
    parts.append("</section>")
    return "".join(parts)


def _trace_card(sample: Crash) -> str:
    lines = strip_ansi(sample.raw).rstrip().splitlines()
    truncated = 0
    if len(lines) > MAX_TRACE_LINES:
        truncated = len(lines) - MAX_TRACE_LINES
        lines = lines[:MAX_TRACE_LINES]
    source = pathlib.Path(sample.source).name if sample.source else "<stdin>"
    where = source + (":" + str(sample.header_line) if sample.header_line else "")
    tail = (
        '<p class="muted">… ' + str(truncated) + " more lines. The full traceback is in the "
        "JSON output (<code>crashlens cluster --json</code>).</p>"
        if truncated
        else ""
    )
    return (
        '<section class="card" aria-label="Sample traceback">'
        '<div class="card-head"><span class="eyebrow">sample traceback</span>'
        '<span class="conf">' + esc(where) + "</span></div>"
        '<pre class="trace">' + esc("\n".join(lines)) + "</pre>"
        + tail
        + "</section>"
    )


def _cluster_block(
    rank_no: int,
    cluster: Cluster,
    repo: Repo | None,
    window: tuple[datetime, datetime] | None,
    peak: int,
    new_keys: set[str],
    is_open: bool,
) -> str:
    sample = cluster.sample
    assert sample is not None
    label = cluster.label
    message = normalise_message(sample.message)
    has_message = bool(message)
    languages = cluster.languages
    chain = cluster.signature_chain() if len(sample.segments) > 1 else []
    actionable, _ = cluster.actionable(repo)
    annotation = _annotation(cluster, repo)
    score = cluster.count * (1 + recency_score(cluster, window))
    is_new = cluster.key in new_keys

    search_text = " ".join(
        part
        for part in (
            label,
            normalise_type(sample.exception_type),
            sample.message,
            message,
            " ".join(languages),
            actionable.location if actionable is not None else "",
            " ".join(chain),
            cluster.key,
            sample.source,
        )
        if part
    )

    out: list[str] = []
    out.append(
        '<details class="cluster' + (" is-new" if is_new else "") + '"'
        + ' data-lang="' + attr(languages[0] if languages else "") + '"'
        + ' data-search="' + attr(search_text.lower()) + '"'
        + (" open" if is_open else "")
        + ">"
    )
    out.append(
        "<summary>"
        '<span class="rank' + (" hot" if rank_no == 1 else "") + '">' + str(rank_no) + "</span>"
        + _bar_svg(cluster.count, peak, rank_no == 1)
        + '<span class="cnt" title="' + str(cluster.count) + ' crashes in this cluster">'
        + str(cluster.count) + "×</span>"
        + '<span class="head"><span class="title">' + esc(label) + "</span>"
        + '<span class="sub">' + esc(message if has_message else "no message") + "</span></span>"
        + '<span class="tags">' + ('<span class="new">new</span>' if is_new else "")
        + _lang_pills(languages) + "</span>"
        + '<span class="score" title="count × (1 + recency)">' + f"{score:.1f}" + "</span>"
        + '<span class="chev" aria-hidden="true">▾</span>'
        + "</summary>"
    )

    out.append('<div class="detail">')
    out.append(
        '<div class="detail-meta">'
        '<button class="fp" type="button" data-copy="' + attr(cluster.key)
        + '" title="Copy fingerprint"><span class="fp-k">fingerprint</span>'
        '<span class="fp-v">' + esc(cluster.key) + "</span></button>"
        + '<span class="conf">' + esc(str(cluster.count)) + " crashes · "
        + esc(short_time(cluster.first_seen)) + " → " + esc(short_time(cluster.last_seen))
        + " · score " + f"{score:.2f}" + "</span>"
        + "</div>"
    )
    if chain:
        out.append(_chain_html(chain))
    out.append('<div class="grid">' + _diag_card(cluster) + _where_card(cluster, repo, annotation) + "</div>")
    out.append(_trace_card(sample))
    out.append("</div>")
    out.append("</details>")
    return "".join(out)


def _stats_html(
    crashes: int,
    clusters: int,
    languages: dict[str, int],
    peak_cluster: Cluster | None,
    first: datetime | None,
    last: datetime | None,
) -> str:
    peak_value = str(peak_cluster.count) + "×" if peak_cluster is not None else "-"
    peak_caption = peak_cluster.label if peak_cluster is not None else "no crashes"
    language_line = " · ".join(
        key + " " + str(value) for key, value in sorted(languages.items())
    )
    window_value, window_caption = _window_label(first, last)
    cards = [
        ("crash records", str(crashes), "sm", "parsed from the input"),
        ("clusters", str(clusters), "sm", "distinct fingerprints"),
        ("top cluster", peak_value, "sm", peak_caption),
        ("runtimes", str(len(languages)), "sm", language_line or "none"),
        ("time window", window_value, "xs", window_caption),
    ]
    out: list[str] = ['<section class="stats" aria-label="Summary">']
    for key, value, size, caption in cards:
        out.append(
            '<div class="stat"><span class="k">' + esc(key) + "</span>"
            + '<span class="v ' + size + '">' + esc(value) + "</span>"
            + '<span class="s" title="' + attr(caption) + '">' + esc(caption) + "</span></div>"
        )
    out.append("</section>")
    return "".join(out)


def render_html(
    clusters: list[Cluster],
    crashes: list[Crash],
    repo: Repo | None,
    title: str = "crashlens report",
    generated_at: str | None = None,
    new_keys: set[str] | None = None,
) -> str:
    """Self-contained, interactive HTML report with inline SVG bars.

    `new_keys` marks clusters that were absent from a baseline file; those get
    a NEW badge (see `crashlens cluster --baseline`).
    """
    data = summary(crashes)
    languages: dict[str, int] = data["languages"]  # type: ignore[assignment]
    stamps = [crash.timestamp for crash in crashes if crash.timestamp is not None]
    first = min(stamps) if stamps else None
    last = max(stamps) if stamps else None
    window = (first, last) if first is not None and last is not None else None
    selected = clusters[:MAX_HTML_CLUSTERS]
    peak = max((cluster.count for cluster in selected), default=1)
    peak_cluster = max(selected, key=lambda cluster: cluster.count) if selected else None
    fresh = set(new_keys or ())
    repo_text, repo_full = _repo_label(repo)
    stamp = generated_at or datetime.now().isoformat(timespec="seconds")

    head = [
        "<!doctype html>",
        '<html lang="en" data-theme="dark">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta name="color-scheme" content="dark light">',
        "<title>" + esc(title) + "</title>",
        "<style>" + CSS + "</style>",
        "</head>",
        "<body>",
    ]

    top = [
        '<header class="top"><div class="wrap top-in">',
        '<div class="brand"><span class="logo" aria-hidden="true">'
        '<svg viewBox="0 0 24 24" width="18" height="18" role="img" aria-label="crashlens">'
        '<circle cx="10.5" cy="10.5" r="6" fill="none" stroke="currentColor" stroke-width="2.4"/>'
        '<path d="M15 15 L20.5 20.5" stroke="currentColor" stroke-width="2.4" '
        'stroke-linecap="round"/><circle cx="10.5" cy="10.5" r="2" fill="currentColor"/>'
        "</svg></span>"
        '<span class="brand-name">crashlens</span><span class="brand-sub">crash report</span></div>',
        '<button id="theme" class="icon-btn" type="button" aria-pressed="false" '
        'title="Switch between dark and light theme">light theme</button>',
        "</div></header>",
    ]

    hero = [
        '<main class="wrap">',
        '<section class="hero">',
        "<h1>" + esc(title) + "</h1>",
        '<p class="lede">'
        + esc(str(data["crashes"]))
        + " crash records reduced to "
        + esc(str(len(clusters)))
        + " ranked clusters across "
        + esc(str(len(languages)))
        + " runtimes. Ranked by count × (1 + recency); expand a cluster for the root-cause "
        "hint, the failing source line and the commit that introduced it.</p>",
        '<div class="meta">'
        '<span class="chip" title="' + attr(repo_full) + '"><b>repo</b> ' + esc(repo_text) + "</span>"
        '<span class="chip"><b>generated</b> ' + esc(stamp) + "</span>"
        '<span class="chip"><b>version</b> crashlens ' + esc(__version__) + "</span>"
        "</div>",
        "</section>",
    ]

    body: list[str] = []
    body.append(
        _stats_html(int(data["crashes"]), len(clusters), languages, peak_cluster, first, last)
    )

    if selected:
        lang_counts: dict[str, int] = {}
        for crash in crashes:
            lang_counts[crash.language] = lang_counts.get(crash.language, 0) + 1
        chips = [
            '<button class="chip-btn is-on" type="button" data-filter="all" aria-pressed="true">'
            "all <span>" + str(len(crashes)) + "</span></button>"
        ]
        for language in sorted(lang_counts):
            chips.append(
                '<button class="chip-btn" type="button" data-filter="' + attr(language)
                + '" aria-pressed="false">' + esc(language) + " <span>"
                + str(lang_counts[language]) + "</span></button>"
            )
        body.append(
            '<section class="toolbar" aria-label="Filter clusters">'
            '<label class="search">'
            '<svg viewBox="0 0 20 20" width="15" height="15" aria-hidden="true">'
            '<circle cx="8.5" cy="8.5" r="5.5" fill="none" stroke="currentColor" stroke-width="1.8"/>'
            '<path d="M12.5 12.5 L17 17" stroke="currentColor" stroke-width="1.8" '
            'stroke-linecap="round"/></svg>'
            '<input id="q" type="search" placeholder="Filter by exception, file, function or '
            'message" autocomplete="off" spellcheck="false" aria-label="Filter clusters"></label>'
            '<div class="langs" role="group" aria-label="Filter by runtime">'
            + "".join(chips)
            + "</div>"
            '<div class="actions">'
            '<button id="expand" class="ghost" type="button">Expand all</button>'
            '<button id="collapse" class="ghost" type="button">Collapse all</button>'
            "</div>"
            "</section>"
        )
        shown = len(selected)
        body.append(
            '<p class="count" id="count" aria-live="polite">'
            + str(shown) + " of " + str(len(selected)) + " clusters</p>"
        )
        body.append('<section class="list" aria-label="Ranked clusters">')
        for rank_no, cluster in enumerate(selected, 1):
            body.append(
                _cluster_block(rank_no, cluster, repo, window, peak, fresh, rank_no == 1)
            )
        body.append("</section>")
        body.append('<p id="empty" class="empty" hidden>No cluster matches this filter.</p>')
        if len(clusters) > len(selected):
            body.append(
                '<p class="count">Showing the top '
                + str(len(selected))
                + " of "
                + str(len(clusters))
                + " clusters. The rest are in the JSON output (<code>crashlens cluster --json"
                "</code>).</p>"
            )
    else:
        body.append(
            '<div class="empty">No crash clusters found. Pass a log file or a directory '
            "that contains tracebacks.</div>"
        )

    tail = [
        "</main>",
        '<footer class="bot"><div class="wrap">generated ' + esc(stamp) + " by crashlens "
        + esc(__version__) + " · single file, no external assets</div></footer>",
        "<script>" + SCRIPT + "</script>",
        "</body>",
        "</html>",
    ]
    return "\n".join([*head, *top, *hero, *body, *tail])


CSS = """
*{box-sizing:border-box}
:root{--bg:#070b12;--panel:#0e1523;--panel-2:#121c2d;--line:#1e2a3e;--text:#c7d2e3;
--muted:#7d8ea8;--accent:#22d3ee;--amber:#fbbf24;--red:#fb7185;--green:#34d399;
--violet:#a78bfa;--chip:#16233a;--track:#182338;--shadow:0 16px 36px rgba(0,0,0,.38);
--hit:rgba(251,113,133,.13)}
html[data-theme=light]{--bg:#f3f6fb;--panel:#ffffff;--panel-2:#f8fafc;--line:#e2e8f0;
--text:#1f2937;--muted:#64748b;--accent:#0e7490;--amber:#b45309;--red:#e11d48;
--green:#047857;--violet:#6d28d9;--chip:#eef2f7;--track:#e8eef5;
--shadow:0 12px 28px rgba(15,23,42,.08);--hit:rgba(225,29,72,.09)}
html,body{background:var(--bg)}
body{margin:0;color:var(--text);font:15px/1.55 ui-sans-serif,system-ui,"Segoe UI",Roboto,
"Helvetica Neue",Arial,sans-serif;-webkit-font-smoothing:antialiased}
code,.mono,pre{font-family:ui-monospace,SFMono-Regular,"SF Mono",Consolas,"Cascadia Mono",monospace}
.wrap{max-width:1180px;margin:0 auto;padding:0 28px}
header.top{position:sticky;top:0;z-index:10;background:var(--bg);border-bottom:1px solid var(--line)}
.top-in{display:flex;align-items:center;justify-content:space-between;height:58px}
.brand{display:flex;align-items:center;gap:10px;font-weight:650}
.logo{display:grid;place-items:center;width:30px;height:30px;border-radius:9px;color:#06111a;
background:linear-gradient(140deg,var(--accent),var(--violet))}
.brand-name{font-size:16px;color:var(--text)}
.brand-sub{color:var(--muted);font-weight:450;font-size:13px;padding-left:10px;
border-left:1px solid var(--line)}
.icon-btn{height:32px;padding:0 13px;border-radius:9px;border:1px solid var(--line);
background:var(--panel);color:var(--text);font:inherit;font-size:12.5px;cursor:pointer}
.icon-btn:hover,.ghost:hover,.chip-btn:hover{border-color:var(--accent)}
.hero{padding:34px 0 4px}
h1{margin:0;font-size:30px;line-height:1.18;letter-spacing:-.01em;font-weight:680;color:var(--text)}
.lede{margin:10px 0 0;color:var(--muted);max-width:820px}
.meta{display:flex;flex-wrap:wrap;gap:8px;margin-top:16px}
.chip{display:inline-flex;align-items:center;gap:8px;padding:5px 11px;border-radius:999px;
background:var(--panel);border:1px solid var(--line);color:var(--muted);font-size:12.5px}
.chip b{color:var(--text);font-weight:600}
.stats{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:12px;margin:26px 0 22px}
.stat{display:flex;flex-direction:column;gap:3px;padding:14px 16px;border-radius:14px;
background:var(--panel);border:1px solid var(--line);box-shadow:var(--shadow);min-width:0}
.stat .k{font-size:10.5px;letter-spacing:.09em;text-transform:uppercase;color:var(--muted);
font-weight:700}
.stat .v{font-size:27px;font-weight:680;line-height:1.15;color:var(--text)}
.stat .v.xs{font-size:17px;padding-top:6px}
.stat .s{font-size:12px;color:var(--muted);line-height:1.45;overflow-wrap:anywhere}
.toolbar{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin-bottom:4px}
.search{flex:1 1 300px;display:flex;align-items:center;gap:9px;height:40px;padding:0 13px;
border-radius:11px;background:var(--panel);border:1px solid var(--line)}
.search svg{flex:none;color:var(--muted)}
.search input{flex:1;min-width:0;background:none;border:0;outline:none;color:var(--text);
font:inherit;font-size:14px}
.search:focus-within{border-color:var(--accent)}
.langs{display:flex;flex-wrap:wrap;gap:6px}
.chip-btn{display:inline-flex;align-items:center;gap:6px;height:32px;padding:0 12px;
border-radius:999px;border:1px solid var(--line);background:var(--panel);color:var(--muted);
font:inherit;font-size:12.5px;cursor:pointer}
.chip-btn.is-on{border-color:var(--accent);color:var(--text);background:var(--chip)}
.chip-btn.is-on span{color:var(--accent)}
.ghost{height:32px;padding:0 12px;border-radius:9px;border:1px solid var(--line);
background:transparent;color:var(--muted);font:inherit;font-size:12.5px;cursor:pointer}
.actions{display:flex;gap:6px;margin-left:auto}
.count{margin:8px 0 12px;color:var(--muted);font-size:12.5px}
details.cluster{background:var(--panel);border:1px solid var(--line);border-radius:15px;
margin-bottom:10px;box-shadow:var(--shadow);overflow:hidden}
details.cluster[hidden]{display:none}
details.cluster summary{display:grid;grid-template-columns:30px 132px 46px minmax(0,1fr) auto 52px 18px;
align-items:center;gap:14px;padding:14px 16px;cursor:pointer;list-style:none}
summary::-webkit-details-marker{display:none}
details.cluster summary:hover{background:var(--panel-2)}
details.cluster[open] summary{border-bottom:1px solid var(--line);background:var(--panel-2)}
.rank{display:grid;place-items:center;width:28px;height:28px;border-radius:9px;
background:var(--chip);color:var(--muted);font-weight:680;font-size:13px;
font-variant-numeric:tabular-nums}
.rank.hot{background:var(--hit);color:var(--red)}
.barc{display:block}
.barc .track{fill:var(--track)}
.barc .fill{fill:var(--accent)}
.barc .fill.hot{fill:var(--red)}
.cnt{font-weight:680;font-size:15px;color:var(--text);font-variant-numeric:tabular-nums}
.head{min-width:0}
.title{display:block;font-weight:620;font-size:14.5px;color:var(--text);white-space:nowrap;
overflow:hidden;text-overflow:ellipsis}
.sub{display:block;color:var(--muted);font-size:12.5px;white-space:nowrap;overflow:hidden;
text-overflow:ellipsis;font-family:ui-monospace,SFMono-Regular,Consolas,monospace}
.tags{display:flex;align-items:center;gap:6px;justify-content:flex-end}
.pill{padding:3px 9px;border-radius:999px;font-size:11.5px;font-weight:600;background:var(--chip);
border:1px solid var(--line);color:var(--muted)}
.pill.lg-py{color:var(--amber)}
.pill.lg-js{color:var(--green)}
.pill.lg-jv{color:var(--red)}
.pill.lg-go{color:var(--accent)}
.pill.lg-rs{color:var(--violet)}
.new{display:inline-block;padding:3px 8px;border-radius:999px;background:var(--hit);
color:var(--red);font-size:10.5px;font-weight:700;letter-spacing:.07em;text-transform:uppercase}
.score{text-align:right;color:var(--muted);font-size:12.5px;font-variant-numeric:tabular-nums}
.chev{text-align:center;color:var(--muted);transition:transform .15s ease}
details[open] .chev{transform:rotate(180deg)}
.detail{padding:16px;display:grid;gap:14px;background:var(--panel)}
.grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.25fr);gap:14px}
.card{background:var(--panel-2);border:1px solid var(--line);border-radius:12px;padding:14px 16px;
min-width:0}
.card-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px}
.eyebrow{font-size:10.5px;letter-spacing:.1em;text-transform:uppercase;color:var(--muted);
font-weight:700}
.rule{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:11.5px;padding:2px 7px;
border-radius:6px;background:var(--chip);color:var(--violet);border:1px solid var(--line)}
.conf{font-size:11.5px;color:var(--muted)}
.conf.high{color:var(--green)}
.diag-item+.diag-item{margin-top:12px;padding-top:12px;border-top:1px dashed var(--line)}
.diag-title{margin:0 0 6px;font-weight:620;color:var(--text)}
.next{margin:0;color:var(--muted);font-size:13px}
.nk{display:inline-block;margin-right:8px;padding:2px 7px;border-radius:6px;background:var(--chip);
color:var(--accent);font-size:10.5px;font-weight:700;letter-spacing:.05em;text-transform:uppercase}
.loc{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px;font-size:13.5px}
.loc code{color:var(--accent)}
.fn{color:var(--muted);font-size:12.5px}
.chain{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:10px;font-size:12.5px}
.chain code{color:var(--text);background:var(--chip);padding:2px 7px;border-radius:6px}
.chain .arrow{color:var(--muted)}
.code{border:1px solid var(--line);border-radius:10px;background:var(--bg);padding:9px 0;
overflow-x:auto;font-size:12.5px;line-height:1.65}
.line{display:grid;grid-template-columns:44px minmax(0,1fr);padding:0 12px;min-height:1.65em;
color:var(--text)}
.line .ln{color:var(--muted);text-align:right;padding-right:12px;user-select:none}
.line .tx{white-space:pre}
.line.hit{background:var(--hit);box-shadow:inset 3px 0 0 var(--red)}
.line.hit .ln{color:var(--red);font-weight:700}
.mark{color:var(--red);font-weight:700;margin-left:18px;white-space:nowrap}
.detail-meta{display:flex;flex-wrap:wrap;align-items:center;gap:10px}
.fp{display:inline-flex;align-items:center;gap:8px;padding:6px 11px;border-radius:9px;
border:1px solid var(--line);background:var(--panel-2);color:var(--text);cursor:pointer;
font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12.5px}
.fp .fp-k{color:var(--muted);font-family:inherit}
.fp.copied{border-color:var(--green);color:var(--green)}
.fp.copied .fp-v::after{content:" copied"}
.blame{margin-top:10px;font-size:13px;color:var(--muted)}
.sha{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;padding:2px 7px;border-radius:6px;
background:var(--chip);color:var(--amber);margin-right:6px}
.timing{margin-top:4px;font-size:12.5px;color:var(--muted)}
.trace{margin:0;padding:12px 14px;border-radius:10px;background:var(--bg);border:1px solid var(--line);
color:var(--text);font-size:12.5px;line-height:1.6;overflow:auto;white-space:pre;max-height:340px}
.muted{color:var(--muted);margin:0;font-size:13px}
.empty{padding:30px;text-align:center;color:var(--muted);border:1px dashed var(--line);
border-radius:14px}
footer.bot{margin-top:26px;padding:18px 0 34px;border-top:1px solid var(--line);
color:var(--muted);font-size:12px}
@media (max-width:960px){
.stats{grid-template-columns:repeat(2,minmax(0,1fr))}
.grid{grid-template-columns:1fr}
details.cluster summary{grid-template-columns:30px 46px minmax(0,1fr) auto 18px;gap:10px}
.barc,.score{display:none}
}
""".strip()

SCRIPT = """
(function () {
  var root = document.documentElement;
  var cards = Array.prototype.slice.call(document.querySelectorAll("details.cluster"));
  var query = document.getElementById("q");
  var counter = document.getElementById("count");
  var empty = document.getElementById("empty");
  var chips = Array.prototype.slice.call(document.querySelectorAll(".chip-btn"));
  var active = "all";

  function apply() {
    var term = (query && query.value ? query.value : "").trim().toLowerCase();
    var shown = 0;
    cards.forEach(function (card) {
      var langOk = active === "all" || card.getAttribute("data-lang") === active;
      var termOk = !term || (card.getAttribute("data-search") || "").indexOf(term) !== -1;
      var show = langOk && termOk;
      card.hidden = !show;
      if (show) { shown += 1; }
    });
    if (counter) { counter.textContent = shown + " of " + cards.length + " clusters"; }
    if (empty) { empty.hidden = shown !== 0; }
  }

  if (query) { query.addEventListener("input", apply); }
  chips.forEach(function (chip) {
    chip.addEventListener("click", function () {
      active = chip.getAttribute("data-filter") || "all";
      chips.forEach(function (other) {
        var on = other === chip;
        other.classList.toggle("is-on", on);
        other.setAttribute("aria-pressed", on ? "true" : "false");
      });
      apply();
    });
  });

  var expand = document.getElementById("expand");
  var collapse = document.getElementById("collapse");
  if (expand) { expand.addEventListener("click", function () { cards.forEach(function (c) { c.open = true; }); }); }
  if (collapse) { collapse.addEventListener("click", function () { cards.forEach(function (c) { c.open = false; }); }); }

  var theme = document.getElementById("theme");
  if (theme) {
    theme.addEventListener("click", function () {
      var next = root.getAttribute("data-theme") === "light" ? "dark" : "light";
      root.setAttribute("data-theme", next);
      theme.setAttribute("aria-pressed", next === "light" ? "true" : "false");
      theme.textContent = next === "light" ? "dark theme" : "light theme";
    });
  }

  function legacyCopy(text) {
    var area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    try { document.execCommand("copy"); } catch (err) { /* clipboard blocked by the browser */ }
    document.body.removeChild(area);
  }

  Array.prototype.slice.call(document.querySelectorAll("[data-copy]")).forEach(function (el) {
    el.addEventListener("click", function () {
      var text = el.getAttribute("data-copy") || "";
      var done = function () {
        el.classList.add("copied");
        window.setTimeout(function () { el.classList.remove("copied"); }, 1200);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done, function () { legacyCopy(text); done(); });
      } else {
        legacyCopy(text);
        done();
      }
    });
  });

  apply();
})();
""".strip()
