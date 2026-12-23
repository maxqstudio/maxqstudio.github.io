#!/usr/bin/env python3
"""Pretio crawl watcher (runs several times an hour and after each crawl or CI run).

Keeps the daily Product Highlights pipeline moving without a human:

1. Starts the crawl when no run has started for ``STALE_CRAWL_HOURS``.
2. Opens the daily PR when the crawl pushed its branch but could not open it,
   or starts a fresh crawl when that branch is out of date.
3. Validates ``main``; if items have expired it rebuilds v1 + v2 without them
   and opens (or refreshes) a prune PR.
4. For routine PRs (allow-listed branch prefix *and* allow-listed files) it
   makes sure the three CI workflows ran on the exact head commit, then
   squash-merges once every gate is green.
5. Asks GitHub Pages to rebuild when ``main`` is ahead of the deployed site.

Anything it will not merge is listed under "Waiting on owner" in the job
summary and in ``watcher-report.json``.

Only trusted code from ``main`` runs here. PR code is never executed; PR data
files are read as JSON and checked with ``main``'s validators.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

CRAWL_WORKFLOW = "pretio-daily-highlights.yml"
CHECK_WORKFLOWS = (
    "pretio-content-skill-validation.yml",
    "website-security.yml",
    "pretio-catalog.yml",
)
DAILY_BRANCH = "automation/pretio-daily-highlights"
PRUNE_BRANCH = "automation/pretio-prune-expired"
ADAPTER_FIX_PREFIX = "fix/pretio-adapter-"
CATALOG_FIX_PREFIX = "fix/pretio-catalog-links-"

STALE_CRAWL_HOURS = 13
REDISPATCH_COOLDOWN_HOURS = 6
PAGES_GRACE_MINUTES = 20
CI_WAIT_SECONDS = 15 * 60
MASS_DROP_RATIO = 0.5
MASS_DROP_MIN_BEFORE = 4

FEED_RE = re.compile(r"^pretio/promos/highlights/(v2/|global/)?([A-Z]{2}|index)\.json$")
ADAPTER_RE = re.compile(r"^tooling/pretio_crawler/adapters/[a-z0-9_]+\.py$")
CRAWLER_TEST = "tooling/pretio_crawler/test_crawler.py"
CATALOG_FILE = "pretio/promos/catalog_app.json"
ACTIVE_RUN_STATES = {"queued", "in_progress", "waiting", "requested", "pending"}
# Runs that never actually tested the commit. "action_required" is what GitHub
# gives pull_request runs on bot-opened PRs that wait for a manual approval.
NON_RESULT_CONCLUSIONS = {"action_required", "cancelled", "stale", "skipped"}


# --------------------------------------------------------------------------
# Pure decision helpers (unit-tested offline in test_watcher.py)
# --------------------------------------------------------------------------

def branch_kind(ref: str) -> str | None:
    """Which routine category a head branch belongs to, or None if not routine."""
    if ref == DAILY_BRANCH:
        return "daily"
    if ref == PRUNE_BRANCH:
        return "prune"
    if ref.startswith(ADAPTER_FIX_PREFIX) and len(ref) > len(ADAPTER_FIX_PREFIX):
        return "adapter_fix"
    if ref.startswith(CATALOG_FIX_PREFIX) and len(ref) > len(CATALOG_FIX_PREFIX):
        return "catalog_fix"
    return None


def file_allowed(kind: str, path: str) -> bool:
    if kind in ("daily", "prune"):
        return bool(FEED_RE.match(path))
    if kind == "adapter_fix":
        return bool(ADAPTER_RE.match(path) or path == CRAWLER_TEST or FEED_RE.match(path))
    if kind == "catalog_fix":
        return path == CATALOG_FILE
    return False


def disallowed_files(kind: str, files: list[dict[str, Any]]) -> list[str]:
    bad = []
    for f in files:
        name = f["filename"]
        if f.get("status") == "removed" or not file_allowed(kind, name):
            bad.append(name)
        prev = f.get("previous_filename")
        if prev and not file_allowed(kind, prev):
            bad.append(prev)
    return bad


def parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def crawl_needs_dispatch(runs: list[dict[str, Any]], now: datetime) -> tuple[bool, str]:
    if any(r.get("status") in ACTIVE_RUN_STATES for r in runs):
        return False, "a crawl run is already queued or running"
    if not runs:
        return True, "no crawl run found"
    latest = max(parse_ts(r["created_at"]) for r in runs)
    age = now - latest
    if age > timedelta(hours=STALE_CRAWL_HOURS):
        return True, f"last crawl started {age.total_seconds() / 3600:.1f}h ago"
    return False, f"last crawl started {age.total_seconds() / 3600:.1f}h ago"


def recently_started(runs: list[dict[str, Any]], now: datetime, hours: float) -> bool:
    return any(now - parse_ts(r["created_at"]) < timedelta(hours=hours) for r in runs)


def latest_run_per_workflow(runs: list[dict[str, Any]], sha: str) -> dict[str, dict[str, Any]]:
    """Newest run per CHECK_WORKFLOW file for one exact head commit."""
    out: dict[str, dict[str, Any]] = {}
    for r in runs:
        if r.get("head_sha") != sha:
            continue
        if r.get("status") == "completed" and r.get("conclusion") in NON_RESULT_CONCLUSIONS:
            continue
        wf = Path(r.get("path", "")).name
        if wf not in CHECK_WORKFLOWS:
            continue
        if wf not in out or parse_ts(r["created_at"]) > parse_ts(out[wf]["created_at"]):
            out[wf] = r
    return out


def ci_state(latest: dict[str, dict[str, Any]]) -> tuple[str, list[str]]:
    """('green'|'pending'|'red'|'missing', detail) for the three CI workflows."""
    missing = [wf for wf in CHECK_WORKFLOWS if wf not in latest]
    if missing:
        return "missing", missing
    pending = [wf for wf, r in latest.items() if r.get("status") != "completed"]
    if pending:
        return "pending", pending
    red = [wf for wf, r in latest.items() if r.get("conclusion") != "success"]
    if red:
        return "red", red
    return "green", []


def live_count(feed: dict[str, Any] | None, today: date, parse_day: Callable, observation_expired: Callable | None = None) -> int:
    if not feed:
        return 0
    n = 0
    for item in feed.get("items", []):
        raw = item.get("valid_until")
        end = parse_day(raw, "valid_until") if raw else None
        if (end is None or end >= today) and not (
            observation_expired and observation_expired(item)
        ):
            n += 1
    return n


def mass_drop(before_live: int, after_live: int) -> bool:
    return before_live >= MASS_DROP_MIN_BEFORE and after_live < before_live * MASS_DROP_RATIO


# --------------------------------------------------------------------------
# GitHub / git plumbing
# --------------------------------------------------------------------------

class GitHubError(RuntimeError):
    pass


def gh(path: str, method: str = "GET", body: dict | None = None, raw: bool = False) -> Any:
    cmd = ["gh", "api", "-X", method, path]
    if raw:
        cmd += ["-H", "Accept: application/vnd.github.raw"]
    if body is not None:
        cmd += ["--input", "-"]
    proc = subprocess.run(
        cmd,
        input=json.dumps(body) if body is not None else None,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise GitHubError(f"{method} {path}: {proc.stderr.strip() or proc.stdout.strip()}")
    if raw:
        return proc.stdout
    return json.loads(proc.stdout) if proc.stdout.strip() else None


def gh_or_none(path: str) -> Any:
    try:
        return gh(path)
    except GitHubError as exc:
        if "HTTP 404" in str(exc) or "Not Found" in str(exc):
            return None
        raise


def git(*args: str, cwd: Path) -> str:
    proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {proc.stderr.strip()}")
    return proc.stdout


def py(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *args], cwd=cwd, capture_output=True, text=True)


# --------------------------------------------------------------------------
# Watcher
# --------------------------------------------------------------------------

@dataclass
class Report:
    actions: list[str] = field(default_factory=list)
    waiting_on_owner: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def markdown(self, observe_only: bool) -> str:
        lines = ["## Pretio crawl watcher", ""]
        if observe_only:
            lines += ["_Observe-only run: nothing was written._", ""]
        for title, items in (
            ("Done this run", self.actions),
            ("Waiting on owner", self.waiting_on_owner),
            ("Notes", self.notes),
        ):
            lines.append(f"### {title}")
            lines += [f"- {i}" for i in items] or ["- none"]
            lines.append("")
        return "\n".join(lines)


class Watcher:
    def __init__(self, repo: str, root: Path, observe_only: bool):
        self.repo = repo
        self.owner = repo.split("/")[0]
        self.root = root
        self.observe_only = observe_only
        self.now = datetime.now(timezone.utc)
        self.report = Report()
        self.crawl_started = False
        sys.path.insert(0, str((root / "tooling/pretio_public_content").resolve()))
        import validate as v1_val  # type: ignore

        self.v1_val = v1_val

    # -- helpers ----------------------------------------------------------
    def api(self, path: str) -> str:
        return f"repos/{self.repo}/{path}"

    def act(self, message: str, fn: Callable[[], Any] | None = None) -> Any:
        if self.observe_only:
            self.report.actions.append(f"(would) {message}")
            return None
        result = fn() if fn else None
        self.report.actions.append(message)
        return result

    def crawl_runs(self) -> list[dict[str, Any]]:
        data = gh(self.api(f"actions/workflows/{CRAWL_WORKFLOW}/runs?per_page=20"))
        return data.get("workflow_runs", [])

    def dispatch(self, workflow: str, ref: str) -> None:
        gh(self.api(f"actions/workflows/{workflow}/dispatches"), "POST", {"ref": ref})

    def start_crawl(self, why: str) -> None:
        """Dispatch the daily crawl at most once per watcher run."""
        if self.crawl_started:
            return
        self.crawl_started = True
        self.act(why, lambda: self.dispatch(CRAWL_WORKFLOW, "main"))

    def open_pr(self, head: str) -> dict[str, Any] | None:
        prs = gh(self.api(f"pulls?state=open&head={self.owner}:{head}&per_page=5"))
        return prs[0] if prs else None

    # -- 1. crawl freshness ----------------------------------------------
    def check_crawl_freshness(self, runs: list[dict[str, Any]]) -> None:
        need, why = crawl_needs_dispatch(runs, self.now)
        if need:
            self.start_crawl(f"Started the daily crawl ({why}).")
        else:
            self.report.notes.append(f"Crawl schedule OK: {why}.")

    # -- 2. stuck daily branch -------------------------------------------
    def check_daily_branch(self, runs: list[dict[str, Any]]) -> None:
        branch = gh_or_none(self.api(f"branches/{DAILY_BRANCH}"))
        if not branch or self.open_pr(DAILY_BRANCH):
            return
        head_sha = branch["commit"]["sha"]
        merged = gh(self.api(f"commits/{head_sha}/pulls"))
        if any(p.get("merged_at") for p in merged or []):
            return  # already merged; leftover branch
        cmp = gh(self.api(f"compare/main...{head_sha}"))
        if cmp["ahead_by"] == 0 or not cmp.get("files"):
            return
        if cmp["behind_by"] == 0:
            msg = gh(self.api(f"commits/{head_sha}"))["commit"]["message"].splitlines()[0]
            body = (
                "Opened by the hourly crawl watcher: the daily crawl pushed this branch "
                "but could not open the PR itself. The watcher merges it once CI is green."
            )
            self.act(
                f"Opened the daily highlights PR the crawl could not open ({msg}).",
                lambda: gh(self.api("pulls"), "POST",
                           {"title": msg, "head": DAILY_BRANCH, "base": "main", "body": body}),
            )
        elif not recently_started(runs, self.now, REDISPATCH_COOLDOWN_HOURS):
            self.start_crawl("Daily branch was out of date with no PR; started a fresh crawl.")

    # -- 3. expired items on main ----------------------------------------
    def main_is_valid(self, root: Path) -> tuple[bool, str]:
        v1 = py(["tooling/pretio_public_content/validate.py", "--strict-expiry"], root)
        if v1.returncode != 0:
            return False, (v1.stderr or v1.stdout).strip()[-400:]
        v2 = py(["-m", "tooling.pretio_crawler.runner", "--validate-v2-only"], root)
        if v2.returncode != 0:
            return False, (v2.stderr or v2.stdout).strip()[-400:]
        v4 = py(["-m", "tooling.pretio_crawler.runner", "--validate-global-only"], root)
        if v4.returncode != 0:
            return False, (v4.stderr or v4.stdout).strip()[-400:]
        return True, ""

    def check_expired_on_main(self) -> None:
        ok, err = self.main_is_valid(self.root)
        existing = self.open_pr(PRUNE_BRANCH)
        if ok:
            self.report.notes.append("main passes strict v1 + v2 validation.")
            if existing:
                self.act(
                    f"Closed prune PR #{existing['number']}: main is valid again.",
                    lambda: gh(self.api(f"pulls/{existing['number']}"), "PATCH", {"state": "closed"}),
                )
            return
        if "expired" not in err:
            self.report.waiting_on_owner.append(
                f"main fails validation for a reason other than expiry: `{err.splitlines()[-1]}`"
            )
            return
        if existing:
            head = existing["head"]["sha"]
            behind = gh(self.api(f"compare/main...{head}"))["behind_by"]
            built_today = parse_ts(existing["updated_at"]).date() == self.now.date()
            if behind == 0 and built_today and ci_state(self.ci_for(head))[0] != "red":
                self.report.notes.append(
                    f"Prune PR #{existing['number']} is current; waiting for it to merge."
                )
                return

        work = Path(tempfile.mkdtemp(prefix="pretio-prune-"))
        wt = work / "wt"
        try:
            git("worktree", "add", "--detach", str(wt), "origin/main", cwd=self.root)
            prune = py(["-m", "tooling.pretio_crawler.runner", "--prune-only"], wt)
            ok_after, err_after = self.main_is_valid(wt)
            if prune.returncode != 0 or not ok_after:
                self.report.waiting_on_owner.append(
                    "Pruning expired items did not make main valid: "
                    f"`{(prune.stderr or err_after).strip().splitlines()[-1]}`"
                )
                return
            if not git("status", "--porcelain", "--", "pretio/promos/highlights", cwd=wt).strip():
                return
            removed = json.loads(prune.stdout)
            counts = ", ".join(
                f"{feed} {cc} -{info['expired_removed']}"
                for feed in ("v1", "v2")
                for cc, info in removed[feed].items()
                if info["expired_removed"]
            )
            today = self.now.strftime("%Y-%m-%d")
            title = f"chore(pretio): remove expired highlights ({today})"

            def push_and_pr() -> None:
                git("config", "user.name", "github-actions[bot]", cwd=wt)
                git("config", "user.email",
                    "41898282+github-actions[bot]@users.noreply.github.com", cwd=wt)
                git("add", "pretio/promos/highlights", cwd=wt)
                git("commit", "-m", title, cwd=wt)
                git("push", "--force", "origin", f"HEAD:refs/heads/{PRUNE_BRANCH}", cwd=wt)
                body = (
                    "Opened by the hourly crawl watcher. `main` failed strict validation "
                    f"because of expired items. Removed: {counts}.\n\n"
                    "Built with `python -m tooling.pretio_crawler.runner --prune-only` "
                    "from `main`; strict v1 + v2 validation passes on this branch."
                )
                if existing:
                    gh(self.api(f"pulls/{existing['number']}"), "PATCH", {"title": title, "body": body})
                else:
                    gh(self.api("pulls"), "POST",
                       {"title": title, "head": PRUNE_BRANCH, "base": "main", "body": body})

            self.act(f"Rebuilt feeds without expired items and opened/updated the prune PR ({counts}).",
                     push_and_pr)
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=self.root,
                           capture_output=True)
            shutil.rmtree(work, ignore_errors=True)

    # -- 4. gate and merge routine PRs -----------------------------------
    def read_json_at(self, path: str, ref: str) -> dict[str, Any] | None:
        try:
            return json.loads(gh(self.api(f"contents/{path}?ref={ref}"), raw=True))
        except GitHubError:
            return None

    def drops(self, files: list[dict[str, Any]], head_sha: str, base_sha: str) -> list[str]:
        out = []
        for f in files:
            m = FEED_RE.match(f["filename"])
            if not m or m.group(2) == "index":
                continue
            cc = m.group(2)
            today = self.v1_val.country_today(cc)
            if m.group(1) == "global/":
                from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
                index = self.read_json_at("pretio/promos/highlights/global/index.json", head_sha)
                rows = [entry for entry in (index or {}).get("countries", []) if entry.get("code") == cc]
                try:
                    if len(rows) != 1:
                        raise ValueError("missing or duplicate global timezone")
                    today = self.now.astimezone(ZoneInfo(rows[0]["timezone"])).date()
                except (KeyError, ValueError, TypeError, ZoneInfoNotFoundError):
                    out.append(f"{f['filename']}: cannot verify market date")
                    continue
            stale = lambda item: self.v1_val.observation_expired(item, cc, self.now)
            before = live_count(self.read_json_at(f["filename"], base_sha), today, self.v1_val.parse_day, stale)
            after = live_count(self.read_json_at(f["filename"], head_sha), today, self.v1_val.parse_day, stale)
            if mass_drop(before, after):
                out.append(f"{f['filename']}: {before} -> {after} live items")
        return out

    def catalog_baseline_ok(self, head_sha: str) -> tuple[bool, str]:
        work = Path(tempfile.mkdtemp(prefix="pretio-catalog-"))
        wt = work / "wt"
        try:
            git("worktree", "add", "--detach", str(wt), "origin/main", cwd=self.root)
            baseline = work / "baseline.json"
            shutil.copyfile(wt / CATALOG_FILE, baseline)
            (wt / CATALOG_FILE).write_text(
                gh(self.api(f"contents/{CATALOG_FILE}?ref={head_sha}"), raw=True), encoding="utf-8"
            )
            res = py(["tooling/pretio_public_content/validate.py", "--strict-expiry",
                      "--baseline-catalog", str(baseline)], wt)
            return res.returncode == 0, (res.stderr or res.stdout).strip()[-300:]
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=self.root,
                           capture_output=True)
            shutil.rmtree(work, ignore_errors=True)

    def ci_for(self, sha: str) -> dict[str, dict[str, Any]]:
        runs = gh(self.api(f"actions/runs?head_sha={sha}&per_page=50")).get("workflow_runs", [])
        return latest_run_per_workflow(runs, sha)

    def pr_details(self, number: int) -> dict[str, Any]:
        pr = gh(self.api(f"pulls/{number}"))
        if pr.get("mergeable") is None:
            time.sleep(5)
            pr = gh(self.api(f"pulls/{number}"))
        return pr

    def gate_and_merge(self, runs: list[dict[str, Any]]) -> None:
        prs = gh(self.api("pulls?state=open&base=main&per_page=50"))
        pending: list[dict[str, Any]] = []
        for pr in prs:
            n, ref = pr["number"], pr["head"]["ref"]
            kind = branch_kind(ref)
            same_repo = pr["head"]["repo"] and pr["head"]["repo"]["full_name"] == self.repo
            if not kind or not same_repo or pr.get("draft"):
                if "pretio" not in f"{ref} {pr['title']}".lower():
                    continue  # other sites in this repo are not the watcher's business
                age = (self.now - parse_ts(pr["created_at"])).days
                self.report.waiting_on_owner.append(
                    f"PR #{n} `{ref}` is not routine; left for you ({age} days open): {pr['title']}"
                )
                continue
            pending.append(pr)

        dispatched = False
        for pr in pending:
            if self.observe_only:
                continue
            sha, ref = pr["head"]["sha"], pr["head"]["ref"]
            missing = [wf for wf in CHECK_WORKFLOWS if wf not in self.ci_for(sha)]
            for wf in missing:
                self.dispatch(wf, ref)
                dispatched = True
            if missing:
                self.report.actions.append(f"Started CI on PR #{pr['number']}: {', '.join(missing)}.")

        if dispatched:
            deadline = time.monotonic() + CI_WAIT_SECONDS
            while time.monotonic() < deadline:
                time.sleep(30)
                states = [ci_state(self.ci_for(p["head"]["sha"]))[0] for p in pending]
                if all(s in ("green", "red") for s in states):
                    break

        merged_any = False
        for pr in pending:
            merged_any |= self.try_merge(pr, runs)
        if merged_any:
            self.request_pages_build("after merge")

    def try_merge(self, pr: dict[str, Any], runs: list[dict[str, Any]]) -> bool:
        n, ref, sha = pr["number"], pr["head"]["ref"], pr["head"]["sha"]
        kind = branch_kind(ref)
        files: list[dict[str, Any]] = []
        page = 1
        while True:
            batch = gh(self.api(f"pulls/{n}/files?per_page=100&page={page}"))
            files += batch
            if len(batch) < 100:
                break
            page += 1

        bad = disallowed_files(kind, files)
        if bad:
            self.report.waiting_on_owner.append(
                f"PR #{n} touches files outside its routine scope: {', '.join(sorted(set(bad))[:5])}"
            )
            return False

        details = self.pr_details(n)
        if details.get("mergeable_state") == "dirty" or details.get("mergeable") is False:
            if kind == "daily":
                if not recently_started(runs, self.now, REDISPATCH_COOLDOWN_HOURS):
                    self.start_crawl(f"PR #{n} conflicts with main; started a fresh crawl to rebuild it.")
            elif kind == "prune":
                self.report.notes.append(f"Prune PR #{n} conflicts; it is rebuilt from main next hour.")
            else:
                self.report.waiting_on_owner.append(f"PR #{n} conflicts with main and needs a rebase.")
            return False

        dropped = self.drops(files, sha, details["base"]["sha"])
        if dropped:
            self.report.waiting_on_owner.append(
                f"PR #{n} would drop more than half of a country's live items: {'; '.join(dropped)}"
            )
            return False

        if any(f["filename"] == CATALOG_FILE for f in files):
            ok, err = self.catalog_baseline_ok(sha)
            if not ok:
                self.report.waiting_on_owner.append(f"PR #{n} fails the catalog URL-rotation check: `{err}`")
                return False

        state, detail = ci_state(self.ci_for(sha))
        if state == "pending" or state == "missing":
            self.report.notes.append(f"PR #{n}: CI still running ({', '.join(detail)}); merge next hour.")
            return False
        if state == "red":
            self.report.waiting_on_owner.append(f"PR #{n}: CI failed in {', '.join(detail)}.")
            return False

        def merge() -> None:
            gh(self.api(f"pulls/{n}/merge"), "PUT",
               {"merge_method": "squash", "sha": sha, "commit_title": f"{pr['title']} (#{n})"})
            try:
                gh(self.api(f"git/refs/heads/{ref}"), "DELETE")
            except GitHubError:
                pass

        try:
            self.act(f"Squash-merged PR #{n} ({pr['title']}) after all gates passed.", merge)
        except GitHubError as exc:
            self.report.waiting_on_owner.append(f"PR #{n} passed every gate but GitHub refused the merge: {exc}")
            return False
        return not self.observe_only

    # -- 5. pages deployment ---------------------------------------------
    def request_pages_build(self, why: str) -> None:
        try:
            self.act(f"Asked GitHub Pages to rebuild ({why}).",
                     lambda: gh(self.api("pages/builds"), "POST"))
        except GitHubError as exc:
            self.report.waiting_on_owner.append(f"Pages rebuild request was refused: {exc}")

    def check_pages(self) -> None:
        main = gh(self.api("branches/main"))
        main_sha = main["commit"]["sha"]
        committed = parse_ts(main["commit"]["commit"]["committer"]["date"])
        runs = gh(self.api("actions/runs?event=dynamic&per_page=10")).get("workflow_runs", [])
        pages = [r for r in runs if r.get("path", "").endswith("pages-build-deployment")]
        if any(r.get("status") in ACTIVE_RUN_STATES for r in pages):
            return
        deployed = next((r for r in pages if r.get("conclusion") == "success"), None)
        if deployed and deployed["head_sha"] == main_sha:
            self.report.notes.append("Live site is on the latest main commit.")
            return
        if self.now - committed > timedelta(minutes=PAGES_GRACE_MINUTES):
            self.request_pages_build("live site is behind main")

    # -- run -------------------------------------------------------------
    def run(self) -> Report:
        runs = self.crawl_runs()
        for step in (
            lambda: self.check_crawl_freshness(runs),
            lambda: self.check_daily_branch(runs),
            self.check_expired_on_main,
            lambda: self.gate_and_merge(runs),
            self.check_pages,
        ):
            try:
                step()
            except (GitHubError, RuntimeError) as exc:
                self.report.waiting_on_owner.append(f"Watcher step failed: {exc}")
        return self.report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--observe-only", action="store_true")
    parser.add_argument("--report-json", type=Path, default=None)
    args = parser.parse_args()

    repo = os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        print("GITHUB_REPOSITORY is not set", file=sys.stderr)
        return 2
    report = Watcher(repo, args.root, args.observe_only).run()
    md = report.markdown(args.observe_only)
    print(md)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(md + "\n")
    if args.report_json:
        args.report_json.write_text(json.dumps(report.__dict__, indent=2) + "\n", encoding="utf-8")
    # A failing step inside the watcher fails the job, so GitHub e-mails the owner.
    return 1 if any(i.startswith("Watcher step failed") for i in report.waiting_on_owner) else 0


if __name__ == "__main__":
    sys.exit(main())
