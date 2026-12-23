"""GitHub public REST API (no token: 60 requests/hour per IP, so it is used sparingly)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from app.providers.base import HttpProvider, ProviderError, require

REPO_URL = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]{1,100})/([A-Za-z0-9_.-]{1,100})/?$")


@dataclass(frozen=True)
class RepoActivity:
    repo: str
    url: str
    pushed_at: datetime | None
    stars: int | None
    archived: bool | None
    commits_4w: int | None
    commits_52w: int | None


def parse_repo(url: str) -> tuple[str, str] | None:
    m = REPO_URL.match(url.strip().removesuffix(".git"))
    return (m.group(1), m.group(2)) if m else None


class GitHub(HttpProvider):
    key = "github_public"
    base_url = "https://api.github.com"
    requests_per_second = 1.0
    max_retries = 1
    follow_moves = True

    def extra_headers(self) -> dict[str, str]:
        return {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}

    def activity(self, owner: str, name: str) -> RepoActivity:
        d = self.get_json(f"/repos/{owner}/{name}").data
        require(isinstance(d, dict) and isinstance(d.get("full_name"), str), self.key, "repo")
        pushed = d.get("pushed_at")
        commits_4w = commits_52w = None
        try:
            weekly = self.get_json(f"/repos/{owner}/{name}/stats/participation").data
            if isinstance(weekly, dict) and isinstance(weekly.get("all"), list) and weekly["all"]:
                counts = [int(x) for x in weekly["all"] if isinstance(x, int)]
                commits_4w, commits_52w = sum(counts[-4:]), sum(counts)
        except ProviderError:
            pass  # GitHub is still computing the statistics (202) or limits: leave unknown
        stars = d.get("stargazers_count")
        return RepoActivity(
            repo=str(d["full_name"])[:200],
            url=f"https://github.com/{d['full_name']}",
            pushed_at=datetime.fromisoformat(pushed.replace("Z", "+00:00"))
            if isinstance(pushed, str) else None,
            stars=stars if isinstance(stars, int) else None,
            archived=d.get("archived") if isinstance(d.get("archived"), bool) else None,
            commits_4w=commits_4w,
            commits_52w=commits_52w,
        )
