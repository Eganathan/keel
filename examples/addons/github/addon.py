"""GitHub for Keel: one question on standard input, one answer on standard output. It talks to api.github.com with
your token, or with the token of the `gh` command when you gave none. The token goes nowhere else."""

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

API = os.environ.get("GITHUB_API", "https://api.github.com").rstrip("/")
WHO = "author { login } createdAt"
ISSUES = f"number title body url {WHO} labels(first: 10) {{ nodes {{ name }} }}"
PULLS = f"""{ISSUES} isDraft baseRefName headRefName headRefOid mergeable reviewDecision additions deletions
changedFiles commits(last: 1) {{ nodes {{ commit {{ statusCheckRollup {{ state }} }} }} }}"""
CHECKS = {"SUCCESS": "passing", "FAILURE": "failing", "ERROR": "failing", "PENDING": "running",
          "EXPECTED": "running"}  # fmt: skip
MERGEABLE = {"MERGEABLE": "yes", "CONFLICTING": "conflict"}


class Refused(Exception):
    pass


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None  # the token is for this address only


def token():
    if os.environ.get("GITHUB_TOKEN"):
        return os.environ["GITHUB_TOKEN"]
    try:
        done = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=10)
        if done.returncode == 0 and done.stdout.strip():
            return done.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    raise Refused("it has no token: set GITHUB_TOKEN, or sign in with `gh auth login`")


def request(method, path, body=None):
    if not re.match(r"https://|http://127\.0\.0\.1:", API):
        raise Refused("the address must be https")
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Authorization": f"Bearer {token()}", "Accept": "application/vnd.github+json",
               "User-Agent": "keel-addon-github", "Content-Type": "application/json"}  # fmt: skip
    asked = urllib.request.Request(API + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.build_opener(Stay).open(asked, timeout=25) as answer:
            return json.loads(answer.read() or b"null")
    except urllib.error.HTTPError as error:
        try:
            said = str(json.loads(error.read()).get("message", ""))
        except (ValueError, AttributeError):
            said = ""
        if error.code == 401:
            said = "the token is not valid, or it has run out"
        needs = error.headers.get("X-Accepted-GitHub-Permissions")
        if error.code == 403 and needs:
            said = (
                f"the token may not do this: it needs {needs.replace('=', ' ').replace('_', ' ')}"
            )
        raise Refused(f"{said or 'it refused'} (HTTP {error.code})") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise Refused("GitHub could not be reached") from None


def query(repo, inside):
    owner, name = repo.split("/")
    text = f"query($o: String!, $n: String!) {{ repository(owner: $o, name: $n) {{ {inside} }} }}"
    answer = request("POST", "/graphql", {"query": text, "variables": {"o": owner, "n": name}})
    found = (answer.get("data") or {}).get("repository")
    if found is None:
        raise Refused(str((answer.get("errors") or [{}])[0].get("message", "it was not found")))
    return found


def login(raw):
    return (raw.get("author") or {}).get("login") or "someone"


def item(raw):
    return {"number": raw["number"], "title": raw["title"], "body": raw["body"], "url": raw["url"],
            "author": login(raw), "created": raw["createdAt"],
            "labels": [label["name"] for label in raw["labels"]["nodes"]]}  # fmt: skip


def pull(raw):
    last = raw["commits"]["nodes"]
    rollup = last[0]["commit"]["statusCheckRollup"] if last else None
    return {**item(raw), "draft": raw["isDraft"], "base": raw["baseRefName"], "head": raw["headRefName"],
            "sha": raw["headRefOid"], "mergeable": MERGEABLE.get(raw["mergeable"], "unknown"),
            "decision": (raw["reviewDecision"] or "").lower().replace("_", " "),
            "checks": CHECKS.get(rollup["state"], "none") if rollup else "none",
            "added": raw["additions"], "removed": raw["deletions"], "files": raw["changedFiles"],
            "ref": f"refs/pull/{raw['number']}/head"}  # fmt: skip


def listed(args, kind, fields):
    order = "orderBy: {field: CREATED_AT, direction: DESC}"
    first = max(1, min(100, int(args.get("limit", 50))))
    found = query(
        args["repo"], f"{kind}(first: {first}, states: OPEN, {order}) {{ nodes {{ {fields} }} }}"
    )
    return found[kind]["nodes"]


def thread(args):
    fields = f"issue(number: {int(args['number'])}) {{ body comments(first: 100) {{ nodes {{ body {WHO} }} }} }}"
    issue = query(args["repo"], fields)["issue"]
    said = [
        {"author": login(c), "body": c["body"], "created": c["createdAt"]}
        for c in issue["comments"]["nodes"]
    ]
    return {"body": issue["body"], "comments": said}


def comment(args):
    request(
        "POST",
        f"/repos/{args['repo']}/issues/{int(args['number'])}/comments",
        {"body": args["text"]},
    )


def close(args):
    if args.get("text"):
        comment(args)
    reason = args["reason"].replace(" ", "_")
    request(
        "PATCH",
        f"/repos/{args['repo']}/issues/{int(args['number'])}",
        {"state": "closed", "state_reason": reason},
    )


def merge(args):
    # GitHub refuses when the pull request is no longer at this commit
    body = {"sha": args["sha"], "merge_method": args["method"]}
    request("PUT", f"/repos/{args['repo']}/pulls/{int(args['number'])}/merge", body)


CALLS = {
    "check": lambda _args: f"Signed in as {request('GET', '/user')['login']}.",
    "issues.list": lambda args: [item(raw) for raw in listed(args, "issues", ISSUES)],
    "issues.thread": thread,
    "issues.comment": comment,
    "issues.close": close,
    "pulls.list": lambda args: [pull(raw) for raw in listed(args, "pullRequests", PULLS)],
    "pulls.merge": merge,
}


def main():
    asked = json.load(sys.stdin)
    try:
        call = CALLS.get(asked["call"])
        if call is None:
            raise Refused(f"it does not know {asked['call']}")
        repo = asked["args"].get("repo")
        if repo is not None and not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            raise Refused("that is not a repository's name")
        answer = {"ok": True, "result": call(asked["args"])}
    except Refused as error:
        answer = {"ok": False, "error": str(error)}
    except (KeyError, TypeError, ValueError, IndexError) as error:
        answer = {
            "ok": False,
            "error": f"GitHub's answer was not as expected ({type(error).__name__})",
        }
    json.dump(answer, sys.stdout)


main()
