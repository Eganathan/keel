"""The Issues page's API. Reading GitHub changes nothing there, and nothing here makes a job: "Start crew" fills the
Crew form, and the owner sends it or does not."""

from __future__ import annotations

from typing import Any

from keel import issues

Query = dict[str, list[str]]


def _seen(data: dict[str, Any]) -> dict[str, Any]:
    repos = []
    for repo in data["repos"]:
        rows = []
        for issue in repo["issues"]:
            job = issues.job_text(repo["repo"], issue) if repo["projects"] else ""
            rows.append({**{k: v for k, v in issue.items() if k != "body"}, "job": job})
        repos.append({**repo, "issues": rows})
    return {"fetched_at": data["fetched_at"], "stale": issues.stale(data), "repos": repos}


def api_issues(state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    return _seen(issues.cached(state.workspace()))


def api_refresh(state: Any, _q: Query, _body: Any) -> dict[str, Any]:
    return _seen(issues.refresh(state.workspace()))


UNLOCKED = frozenset({"/api/issues/refresh"})  # it waits for GitHub: the page must not wait with it

GET = {"/api/issues": api_issues}
POST = {"/api/issues/refresh": api_refresh}
