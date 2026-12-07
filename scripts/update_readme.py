#!/usr/bin/env python3
"""Update the profile README's bio + PR-type breakdown from merged-PR data."""

import json
import os
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

_TYPE_EMOJI = {
    "fix": "🐛",
    "feat": "✨",
    "test": "🧪",
    "docs": "📝",
    "perf": "⚡",
    "chore": "🔧",
}

GITHUB_SEARCH_LIMIT = 1000
GITHUB_API_TIMEOUT_SECONDS = 30
EARLIEST_GITHUB_DATE = date(2008, 1, 1)


def classify_pr_type(title: str) -> str:
    """Classify a PR title by its conventional-commit-style prefix, if present."""
    prefix = title.split(":", 1)[0].strip().lower()
    prefix = prefix.split("(", 1)[0].strip()
    return prefix if prefix in _TYPE_EMOJI else "other"


def compute_span_days(merged_dates: list[datetime]) -> int:
    """Days between the earliest and latest merge, floored at 1 if any exist."""
    if not merged_dates:
        return 0
    return max((max(merged_dates) - min(merged_dates)).days, 1)


def build_bio_line(total: int, repo_count: int, span_days: int) -> str:
    return f"{total} external merged PRs across {repo_count} repositories in {span_days} days."


def build_breakdown_line(type_counts: Counter) -> str:
    """Render a one-line emoji breakdown, ordered by count descending, ties by name."""
    parts = [
        f"{_TYPE_EMOJI[t]} {n} {t}"
        for t, n in sorted(type_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        if t in _TYPE_EMOJI and n > 0
    ]
    return "  ".join(parts)


START_MARKER = "<!-- PR-STATS:START -->"
END_MARKER = "<!-- PR-STATS:END -->"


def update_readme_content(content: str, bio_line: str, breakdown_line: str) -> str:
    """Replace only the generated content between the README's PR stats markers."""
    start_count = content.count(START_MARKER)
    end_count = content.count(END_MARKER)
    if start_count != 1 or end_count != 1:
        raise ValueError(
            "README must contain exactly one PR-STATS:START and one PR-STATS:END marker"
        )

    start_index = content.index(START_MARKER)
    end_index = content.index(END_MARKER)
    if start_index >= end_index:
        raise ValueError("README PR-STATS markers are out of order")

    prefix = content[:start_index + len(START_MARKER)]
    suffix = content[end_index:]
    return f"{prefix}\n{bio_line}\n\n{breakdown_line}\n{suffix}"


def _fetch_search_page(token: str, query: str, page: int, per_page: int) -> dict:
    """Fetch one GitHub Search API page, failing on incomplete search responses."""
    url = (
        "https://api.github.com/search/issues"
        f"?q={urllib.parse.quote(query)}&per_page={per_page}&page={page}"
    )
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"token {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(req, timeout=GITHUB_API_TIMEOUT_SECONDS) as response:
        payload = json.load(response)

    if payload.get("incomplete_results"):
        raise RuntimeError(f"GitHub returned incomplete search results for: {query}")
    return payload


def _fetch_date_range(
    token: str, user: str, start: date, end: date, per_page: int
) -> list[dict]:
    """Fetch a date range, recursively splitting ranges above Search's 1,000 cap."""
    query = f"author:{user} type:pr is:merged -user:{user} merged:{start}..{end}"
    first_page = _fetch_search_page(token, query, 1, per_page)
    total_count = first_page["total_count"]

    if total_count > GITHUB_SEARCH_LIMIT:
        if start >= end:
            raise RuntimeError(
                f"GitHub Search returned {total_count} merged PRs for the single day {start}; "
                "the 1,000-result search cap cannot be partitioned further."
            )
        midpoint = start + (end - start) // 2
        return _fetch_date_range(token, user, start, midpoint, per_page) + _fetch_date_range(
            token, user, midpoint + timedelta(days=1), end, per_page
        )

    expected_pages = (total_count + per_page - 1) // per_page
    items = list(first_page["items"])
    for page in range(2, expected_pages + 1):
        payload = _fetch_search_page(token, query, page, per_page)
        if payload["total_count"] != total_count:
            raise RuntimeError(f"GitHub search result count changed while paging: {query}")
        items.extend(payload["items"])

    if len(items) != total_count:
        raise RuntimeError(
            f"GitHub search returned {len(items)} of {total_count} results for: {query}"
        )
    return items


def fetch_merged_prs(
    token: str,
    user: str = "1HazyOne707",
    per_page: int = 100,
    start_date: date = EARLIEST_GITHUB_DATE,
    end_date: date | None = None,
) -> list[dict]:
    """Fetch all merged PRs authored by user outside repos they own.

    GitHub Search exposes at most 1,000 results per query. Non-overlapping,
    inclusive merged-date ranges are recursively subdivided until every query
    is below that ceiling; each resulting range is then fully paginated.
    """
    if not 1 <= per_page <= 100:
        raise ValueError("per_page must be between 1 and 100")
    end = end_date or datetime.now(timezone.utc).date()
    if start_date > end:
        raise ValueError("start_date must not be after end_date")

    items = _fetch_date_range(token, user, start_date, end, per_page)
    # Search windows do not overlap; de-duplicate defensively if the API returns
    # the same issue at a date boundary or while results change during retrieval.
    unique: dict[int | str, dict] = {}
    for item in items:
        key = item.get("id") or item.get("html_url")
        if key is None:
            raise RuntimeError("GitHub search result is missing both id and html_url")
        unique[key] = item
    return list(unique.values())


def main() -> None:
    token = os.environ["GH_TOKEN"]
    prs = fetch_merged_prs(token)

    repos: dict[str, list[str]] = defaultdict(list)
    merged_dates: list[datetime] = []
    type_counts: Counter = Counter()

    for pr in prs:
        repo = pr["repository_url"].split("/")[-2] + "/" + pr["repository_url"].split("/")[-1]
        repos[repo].append(pr["title"])
        type_counts[classify_pr_type(pr["title"])] += 1

        merged_at = pr.get("pull_request", {}).get("merged_at")
        if merged_at:
            merged_dates.append(datetime.fromisoformat(merged_at.replace("Z", "+00:00")))

    total = sum(len(v) for v in repos.values())
    span_days = compute_span_days(merged_dates)
    bio_line = build_bio_line(total, len(repos), span_days)
    breakdown_line = build_breakdown_line(type_counts)

    with open("README.md", encoding="utf-8") as readme:
        content = readme.read()
    new_content = update_readme_content(content, bio_line, breakdown_line)

    with open("README.md", "w", encoding="utf-8") as readme:
        readme.write(new_content)

    print(f"Updated: {total} PRs across {len(repos)} repos, spanning {span_days} days")
    print(f"Breakdown: {breakdown_line}")


if __name__ == "__main__":
    main()
