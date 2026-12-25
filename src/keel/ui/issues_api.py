"""The Issues page's API. Reading GitHub changes nothing there, and nothing here makes a job: "Start crew" fills the
Crew form, and the owner sends it or does not."""

from __future__ import annotations

from typing import Any

from keel import issues
from keel.errors import ValidationError
from keel.minimd import to_html
from keel.tools import Audit

Query = dict[str, list[str]]


def _seen(data: dict[str, Any]) -> dict[str, Any]:
    repos = []
    for repo in data["repos"]:
        rows = []
        for issue in repo["items"]:
            job = issues.job_text(repo["repo"], issue) if repo["projects"] else ""
            rows.append({**{k: v for k, v in issue.items() if k != "body"}, "job": job})
        repos.append({**repo, "items": rows})
    return {"fetched_at": data["fetched_at"], "stale": issues.stale(data), "repos": repos}


def api_issues(state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    return _seen(issues.cached(state.workspace()))


def api_refresh(state: Any, _q: Query, _body: Any) -> dict[str, Any]:
    return _seen(issues.refresh(state.workspace()))


def _which(repo: Any, number: Any) -> tuple[str, int]:
    if not isinstance(repo, str) or not isinstance(number, int):
        raise ValidationError("repo and number are needed")
    return repo, number


def api_thread(state: Any, query: Query, _b: Any) -> dict[str, Any]:
    repo, number = (query.get("repo") or [""])[0], (query.get("number") or [""])[0]
    seen = issues.thread(
        state.workspace(), *_which(repo, int(number) if number.isdigit() else None)
    )
    # written by others: Markdown drawn with everything escaped, no raw HTML and no images
    for said in seen["comments"]:
        said["html"] = to_html(said.pop("body"))
    return {"html": to_html(seen["body"]), "comments": seen["comments"]}


def _audit(state: Any, what: str, repo: str, number: int) -> None:
    log = Audit(state.workspace().root / "local" / "audit.jsonl")
    log.record(what, True, repo, str(number), "ui")


def api_comment(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    repo, number = _which(body.get("repo"), body.get("number"))
    issues.comment(state.workspace(), repo, number, str(body.get("text") or ""))
    _audit(state, "issue_comment", repo, number)
    return {"ok": True}


def api_close(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    repo, number = _which(body.get("repo"), body.get("number"))
    reason, text = str(body.get("reason") or ""), str(body.get("text") or "")
    issues.close(state.workspace(), repo, number, reason, text)
    _audit(state, "issue_close", repo, number)
    return {"ok": True}


# they wait for GitHub: the page must not wait with them
UNLOCKED = frozenset({"/api/issues/refresh", "/api/issues/comment", "/api/issues/close"})

GET = {"/api/issues": api_issues, "/api/issues/thread": api_thread}
POST = {
    "/api/issues/refresh": api_refresh,
    "/api/issues/comment": api_comment,
    "/api/issues/close": api_close,
}
