"""The Pull requests page's API. Starting a review and merging are a person's acts, made in their own browser and
written to the audit log; no agent and no MCP tool can reach either."""

from __future__ import annotations

from typing import Any

from keel import crew, issues, pulls
from keel.errors import ValidationError
from keel.tools import Audit

Query = dict[str, list[str]]


def _seen(data: dict[str, Any]) -> dict[str, Any]:
    repos = [
        {**r, "items": [{k: v for k, v in i.items() if k != "body"} for i in r["items"]]}
        for r in data["repos"]
    ]
    return {"fetched_at": data["fetched_at"], "stale": issues.stale(data), "repos": repos}


def _which(body: Any) -> tuple[str, int]:
    repo, number = body.get("repo"), body.get("number")
    if not isinstance(repo, str) or not isinstance(number, int):
        raise ValidationError("repo and number are needed")
    return repo, number


def _audit(state: Any, what: str, repo: str, number: int) -> None:
    log = Audit(state.workspace().root / "local" / "audit.jsonl")
    log.record(what, True, repo, str(number), "ui")


def api_pulls(state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    return _seen(pulls.cached(state.workspace()))


def api_refresh(state: Any, _q: Query, _body: Any) -> dict[str, Any]:
    return _seen(pulls.refresh(state.workspace()))


def api_review(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    ws = state.workspace()
    repo, number = _which(body)
    task = pulls.review_job(ws, repo, number)
    _audit(state, "pull_review", repo, number)
    return {"id": task, **crew.start(ws, ws.get_item(crew.TODOS, task))}


def api_merge(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    repo, number = _which(body)
    head, method = str(body.get("head") or ""), str(body.get("method") or "")
    pulls.merge(state.workspace(), repo, number, head, method)
    _audit(state, "pull_merge", repo, number)
    return {"ok": True}


UNLOCKED = frozenset({"/api/pulls/refresh"})  # it waits for GitHub: the page must not wait with it

GET = {"/api/pulls": api_pulls}
POST = {
    "/api/pulls/refresh": api_refresh,
    "/api/pulls/review": api_review,
    "/api/pulls/merge": api_merge,
}
