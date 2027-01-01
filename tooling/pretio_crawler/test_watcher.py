"""Offline unit tests for the hourly Pretio crawl watcher's decision rules."""
from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta, timezone

from tooling.pretio_crawler.adapters import ALL_ADAPTERS, DISABLED_ADAPTERS
from tooling.pretio_crawler import watcher as w

NOW = datetime(2026, 12, 11, 6, 0, tzinfo=timezone.utc)


def iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def parse_day(raw, _where):
    return date.fromisoformat(raw)


class BranchScopeTests(unittest.TestCase):
    def test_branch_kinds(self):
        self.assertEqual(w.branch_kind("automation/pretio-daily-highlights"), "daily")
        self.assertEqual(w.branch_kind("automation/pretio-prune-expired"), "prune")
        self.assertEqual(w.branch_kind("fix/pretio-adapter-rs-lidl"), "adapter_fix")
        self.assertEqual(w.branch_kind("fix/pretio-catalog-links-20261211"), "catalog_fix")
        self.assertIsNone(w.branch_kind("fix/pretio-adapter-"))
        self.assertIsNone(w.branch_kind("pretio/highlights-denner-rights-20261206"))
        self.assertIsNone(w.branch_kind("main"))

    def test_daily_may_only_touch_feeds(self):
        ok = [{"filename": "pretio/promos/highlights/ID.json", "status": "modified"},
              {"filename": "pretio/promos/highlights/v2/index.json", "status": "modified"}]
        self.assertEqual(w.disallowed_files("daily", ok), [])
        bad = ok + [{"filename": "pretio/promos/catalog_app.json", "status": "modified"},
                    {"filename": "pretio/promos/highlights/audit/x.json", "status": "added"},
                    {"filename": ".github/workflows/pretio-daily-highlights.yml", "status": "modified"}]
        self.assertEqual(len(w.disallowed_files("daily", bad)), 3)

    def test_removed_feed_is_never_routine(self):
        files = [{"filename": "pretio/promos/highlights/v2/RS.json", "status": "removed"}]
        self.assertEqual(w.disallowed_files("prune", files), ["pretio/promos/highlights/v2/RS.json"])

    def test_adapter_fix_scope_excludes_builder_and_validators(self):
        files = [{"filename": "tooling/pretio_crawler/adapters/lidl_schwarz.py", "status": "modified"},
                 {"filename": "tooling/pretio_crawler/test_crawler.py", "status": "modified"}]
        self.assertEqual(w.disallowed_files("adapter_fix", files), [])
        for path in ("tooling/pretio_crawler/builder.py",
                     "tooling/pretio_public_content/validate.py",
                     "tooling/pretio_crawler/watcher.py"):
            self.assertEqual(w.disallowed_files("adapter_fix", [{"filename": path, "status": "modified"}]),
                             [path])

    def test_catalog_fix_scope_is_catalog_only(self):
        self.assertTrue(w.file_allowed("catalog_fix", "pretio/promos/catalog_app.json"))
        self.assertFalse(w.file_allowed("catalog_fix", "pretio/promos/highlights/ID.json"))


class CrawlScheduleTests(unittest.TestCase):
    def test_stale_crawl_dispatches(self):
        runs = [{"created_at": iso(NOW - timedelta(hours=14)), "status": "completed"}]
        self.assertTrue(w.crawl_needs_dispatch(runs, NOW)[0])

    def test_recent_crawl_does_not_dispatch(self):
        runs = [{"created_at": iso(NOW - timedelta(hours=5)), "status": "completed"}]
        self.assertFalse(w.crawl_needs_dispatch(runs, NOW)[0])

    def test_running_crawl_never_dispatches(self):
        runs = [{"created_at": iso(NOW - timedelta(hours=30)), "status": "in_progress"}]
        self.assertFalse(w.crawl_needs_dispatch(runs, NOW)[0])

    def test_no_runs_dispatches(self):
        self.assertTrue(w.crawl_needs_dispatch([], NOW)[0])


class CiGateTests(unittest.TestCase):
    def run_for(self, wf, sha="abc", status="completed", conclusion="success", hours=1):
        return {"path": f".github/workflows/{wf}", "head_sha": sha, "status": status,
                "conclusion": conclusion, "created_at": iso(NOW - timedelta(hours=hours))}

    def test_all_green(self):
        runs = [self.run_for(wf) for wf in w.CHECK_WORKFLOWS]
        self.assertEqual(w.ci_state(w.latest_run_per_workflow(runs, "abc"))[0], "green")

    def test_other_sha_does_not_count(self):
        runs = [self.run_for(wf, sha="old") for wf in w.CHECK_WORKFLOWS]
        state, missing = w.ci_state(w.latest_run_per_workflow(runs, "abc"))
        self.assertEqual(state, "missing")
        self.assertEqual(len(missing), 3)

    def test_newest_run_wins(self):
        runs = [self.run_for(wf) for wf in w.CHECK_WORKFLOWS]
        runs.append(self.run_for(w.CHECK_WORKFLOWS[0], conclusion="failure", hours=2))
        self.assertEqual(w.ci_state(w.latest_run_per_workflow(runs, "abc"))[0], "green")
        runs.append(self.run_for(w.CHECK_WORKFLOWS[1], conclusion="failure", hours=0))
        self.assertEqual(w.ci_state(w.latest_run_per_workflow(runs, "abc")),
                         ("red", [w.CHECK_WORKFLOWS[1]]))

    def test_runs_waiting_for_approval_do_not_count(self):
        runs = [self.run_for(wf, conclusion="action_required") for wf in w.CHECK_WORKFLOWS]
        state, missing = w.ci_state(w.latest_run_per_workflow(runs, "abc"))
        self.assertEqual(state, "missing")  # watcher then starts its own runs
        runs += [self.run_for(wf, hours=0) for wf in w.CHECK_WORKFLOWS]
        self.assertEqual(w.ci_state(w.latest_run_per_workflow(runs, "abc"))[0], "green")

    def test_pending(self):
        runs = [self.run_for(wf) for wf in w.CHECK_WORKFLOWS[:2]]
        runs.append(self.run_for(w.CHECK_WORKFLOWS[2], status="in_progress", conclusion=None))
        self.assertEqual(w.ci_state(w.latest_run_per_workflow(runs, "abc"))[0], "pending")


class MassDropTests(unittest.TestCase):
    def test_live_count_ignores_expired(self):
        feed = {"items": [{"valid_until": "2026-12-10"}, {"valid_until": "2026-12-11"}, {}]}
        self.assertEqual(w.live_count(feed, date(2026, 12, 11), parse_day), 2)
        self.assertEqual(w.live_count(None, date(2026, 12, 11), parse_day), 0)

    def test_mass_drop_threshold(self):
        self.assertTrue(w.mass_drop(20, 9))
        self.assertFalse(w.mass_drop(20, 10))
        self.assertFalse(w.mass_drop(3, 0))  # too small to judge


class AdapterRegistryTests(unittest.TestCase):
    def test_disabled_adapters_are_not_run(self):
        names = {a.name for a in ALL_ADAPTERS}
        self.assertIn("id_tiptop", names)  # Rawamangun-only adapter reverified against live API.
        self.assertFalse(names & set(DISABLED_ADAPTERS))
        self.assertIn("iq_cosmeticca", DISABLED_ADAPTERS)
        self.assertIn("Web Bot Auth", DISABLED_ADAPTERS["iq_cosmeticca"])
        self.assertIn("iq_home1raq", names)  # Other Iraq retailer remains available.


if __name__ == "__main__":
    unittest.main()
