#!/usr/bin/env python3
"""Update the profile README's bio + PR-type breakdown from real merged-PR data."""

import json
import os
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime

_TYPE_EMOJI = {
    "fix": "🐛",
    "feat": "✨",
    "test": "🧪",
    "docs": "📝",
    "perf": "⚡",
    "chore": "🔧",
}


def classify_pr_type(title: str) -> str:
    """Classify a PR title by its conventional-commit-style prefix, if present."""
    prefix = title.split(":", 1)[0].strip().lower()
    # Strip a parenthesized scope, e.g. "fix(uptime)" -> "fix".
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
    """Replace only the generated content between the README's PR stats markers.

    The markers are deliberately independent of the profile heading and tagline,
    so changes to the surrounding README layout cannot redirect the update.
    """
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


def fetch_merged_prs(token: str, user: str = "1HazyOne707", per_page: int = 100, max_pages: int = 10) -> list[dict]:
    """Fetch merged PRs authored by `user` in repos they do not own."""
    query = f"author:{user} type:pr is:merged -user:{user}"
    items: list[dict] = []
    for page in range(1, max_pages + 1):
        url = (
            "https://api.github.com/search/issues"
            f"?q={urllib.parse.quote(query)}&per_page={per_page}&page={page}"
        )
        req = urllib.request.Request(
            url,
            headers={
                "Authorization": f"token {token}",
                "Accept": "application/vnd.github+json",
            },
        )
        with urllib.request.urlopen(req) as r:
            batch = json.load(r)["items"]
        items.extend(batch)
        if len(batch) < per_page:
            break
    return items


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

    with open("README.md") as f:
        content = f.read()

    new_content = update_readme_content(content, bio_line, breakdown_line)

    with open("README.md", "w") as f:
        f.write(new_content)

    print(f"Updated: {total} PRs across {len(repos)} repos, spanning {span_days} days")
    print(f"Breakdown: {breakdown_line}")


if __name__ == "__main__":
    main()
