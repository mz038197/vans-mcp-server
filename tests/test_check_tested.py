"""scripts/check_tested.py: only a commit whose files passed in a pull request of this repo goes to production (VC-667).

Most of these tests are about a commit that must not deploy."""

import importlib.util
import re
import subprocess
from pathlib import Path

import pytest

REPO_FOLDER = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("check_tested", REPO_FOLDER / "scripts/check_tested.py")
check_tested = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_tested)

REPO, COMMIT, HEAD, BEFORE = "teacher/vans-mcp-server", "c" * 40, "a" * 40, "b" * 40
PULL = {"number": 7, "merged_at": "2026-12-27T00:00:00Z", "merge_commit_sha": COMMIT, "base": {"ref": "main"},
        "head": {"sha": HEAD, "repo": {"full_name": REPO}}}
RUN = {"event": "pull_request", "status": "completed", "conclusion": "success", "head_sha": HEAD,
       "head_repository": {"full_name": REPO}, "display_title": "#7 into main: Faster", "html_url": "https://run/1"}


class GitHub:
    """The answers of the API for one merged pull request."""

    def __init__(self, pull=PULL, runs=(RUN,), behind=0, merged_tree="same", late=0):
        self.pull, self.runs, self.behind, self.merged_tree, self.late = pull, runs, behind, merged_tree, late

    def __call__(self, path):
        path = path.removeprefix(f"repos/{REPO}/")
        if path == f"commits/{COMMIT}/pulls?per_page=100":
            self.late -= 1
            return [self.pull] if self.pull and self.late < 0 else []
        if path == f"actions/workflows/tests.yml/runs?head_sha={HEAD}&event=pull_request&per_page=100":
            return {"workflow_runs": list(self.runs)}
        return {
            f"commits/{COMMIT}": {"parents": [{"sha": BEFORE}, {"sha": HEAD}], "commit": {"tree": {"sha": self.merged_tree}}},
            f"commits/{HEAD}": {"parents": [], "commit": {"tree": {"sha": "same"}}},
            f"compare/{BEFORE}...{HEAD}": {"behind_by": self.behind},
        }[path]


@pytest.fixture(autouse=True)
def no_waits(monkeypatch):
    monkeypatch.setattr(check_tested.time, "sleep", lambda _seconds: None)


def answer(capsys, github):
    code = check_tested.main(COMMIT, REPO, github)
    return code, capsys.readouterr().out


def test_a_commit_whose_files_passed_in_its_pull_request_deploys(capsys):
    code, said = answer(capsys, GitHub())
    assert code == 0 and "https://run/1" in said


def test_github_can_connect_the_commit_with_its_pull_request_a_moment_later(capsys):
    assert answer(capsys, GitHub(late=2))[0] == 0


@pytest.mark.parametrize(("github", "reason"), [
    (GitHub(pull=None), "不是由合併到 main 的 PR"),
    (GitHub(pull={**PULL, "merged_at": None}), "不是由合併到 main 的 PR"),
    (GitHub(pull={**PULL, "merge_commit_sha": "d" * 40}), "不是由合併到 main 的 PR"),
    (GitHub(pull={**PULL, "base": {"ref": "feature/x"}}), "不是由合併到 main 的 PR"),
    (GitHub(pull={**PULL, "head": {"sha": HEAD, "repo": {"full_name": "stranger/vans-mcp-server"}}}), "fork"),
    (GitHub(pull={**PULL, "head": {"sha": HEAD, "repo": None}}), "fork"),
    (GitHub(runs=()), "沒有通過的 Tests"),
    (GitHub(behind=1), "沒有最新的 main"),
    (GitHub(merged_tree="other"), "和測過的不一樣"),
], ids=["direct push", "not merged", "other commit", "other base", "fork", "deleted fork", "no run", "old main", "other files"])
def test_a_commit_without_a_tested_pull_request_does_not_deploy(capsys, github, reason):
    code, said = answer(capsys, github)
    assert code == 1
    assert said.startswith("::error::") and reason in said


@pytest.mark.parametrize("wrong", [
    {"conclusion": "failure"}, {"conclusion": "cancelled"}, {"status": "in_progress", "conclusion": None},
    {"event": "push"}, {"head_sha": "d" * 40},
    {"head_repository": {"full_name": "stranger/vans-mcp-server"}}, {"head_repository": None},
    {"display_title": "#8 into main: Faster"}, {"display_title": "#7 into feature/x: Faster"},
    {"display_title": "Faster #7 into main: "},
], ids=str)
def test_another_run_does_not_count(capsys, wrong):
    assert answer(capsys, GitHub(runs=[{**RUN, **wrong}]))[0] == 1
    assert answer(capsys, GitHub(runs=[{**RUN, **wrong}, RUN]))[0] == 0  # and it does not hide a good one


@pytest.mark.parametrize("error", [
    OSError("no gh"), ValueError("not JSON"), KeyError("workflow_runs"), subprocess.CalledProcessError(1, "gh", b"private"),
], ids=lambda error: type(error).__name__)
def test_when_github_gives_no_answer_nothing_deploys(capsys, error):
    def github(_path):
        raise error

    code, said = answer(capsys, github)
    assert code == 1
    assert "查不到測試結果" in said and "private" not in said


def test_the_title_of_a_run_says_which_pull_request_it_tested():
    workflow = (REPO_FOLDER / ".github/workflows/tests.yml").read_text(encoding="utf-8")
    title = re.search(r'^run-name: "(.*)"$', workflow, re.MULTILINE).group(1)
    title = title.replace("${{ github.event.pull_request.number }}", "7").replace("${{ github.base_ref }}", "main")
    assert title.startswith(check_tested.run_title(7))
