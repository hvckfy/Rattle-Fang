import copy
import os
import unittest
from unittest.mock import patch

import trusted_review as review


BASE = "a" * 40
HEAD = "b" * 40
REPO_ID = 10
FORK_ID = 20
RUN_ID = 30
WORKFLOW_ID = 40
PR = 50
ROOT = review.ROOT


class FakeApi:
    def __init__(self, fork=True, associated=False):
        head_repo = {"id": FORK_ID if fork else REPO_ID,
                     "full_name": "other/Fang" if fork else review.REPO}
        base_repo = {"id": REPO_ID, "full_name": review.REPO}
        self.pr = {"number": PR, "state": "open",
                   "base": {"repo": base_repo, "ref": "master", "sha": BASE},
                   "head": {"repo": head_repo, "ref": "topic/patch", "sha": HEAD}}
        self.run = {"id": RUN_ID, "workflow_id": WORKFLOW_ID, "path": review.SOURCE_WORKFLOW,
                    "event": "pull_request", "status": "completed", "repository": base_repo,
                    "head_sha": HEAD, "head_repository": head_repo, "head_branch": "topic/patch",
                    "conclusion": "failure", "pull_requests": []}
        if associated:
            self.run["pull_requests"] = [copy.deepcopy(self.pr)]
        self.event = {"action": "completed", "repository": base_repo,
                      "workflow_run": copy.deepcopy(self.run)}
        self.responses = {ROOT: {"id": REPO_ID, "full_name": review.REPO, "default_branch": "master"},
                          ROOT + "/actions/runs/" + str(RUN_ID): self.run,
                          ROOT + "/actions/workflows/api-inventory.yml":
                              {"id": WORKFLOW_ID, "path": review.SOURCE_WORKFLOW},
                          ROOT + "/pulls": [self.pr], ROOT + "/pulls/" + str(PR): self.pr,
                          ROOT + "/git/ref/heads/master":
                              {"ref": "refs/heads/master", "object": {"type": "commit", "sha": BASE}}}
        self.calls = []

    def get(self, path, query=None):
        self.calls.append((path, query))
        return copy.deepcopy(self.responses[path])

    def resolve(self):
        return review.resolve(self, self.event, "workflow_run", BASE, REPO_ID)


class TrustedReviewTests(unittest.TestCase):
    def test_exact_fork_without_event_pr_and_failure_is_reviewed(self):
        api = FakeApi()
        result = api.resolve()
        self.assertEqual(result, review.Review(PR, BASE, HEAD, FORK_ID, "topic/patch", RUN_ID))
        self.assertIn((ROOT + "/pulls", {"state": "open", "base": "master",
            "head": "other:topic/patch", "per_page": 20}), api.calls)
        review.validate_live(api, result, REPO_ID)

    def test_exact_same_repository_with_recorded_association(self):
        api = FakeApi(fork=False, associated=True)
        self.assertEqual(api.resolve().head_repo_id, REPO_ID)
        self.assertEqual(review.current_repo(api), REPO_ID)

    def test_missing_ambiguous_closed_or_wrong_repo(self):
        for mutate in (lambda a: a.responses.update({ROOT + "/pulls": []}),
                       lambda a: a.responses.update({ROOT + "/pulls": [a.pr, a.pr]}),
                       lambda a: a.pr.update(state="closed"),
                       lambda a: a.pr["base"]["repo"].update(id=11),
                       lambda a: a.pr["head"].update(repo={"id": 99, "full_name": "other/Fang"})):
            with self.subTest(mutate=mutate):
                api = FakeApi()
                mutate(api)
                with self.assertRaises(review.ReviewError):
                    api.resolve()

    def test_wrong_workflow_event_path_and_run_identifiers(self):
        for field, value in (("id", RUN_ID + 1), ("workflow_id", WORKFLOW_ID + 1),
                             ("path", ".github/workflows/evil.yml"), ("event", "push"),
                             ("status", "in_progress"), ("head_sha", "c" * 40),
                             ("head_branch", "wrong"), ("head_sha", "HEAD")):
            with self.subTest(field=field, value=value):
                api = FakeApi()
                api.run[field] = value
                with self.assertRaises(review.ReviewError):
                    api.resolve()
        api = FakeApi()
        api.event["workflow_run"]["id"] = True
        with self.assertRaises(review.ReviewError):
            api.resolve()

    def test_no_stale_base_head_or_historical_association(self):
        for mutate in (lambda a: a.pr["base"].update(sha="c" * 40),
                       lambda a: a.pr["head"].update(sha="d" * 40),
                       lambda a: a.run["pull_requests"][0]["base"].update(sha="c" * 40),
                       lambda a: a.run["pull_requests"][0].update(number=PR + 1),
                       lambda a: a.run["pull_requests"].append(a.pr)):
            with self.subTest(mutate=mutate):
                api = FakeApi(associated=True)
                mutate(api)
                with self.assertRaises(review.ReviewError):
                    api.resolve()

    def test_revalidation_after_fetch_or_report_rejects_races(self):
        api = FakeApi()
        result = api.resolve()
        api.responses[ROOT + "/git/ref/heads/master"]["object"]["sha"] = "c" * 40
        with self.assertRaises(review.ReviewError):
            review.validate_live(api, result, REPO_ID)
        api = FakeApi()
        result = api.resolve()
        api.pr["head"]["sha"] = "d" * 40
        with self.assertRaises(review.ReviewError):
            review.validate_live(api, result, REPO_ID)

    def test_manual_exact_pair_and_hostile_inputs(self):
        api = FakeApi()
        event = {"repository": {"id": REPO_ID},
                 "inputs": {"pr": str(PR), "base": BASE, "head": HEAD}}
        result = review.resolve(api, event, "workflow_dispatch", BASE, REPO_ID)
        self.assertEqual(result, review.Review(PR, BASE, HEAD, FORK_ID, "topic/patch", None))
        review.validate_live(api, result, REPO_ID)
        for field, value in (("pr", "1; touch /tmp/evil"), ("pr", "1\n::error::evil"),
                             ("pr", True), ("base", "master"), ("base", "c" * 40),
                             ("head", "d" * 40), ("head", "HEAD")):
            with self.subTest(field=field, value=value):
                hostile = copy.deepcopy(event)
                hostile["inputs"][field] = value
                with self.assertRaises(review.ReviewError):
                    review.resolve(api, hostile, "workflow_dispatch", BASE, REPO_ID)

    def test_branch_metacharacters_are_data_not_url_or_shell(self):
        api = FakeApi()
        branch = "topic/quote'\$&;?"
        api.run["head_branch"] = branch
        api.event["workflow_run"]["head_branch"] = branch
        api.pr["head"]["ref"] = branch
        result = api.resolve()
        self.assertEqual(result.head_branch, branch)
        self.assertIn((ROOT + "/pulls", {"state": "open", "base": "master",
            "head": "other:" + branch, "per_page": 20}), api.calls)
        api.run["head_branch"] = "topic\n::error::evil"
        api.event["workflow_run"]["head_branch"] = api.run["head_branch"]
        with self.assertRaises(review.ReviewError):
            api.resolve()

    def test_ambient_proxy_is_disabled(self):
        with patch.dict(os.environ, {"https_proxy": "http://user:password@proxy.invalid:8080"}):
            api = review.GitHub("fixture-read-token")
        self.assertFalse(any(isinstance(handler, review.urllib.request.ProxyHandler) and handler.proxies
                             for handler in api.opener.handlers))

    def test_redirect_is_never_followed(self):
        with self.assertRaises(review.ReviewError):
            review.NoRedirect().redirect_request(None, None, 302, "", {}, "https://evil.invalid/")


if __name__ == "__main__":
    unittest.main()
