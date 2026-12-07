"""Tests for README stats generation and GitHub Search API retrieval."""

import io
import json
import sys
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import update_readme
from update_readme import (
    _fetch_date_range,
    build_bio_line,
    build_breakdown_line,
    classify_pr_type,
    compute_span_days,
    fetch_merged_prs,
    update_readme_content,
)


def test_classify_pr_type_simple_prefix():
    assert classify_pr_type("fix: bound request lengths") == "fix"
    assert classify_pr_type("feat: add diff --name-only") == "feat"


def test_classify_pr_type_with_scope():
    assert classify_pr_type("fix(uptime): unverified TLS cert read") == "fix"


def test_classify_pr_type_unknown_prefix_is_other():
    assert classify_pr_type("Add TLS certificate expiry tracking") == "other"


def test_compute_span_days_empty():
    assert compute_span_days([]) == 0


def test_compute_span_days_single_date_floors_to_one():
    d = datetime(2026, 6, 20, tzinfo=timezone.utc)
    assert compute_span_days([d]) == 1


def test_compute_span_days_real_range():
    d1 = datetime(2026, 6, 17, tzinfo=timezone.utc)
    d2 = datetime(2026, 6, 26, tzinfo=timezone.utc)
    assert compute_span_days([d1, d2]) == 9


def test_build_bio_line_format():
    assert build_bio_line(12, 4, 9) == "12 external merged PRs across 4 repositories in 9 days."


def test_build_breakdown_line_orders_by_count_descending():
    counts = Counter({"fix": 6, "feat": 3, "test": 2, "docs": 1})
    line = build_breakdown_line(counts)
    assert line.index("🐛 6 fix") < line.index("✨ 3 feat") < line.index("🧪 2 test") < line.index("📝 1 docs")


def test_build_breakdown_line_skips_other_and_zero_counts():
    line = build_breakdown_line(Counter({"fix": 2, "other": 5, "feat": 0}))
    assert "other" not in line and "feat" not in line and "🐛 2 fix" in line


def test_update_readme_content_updates_only_marked_region():
    original = (
        "<div align=\"center\">\n\n# Hey, I'm Jack 👋\n\n"
        "**Systems Architect · Research Engineer · Autonomous Systems Developer**\n\n"
        "*Self-taught. Multi-repo open-source contributor.*\n\n</div>\n\n"
        "<!-- PR-STATS:START -->\n<!-- PR-STATS:END -->\n\n<div>fish banner</div>\n"
    )
    result = update_readme_content(original, "16 external merged PRs across 5 repositories in 40 days.", "🐛 5 fix")
    assert "# Hey, I'm Jack 👋" in result
    assert "**Systems Architect · Research Engineer · Autonomous Systems Developer**" in result
    assert "*Self-taught. Multi-repo open-source contributor.*" in result
    assert "16 external merged PRs across 5 repositories in 40 days." in result
    assert "🐛 5 fix" in result and "<div>fish banner</div>" in result
    assert result.count("<!-- PR-STATS:START -->") == 1
    assert result.count("<!-- PR-STATS:END -->") == 1


def test_update_readme_content_is_idempotent():
    original = "# Hey, I'm Jack 👋\n\n<!-- PR-STATS:START -->\nold\n<!-- PR-STATS:END -->\n"
    once = update_readme_content(original, "bio", "breakdown")
    assert update_readme_content(once, "bio", "breakdown") == once


def test_update_readme_content_rejects_missing_duplicate_and_reversed_markers():
    with pytest.raises(ValueError, match="exactly one"):
        update_readme_content("# profile\n", "bio", "breakdown")
    with pytest.raises(ValueError, match="exactly one"):
        update_readme_content("<!-- PR-STATS:START --><!-- PR-STATS:START --><!-- PR-STATS:END -->", "bio", "breakdown")
    with pytest.raises(ValueError, match="out of order"):
        update_readme_content("<!-- PR-STATS:END --><!-- PR-STATS:START -->", "bio", "breakdown")


def test_build_bio_line_contains_only_verified_count_fields():
    line = build_bio_line(12, 4, 9)
    assert line == "12 external merged PRs across 4 repositories in 9 days."
    assert "Android" not in line and "Termux" not in line


def test_fetch_date_range_paginates_every_result(monkeypatch):
    calls = []
    def fake_fetch(token, query, page, per_page):
        calls.append((query, page, per_page))
        pages = {
            1: {"total_count": 205, "items": [{"id": n} for n in range(100)]},
            2: {"total_count": 205, "items": [{"id": n} for n in range(100, 200)]},
            3: {"total_count": 205, "items": [{"id": n} for n in range(200, 205)]},
        }
        return pages[page]
    monkeypatch.setattr(update_readme, "_fetch_search_page", fake_fetch)
    results = _fetch_date_range("token", "octocat", date(2026, 1, 1), date(2026, 1, 31), 100)
    assert len(results) == 205
    assert [call[1] for call in calls] == [1, 2, 3]
    assert all("author:octocat" in call[0] and "merged:2026-01-01..2026-01-31" in call[0] for call in calls)


def test_fetch_date_range_splits_ranges_above_search_limit(monkeypatch):
    ranges = []
    def fake_fetch(token, query, page, per_page):
        ranges.append(query.split("merged:", 1)[1])
        if "2008-01-01..2026-12-31" in query:
            return {"total_count": 1001, "items": []}
        return {"total_count": 1, "items": [{"id": len(ranges)}]}
    monkeypatch.setattr(update_readme, "_fetch_search_page", fake_fetch)
    results = _fetch_date_range("token", "octocat", date(2008, 1, 1), date(2026, 12, 31), 100)
    assert len(results) == 2
    assert len(ranges) == 3
    assert ranges[1].split("..")[-1] < ranges[2].split("..", 1)[0]


def test_fetch_date_range_rejects_single_day_over_search_limit(monkeypatch):
    monkeypatch.setattr(update_readme, "_fetch_search_page", lambda *args: {"total_count": 1001, "items": []})
    with pytest.raises(RuntimeError, match="single day"):
        _fetch_date_range("token", "octocat", date(2026, 1, 1), date(2026, 1, 1), 100)


def test_search_page_rejects_incomplete_results(monkeypatch):
    payload = {"total_count": 1, "items": [], "incomplete_results": True}
    monkeypatch.setattr(update_readme.urllib.request, "urlopen", lambda *args, **kwargs: io.BytesIO(json.dumps(payload).encode()))
    with pytest.raises(RuntimeError, match="incomplete"):
        update_readme._fetch_search_page("token", "author:octocat", 1, 100)


def test_fetch_date_range_rejects_missing_results(monkeypatch):
    monkeypatch.setattr(update_readme, "_fetch_search_page", lambda *args: {"total_count": 2, "items": [{"id": 1}]})
    with pytest.raises(RuntimeError, match="returned 1 of 2"):
        _fetch_date_range("token", "octocat", date(2026, 1, 1), date(2026, 1, 2), 100)


def test_fetch_merged_prs_deduplicates_and_validates_page_size(monkeypatch):
    monkeypatch.setattr(update_readme, "_fetch_date_range", lambda *args: [{"id": 1}, {"id": 1}, {"id": 2}])
    assert [item["id"] for item in fetch_merged_prs("token", start_date=date(2026, 1, 1), end_date=date(2026, 1, 2))] == [1, 2]
    with pytest.raises(ValueError, match="per_page"):
        fetch_merged_prs("token", per_page=101)
