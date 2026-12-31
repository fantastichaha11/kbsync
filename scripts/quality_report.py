"""Check the HTML -> Markdown conversion on every cached article and write reports/quality.md.

Usage:  uv run python scripts/quality_report.py
Exits non-zero when a strict check fails (see kbsync.scrape.quality for what is checked and why).
"""

from __future__ import annotations

import statistics
import sys
from collections import defaultdict
from pathlib import Path

from kbsync.config import Settings
from kbsync.scrape.quality import STRICT_METRICS, WARN_METRICS, ArticleQuality, evaluate
from kbsync.scrape.zendesk import Article

REPORT = Path("reports/quality.md")
EXAMPLES = 5


def short(title: str, limit: int = 60) -> str:
    title = title.replace("|", "\\|")
    return title if len(title) <= limit else title[: limit - 1] + "…"


def table(headers: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + " --- |" * len(headers)]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return "\n".join(lines)


def fidelity_section(results: list[ArticleQuality]) -> tuple[str, bool]:
    rows, examples, ok = [], [], True
    for metric in (*STRICT_METRICS, *WARN_METRICS):
        differing = [r for r in results if metric in r.mismatches]
        html_total = sum(getattr(r.html, metric) for r in results)
        md_total = sum(getattr(r.markdown, metric) for r in results)
        strict = metric in STRICT_METRICS
        status = "OK" if not differing else ("FAIL" if strict else "warning")
        ok &= not (differing and strict)
        rows.append([metric, html_total, md_total, len(differing), status])
        examples += [
            f"- `{metric}`: [{r.article_id}] {short(r.title)} "
            f"(html {r.mismatches[metric][0]} → markdown {r.mismatches[metric][1]})"
            for r in differing[:EXAMPLES]
        ]
    body = table(
        ["metric", "cleaned HTML", "Markdown", "articles that differ", "status"], rows
    )
    if examples:
        body += "\n\nExamples:\n\n" + "\n".join(examples)
    return body, ok


def hygiene_section(results: list[ArticleQuality]) -> tuple[str, bool]:
    checks = sorted({name for r in results for name in r.hygiene})
    rows, examples, ok = [], [], True
    for name in checks:
        bad = [r for r in results if r.hygiene[name]]
        total = sum(r.hygiene[name] for r in results)
        ok &= not bad
        rows.append([name, total, len(bad), "OK" if not bad else "FAIL"])
        examples += [
            f"- `{name}`: [{r.article_id}] {short(r.title)} ({r.hygiene[name]}x)"
            for r in bad[:EXAMPLES]
        ]
    body = table(["check", "occurrences", "articles", "status"], rows)
    if examples:
        body += "\n\nExamples:\n\n" + "\n".join(examples)
    return body, ok


def removal_section(results: list[ArticleQuality]) -> str:
    raw = sum(r.words_raw for r in results)
    clean = sum(r.words_clean for r in results)
    shares = [r.removed_share for r in results]
    buckets = [
        ("nothing removed", sum(s == 0 for s in shares)),
        ("under 10%", sum(0 < s < 0.10 for s in shares)),
        ("10% to 25%", sum(0.10 <= s < 0.25 for s in shares)),
        ("25% or more", sum(s >= 0.25 for s in shares)),
    ]
    top = sorted(results, key=lambda r: r.removed_share, reverse=True)[:10]
    return "\n\n".join(
        [
            (
                f"Words in the source HTML: {raw:,}. After cleaning: {clean:,} "
                f"({1 - clean / raw:.1%} removed: tables of contents, sign-offs, empty elements)."
            ),
            table(
                ["words removed per article", "articles"],
                [[name, n] for name, n in buckets],
            ),
            "Most affected articles (worth a manual look):",
            table(
                ["article", "title", "removed"],
                [[r.article_id, short(r.title), f"{r.removed_share:.0%}"] for r in top],
            ),
        ]
    )


def link_section(results: list[ArticleQuality]) -> str:
    known = {r.article_id for r in results}
    referenced_by: dict[int, list[int]] = defaultdict(list)
    for r in results:
        for target in r.internal_links - known:
            referenced_by[target].append(r.article_id)
    total = sum(len(r.internal_links) for r in results)
    if not referenced_by:
        return f"{total:,} article-to-article links (distinct per article); every target exists in the snapshot."
    rows = [
        [target, len(sources), ", ".join(map(str, sorted(sources)[:3]))]
        for target, sources in sorted(
            referenced_by.items(), key=lambda kv: -len(kv[1])
        )[:15]
    ]
    return (
        f"{total:,} article-to-article links (distinct per article); "
        f"{len(referenced_by)} target(s) are not in the snapshot (removed, drafted, or another "
        "locale):\n\n"
        + table(["missing article id", "linked from", "e.g. in articles"], rows)
    )


def build_report(results: list[ArticleQuality], latest_update: str) -> tuple[str, bool]:
    fidelity, fidelity_ok = fidelity_section(results)
    hygiene, hygiene_ok = hygiene_section(results)
    sizes = [r.words_markdown for r in results]
    verdict = "PASS" if fidelity_ok and hygiene_ok else "FAIL"
    text = f"""# Conversion quality report

Articles: **{len(results)}** (snapshot; newest `updated_at`: {latest_update}). Verdict: **{verdict}**.
Generated by `scripts/quality_report.py`; do not edit by hand.

## 1. Fidelity: does the Markdown contain what the cleaned HTML contained?

Counts must match exactly. `list_items` only warns when the Markdown has *fewer* items than the HTML: hand-typed numbering ("1) Step") adds list-looking lines, and items inside a table or empty wrappers around a nested list cannot appear as lines of their own, so they are not counted.

{fidelity}

## 2. Hygiene: things that must never appear

{hygiene}

## 3. What the cleaning step removed on purpose

{removal_section(results)}

## 4. Link integrity

{link_section(results)}

## 5. Size

Markdown words per article: min {min(sizes)}, median {int(statistics.median(sizes))}, max {max(sizes)}; total {sum(sizes):,}.
"""
    return text, fidelity_ok and hygiene_ok


def main() -> int:
    settings = Settings()
    paths = sorted(settings.raw_cache_dir.glob("*.json"))
    if not paths:
        print(
            f"No raw articles in {settings.raw_cache_dir}: run scripts/fetch_raw.py first."
        )
        return 1
    articles = [
        Article.model_validate_json(p.read_text(encoding="utf-8")) for p in paths
    ]
    results = [evaluate(a) for a in articles]
    text, ok = build_report(results, max(a.updated_at for a in articles))

    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_bytes(text.encode("utf-8"))
    failing = sum(r.failed for r in results)
    print(
        f"{len(results)} articles checked, {failing} with strict failures -> {REPORT}"
    )
    print("QUALITY:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
