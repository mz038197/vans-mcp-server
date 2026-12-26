"""Did the tests pass on exactly the files of this commit of main, before it was merged?

    python scripts/check_tested.py <commit>   exit code 0: it can go to production. 1: it cannot, and the output says why

The workflow Fly Deploy asks this before each deploy, because no tests run after a merge (VC-667).
It needs GH_TOKEN and GITHUB_REPOSITORY. All the facts come from GitHub:

- A pull request into main made the commit, and its branch is in this repo. A fork never counts.
- The workflow Tests passed for that pull request, on the last commit of its branch.
- The branch had the newest main when it was merged, and the merge changed no file. The tests ran on the branch together with the main
  of that time, so they ran on exactly these files. An administrator can merge without this, so it is not certain.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from typing import Callable

TESTS = "tests.yml"
# Directly after a merge, GitHub can need a moment before it connects the commit with its pull request.
WAITS = (2, 5, 10)

GitHub = Callable[[str], object]


class NotTested(Exception):
    """Why this commit cannot go to production."""


def run_title(number: int) -> str:
    """The start of the title of a Tests run (`run-name` in tests.yml). It says which pull request the run tested."""
    return f"#{number} into main: "


def pull_request_of(commit: str, repo: str, github: GitHub) -> dict | None:
    """The pull request that made this commit of main."""
    for pull in github(f"repos/{repo}/commits/{commit}/pulls?per_page=100"):
        if pull["merged_at"] and pull["merge_commit_sha"] == commit and pull["base"]["ref"] == "main":
            return pull
    return None


def tested_run(commit: str, repo: str, github: GitHub) -> str:
    """The address of the Tests run that passed with the files of this commit. Without one, NotTested."""
    pull = pull_request_of(commit, repo, github)
    for seconds in WAITS:
        if pull:
            break
        time.sleep(seconds)
        pull = pull_request_of(commit, repo, github)
    if not pull:
        raise NotTested("這個 commit 不是由合併到 main 的 PR 產生的。")
    number, head = pull["number"], pull["head"]["sha"]
    if (pull["head"]["repo"] or {}).get("full_name") != repo:
        raise NotTested(f"PR #{number} 來自 fork，它的測試結果不算數。")

    runs = github(f"repos/{repo}/actions/workflows/{TESTS}/runs?head_sha={head}&event=pull_request&per_page=100")
    passed = [run for run in runs["workflow_runs"]
              if run["event"] == "pull_request" and run["status"] == "completed" and run["conclusion"] == "success"
              and run["head_sha"] == head and (run["head_repository"] or {}).get("full_name") == repo
              and run["display_title"].startswith(run_title(number))]
    if not passed:
        raise NotTested(f"PR #{number} 的最後一個 commit 沒有通過的 Tests。")

    merged = github(f"repos/{repo}/commits/{commit}")
    before = merged["parents"][0]["sha"]
    if github(f"repos/{repo}/compare/{before}...{head}")["behind_by"] != 0:
        raise NotTested(f"PR #{number} 合併時，分支沒有最新的 main，或是用了 rebase 合併，所以不能確認合併後的內容測過。")
    if merged["commit"]["tree"]["sha"] != github(f"repos/{repo}/commits/{head}")["commit"]["tree"]["sha"]:
        raise NotTested(f"PR #{number} 合併後的內容和測過的不一樣。")
    return passed[0]["html_url"]


def ask_github(path: str) -> object:
    return json.loads(subprocess.run(["gh", "api", path], capture_output=True, check=True, timeout=60).stdout)


def main(commit: str, repo: str, github: GitHub = ask_github) -> int:
    try:
        run = tested_run(commit, repo, github)
    except NotTested as reason:
        print(f"::error::沒有部署 {commit}：{reason}")
        return 1
    except (OSError, ValueError, LookupError, TypeError, AttributeError, subprocess.SubprocessError) as error:
        # The name only: the output of gh is not ours to print.
        print(f"::error::沒有部署 {commit}：向 GitHub 查不到測試結果（{type(error).__name__}）。請稍後手動執行 Fly Deploy。")
        return 1
    print(f"::notice::{commit} 的內容已經在 PR 測過：{run}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1], os.environ["GITHUB_REPOSITORY"]))
