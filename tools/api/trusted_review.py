#!/usr/bin/env python3
"""Resolve and verify a PR using only reviewed default-branch code and GitHub metadata."""
import argparse
from dataclasses import dataclass, asdict
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.parse
import urllib.request

REPO = "hvckfy/Rattle-Fang"
ROOT = "/repos/" + REPO
BRANCH = "master"
SOURCE_WORKFLOW = ".github/workflows/api-inventory.yml"
MAX_RESPONSE = 2 * 1024 * 1024
SHA = re.compile(r"[0-9a-f]{40}\Z")
OWNER = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})\Z")


class ReviewError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ReviewError(message)


def sha(value):
    require(isinstance(value, str) and SHA.fullmatch(value), "invalid exact revision")
    return value


def positive(value):
    require(type(value) is int and 0 < value < 2**63, "invalid numeric identifier")
    return value


def number_input(value):
    require(isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,18}", value),
            "invalid manual PR number")
    return positive(int(value))


def owner_branch(repo, branch):
    fullname = repo["full_name"]
    require(isinstance(fullname, str) and len(fullname) <= 140 and fullname.count("/") == 1,
            "invalid head repository name")
    owner, name = fullname.split("/")
    require(OWNER.fullmatch(owner) and name, "invalid head repository owner")
    require(isinstance(branch, str) and 0 < len(branch.encode()) <= 255 and
            all(ord(c) >= 32 and ord(c) != 127 for c in branch), "invalid head branch")
    return owner, branch


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ReviewError("unexpected GitHub API redirect")


class GitHub:
    """Fixed origin and bounded responses, no ambient proxy credentials or redirects."""

    def __init__(self, token):
        require(bool(token), "read-only GitHub token unavailable")
        self.token = token
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def get(self, path, query=None):
        require(path.startswith(ROOT + "/") or path == ROOT, "unexpected API path")
        url = "https://api.github.com" + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
            "Authorization": "Bearer " + self.token, "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "fang-trusted-api-review"})
        with self.opener.open(request, timeout=30) as response:
            require('rel="next"' not in response.headers.get("Link", ""), "ambiguous paginated API response")
            data = response.read(MAX_RESPONSE + 1)
        require(len(data) <= MAX_RESPONSE, "GitHub API response exceeds bound")
        return json.loads(data)


@dataclass(frozen=True)
class Review:
    pr: int
    base: str
    head: str
    head_repo_id: int
    head_branch: str
    trigger_run: int | None


def current_repo(api):
    repository = api.get(ROOT)
    require(repository["full_name"].lower() == REPO.lower() and
            repository["default_branch"] == BRANCH, "unexpected repository or default branch")
    return positive(repository["id"])


def check_pr(pr, repo_id, base, head, head_repo_id=None, branch=None):
    require(pr["state"] == "open" and pr["base"]["ref"] == BRANCH and
            positive(pr["base"]["repo"]["id"]) == repo_id and
            sha(pr["base"]["sha"]) == base and sha(pr["head"]["sha"]) == head,
            "PR is closed, stale or targets a different base")
    actual_id = positive(pr["head"]["repo"]["id"])
    actual_branch = pr["head"]["ref"]
    owner_branch(pr["head"]["repo"], actual_branch)
    require(head_repo_id is None or actual_id == head_repo_id, "PR head repository differs")
    require(branch is None or actual_branch == branch, "PR head branch differs")
    return actual_id, actual_branch


def resolve(api, event, kind, base, repo_id):
    """Treat event IDs/metadata solely as data; resolve live PR via trusted REST."""
    sha(base)
    require(positive(event["repository"]["id"]) == repo_id, "event repository differs")
    if kind == "workflow_dispatch":
        inputs = event["inputs"]
        pr_number = number_input(inputs["pr"])
        require(sha(inputs["base"]) == base, "manual base is not reviewed workflow revision")
        head = sha(inputs["head"])
        detail = api.get(ROOT + "/pulls/" + str(pr_number))
        require(positive(detail["number"]) == pr_number, "manual PR number differs")
        head_repo_id, branch = check_pr(detail, repo_id, base, head)
        return Review(pr_number, base, head, head_repo_id, branch, None)
    require(kind == "workflow_run" and event["action"] == "completed", "unexpected trigger")
    event_run = event["workflow_run"]
    run_id = positive(event_run["id"])
    run = api.get(ROOT + "/actions/runs/" + str(run_id))
    canonical = api.get(ROOT + "/actions/workflows/api-inventory.yml")
    require(canonical["path"] == SOURCE_WORKFLOW and run["path"] == SOURCE_WORKFLOW and
            positive(run["workflow_id"]) == positive(canonical["id"]) and
            positive(run["id"]) == run_id and run["event"] == "pull_request" and
            run["status"] == "completed" and positive(run["repository"]["id"]) == repo_id,
            "trigger is not a completed canonical candidate PR workflow")
    head = sha(run["head_sha"])
    head_repo_id = positive(run["head_repository"]["id"])
    owner, branch = owner_branch(run["head_repository"], run["head_branch"])
    require(sha(event_run["head_sha"]) == head and
            positive(event_run["head_repository"]["id"]) == head_repo_id and
            event_run["head_branch"] == branch and
            positive(event_run["workflow_id"]) == positive(canonical["id"]) and
            event_run["event"] == "pull_request", "trigger event and stored run differ")
    # Fork runs may have an empty pull_requests array. Resolve from the live
    # PR listing, not from candidate artifacts, title, payload or workflow output.
    listing = api.get(ROOT + "/pulls", {"state": "open", "base": BRANCH,
                                       "head": owner + ":" + branch, "per_page": 20})
    require(isinstance(listing, list) and len(listing) == 1, "missing or ambiguous open PR association")
    listed = listing[0]
    pr_number = positive(listed["number"])
    check_pr(listed, repo_id, base, head, head_repo_id, branch)
    associated = run["pull_requests"]
    require(isinstance(associated, list) and len(associated) <= 1, "ambiguous recorded PR association")
    if associated:
        historical = associated[0]
        require(positive(historical["number"]) == pr_number and
                positive(historical["base"]["repo"]["id"]) == repo_id and
                historical["base"]["ref"] == BRANCH and sha(historical["base"]["sha"]) == base and
                positive(historical["head"]["repo"]["id"]) == head_repo_id and
                historical["head"]["ref"] == branch and sha(historical["head"]["sha"]) == head,
                "stored PR association is stale or differs")
    result = Review(pr_number, base, head, head_repo_id, branch, run_id)
    validate_live(api, result, repo_id)
    return result


def validate_live(api, review, repo_id):
    master = api.get(ROOT + "/git/ref/heads/" + BRANCH)
    require(master["ref"] == "refs/heads/" + BRANCH and master["object"]["type"] == "commit" and
            sha(master["object"]["sha"]) == review.base, "reviewed default branch advanced")
    detail = api.get(ROOT + "/pulls/" + str(review.pr))
    require(positive(detail["number"]) == review.pr, "live PR number differs")
    check_pr(detail, repo_id, review.base, review.head, review.head_repo_id, review.head_branch)


def git(repo, *args):
    result = subprocess.run(["git", "-C", str(repo), *args], stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=120, check=True)
    require(len(result.stdout) <= 1024, "unexpected Git command output")
    return result.stdout.decode("utf-8").strip()


def event_data(path):
    with open(path, "rb") as file:
        data = file.read(MAX_RESPONSE + 1)
    require(len(data) <= MAX_RESPONSE, "event payload exceeds bound")
    return json.loads(data)


def run_review(repo, output, api, env):
    require(env["GITHUB_REPOSITORY"].lower() == REPO.lower() and
            env["GITHUB_REF"] == "refs/heads/" + BRANCH, "not the trusted default-branch workflow")
    base = sha(env["GITHUB_SHA"])
    require(git(repo, "rev-parse", "HEAD") == base, "checkout is not reviewed default branch")
    require(git(repo, "remote", "get-url", "origin") in
            ("https://github.com/" + REPO, "https://github.com/" + REPO + ".git"),
            "unexpected checkout origin")
    repo_id = current_repo(api)
    review = resolve(api, event_data(env["GITHUB_EVENT_PATH"]), env["GITHUB_EVENT_NAME"], base, repo_id)
    validate_live(api, review, repo_id)
    # Fetch only the numeric server PR ref; never checkout, run, cache or
    # inspect worktree paths from the candidate. Verify exact object identity.
    git(repo, "fetch", "--no-tags", "--no-recurse-submodules", "origin", f"refs/pull/{review.pr}/head")
    require(git(repo, "rev-parse", "FETCH_HEAD") == review.head and
            git(repo, "rev-parse", "HEAD") == review.base, "fetched PR objects differ from exact review pair")
    result = subprocess.run([sys.executable, "-I", str(repo / "tools/api/public_api.py"),
                            "--repository", str(repo), "--base", review.base, "--head", review.head,
                            "--output", str(output)], timeout=240, check=False)
    validate_live(api, review, repo_id)
    require(git(repo, "rev-parse", "HEAD") == review.base, "trusted checkout changed")
    association = asdict(review)
    # Branch names are metadata only; no untrusted names in log output.
    association["status"] = "verified" if result.returncode == 0 else "inventory_failed"
    association["workflow_sha"] = base
    association["trigger"] = env["GITHUB_EVENT_NAME"]
    (output / "association.json").write_text(json.dumps(association, indent=2, sort_keys=True) + "\n")
    return result.returncode == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        # Keep the read token out of the subsequently launched Git/extractor
        # environment. All network metadata queries stay in this process.
        api = GitHub(os.environ.pop("GH_TOKEN", ""))
        ok = run_review(args.repository.resolve(), args.output.resolve(), api, os.environ)
    except (ReviewError, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        # Never echo arbitrary Git/API exception text, URLs, credentials or
        # candidate payload in Actions stdout. An incomplete report is not valid.
        message = str(error) if isinstance(error, ReviewError) else "required trusted review input unavailable"
        try:
            args.output.mkdir(parents=True, exist_ok=True)
            (args.output / "association.json").write_text(json.dumps(
                {"status": "failed", "error": message}, indent=2) + "\n")
        except OSError:
            pass
        ok = False
    print("Trusted API review verified" if ok else "Trusted API review failed; inspect association and inventory artifacts")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
