"""Tests for verdicts, reports, the command line, the demo systems and the demo syncs.

Expected numbers are worked out by hand in the comments.
"""
import ast
import unittest
from pathlib import Path

import run as cli
from demo.adapters import DEMO_SYNCS, InMemorySyncAdapter, make_demo_adapter
from demo.sync_careful import CarefulSync
from demo.systems import ContactSystem, parse_utc
from kit.adapter import RateLimitError, SimulatedCrash, SyncStopped, SyncTimeoutError
from kit.runner import (
    COULD_NOT_CHECK,
    FAIL,
    PASS,
    ScenarioResult,
    SuiteReport,
    format_comparison,
    format_report,
    run_suite,
)
from kit.scenarios import SCENARIOS
from tests.helpers import quiet
from tests.test_broken_syncs import BROKEN

ROOT = Path(__file__).resolve().parent.parent


def report_with(*statuses):
    """A full report: the given statuses first, then PASS for every other scenario."""
    padded = [*statuses, *[PASS] * (len(SCENARIOS) - len(statuses))]
    return SuiteReport("x", tuple(
        ScenarioResult(s.id, s.title, status, "want", "got")
        for s, status in zip(SCENARIOS, padded)
    ))


class VerdictTest(unittest.TestCase):
    def test_overall(self):
        self.assertEqual(report_with().overall, PASS)
        self.assertEqual(report_with(COULD_NOT_CHECK).overall, COULD_NOT_CHECK)
        self.assertEqual(report_with(FAIL, COULD_NOT_CHECK).overall, FAIL)

    def test_anything_less_than_a_full_run_has_no_overall_result(self):
        full = report_with().results
        self.assertEqual(SuiteReport("x", ()).overall, "0 of 18 run")
        self.assertEqual(SuiteReport("x", full[:1]).overall, "1 of 18 run")
        self.assertEqual(SuiteReport("x", full[:17]).overall, "17 of 18 run")
        self.assertEqual(SuiteReport("x", full[:1] * 18).overall, "18 of 18 run")
        self.assertNotIn("Overall", format_report(SuiteReport("x", full[:1])))
        self.assertIn("No overall result: 1 of 18 run", format_report(SuiteReport("x", full[:1])))
        self.assertIn("NO OVERALL RESULT", format_comparison([SuiteReport("x", full[:1])]))

    def test_report_lists_what_was_not_checked(self):
        text = format_report(report_with(PASS, COULD_NOT_CHECK))
        self.assertIn("Overall: COULDN'T CHECK (17 passed, 0 failed, 1 couldn't check)", text)
        self.assertIn(f"Not checked, so not passed: {SCENARIOS[1].id}", text)

    def test_each_scenario_runs_in_both_directions(self):
        adapter = make_demo_adapter("careful")
        first_side = []
        create = adapter.create
        adapter.create = lambda side, fields: first_side.append(side) or create(side, fields)
        for scenario in SCENARIOS:
            first_side.clear()
            quiet(run_suite, adapter, [scenario])
            self.assertEqual({"crm", "billing"}, set(first_side), scenario.id)


class DemoSyncTest(unittest.TestCase):
    def results(self, name, basic=False):
        report, _ = quiet(run_suite, make_demo_adapter(name, basic))
        by_status = {PASS: set(), FAIL: set(), COULD_NOT_CHECK: set()}
        for r in report.results:
            by_status[r.status].add(r.id)
        return report, by_status

    def test_careful_passes_all_18(self):
        report, _ = self.results("careful")
        self.assertEqual((report.overall, report.passed), (PASS, 18))

    def test_webhook(self):
        # 2 pass, 1 cannot be checked because it never reads lists. 18 - 2 - 1 = 15 fail.
        report, found = self.results("webhook")
        self.assertEqual(found[PASS], {"different_field_merge", "large_initial_import"})
        self.assertEqual(found[COULD_NOT_CHECK], {"empty_list"})
        self.assertEqual((report.overall, report.failed), (FAIL, 15))

    def test_batch(self):
        # 2 pass, 3 cannot be checked because it never reads notices. 18 - 2 - 3 = 13 fail.
        report, found = self.results("batch")
        self.assertEqual(found[PASS], {"same_field_conflict", "empty_list"})
        self.assertEqual(
            found[COULD_NOT_CHECK], {"duplicate_event", "out_of_order_events", "sync_loop"})
        self.assertEqual((report.overall, report.failed), (FAIL, 13))

    def test_basic_adapter_leaves_11_unchecked(self):
        report, found = self.results("careful", basic=True)
        self.assertEqual(found[PASS], {
            "different_field_merge", "delete_vs_edit", "missing_vs_cleared", "opt_out_wins",
            "opt_out_first_copy", "large_initial_import", "email_normalization"})
        self.assertEqual((report.overall, report.could_not_check), (COULD_NOT_CHECK, 11))


class CarefulSyncTest(unittest.TestCase):
    """Protections that the scenarios do not reach."""

    def setUp(self):
        self.adapter = InMemorySyncAdapter("careful", CarefulSync)
        self.crm, self.billing = self.adapter.systems["crm"], self.adapter.systems["billing"]
        self.sync = self.adapter.sync

    def names(self):
        return [sorted(r["name"] for r in s.list_all()) for s in (self.crm, self.billing)]

    def people(self, total):
        ids = [self.crm.user_create({"email": f"{i}@example.com"}) for i in range(total)]
        self.sync.run_sync()
        return ids

    def test_brake_on_an_empty_list_of_any_size(self):
        for total in (1, 2, 5):
            self.setUp()
            self.people(total)
            self.crm.inject_failure("empty_list")
            self.assertRaises(SyncStopped, self.sync.run_sync)
            self.assertEqual(len(self.billing.list_all()), total)

    def test_brake_on_more_than_three_deletes_at_once(self):
        ids = self.people(10)
        for record_id in ids[:4]:
            self.crm.user_delete(record_id)
        self.assertRaises(SyncStopped, self.sync.run_sync)
        self.assertEqual(len(self.billing.list_all()), 10)

    def test_three_deletes_go_through(self):
        ids = self.people(10)
        for record_id in ids[:3]:
            self.crm.user_delete(record_id)
        self.sync.run_sync()
        self.assertEqual(len(self.billing.list_all()), 7)

    def test_blank_emails_never_link_two_people_even_after_a_timeout(self):
        self.billing.user_create({"name": "Alice", "phone": "1"})
        self.sync.run_sync()
        bob = self.crm.user_create({"name": "Bob", "phone": "2"})
        self.billing.inject_failure("timeout_after_save")
        self.assertRaises(SyncTimeoutError, self.sync.run_sync)
        self.sync.run_sync()
        self.crm.user_update(bob, {"phone": "3"})
        self.sync.run_sync()
        for system in (self.crm, self.billing):
            self.assertEqual({r["phone"] for r in system.list_all() if r["name"] == "Alice"}, {"1"})
        self.assertEqual({"Alice", "Bob"}, set(self.names()[0]) | set(self.names()[1]))

    def test_two_new_people_without_an_email_stay_two_people(self):
        self.crm.user_create({"name": "Alice"})
        self.billing.user_create({"name": "Bob"})
        self.sync.run_sync()
        self.assertEqual(self.names(), [["Alice", "Bob"], ["Alice", "Bob"]])

    def test_people_who_share_an_email_are_left_for_a_person(self):
        for name in ("Ann", "Bob"):
            self.crm.user_create({"email": "family@example.com", "name": name})
        self.billing.user_create({"email": "family@example.com", "name": "Cat"})
        self.sync.run_sync()
        self.assertEqual(self.names(), [["Ann", "Bob"], ["Cat"]])
        self.assertEqual(self.sync.needs_a_person, ["family@example.com"])

    def test_rate_limit_waits_longer_each_time_then_gives_up(self):
        self.crm.user_create({"email": "a@example.com"})
        self.billing.inject_failure("rate_limit", count=2)
        self.sync.run_sync()
        self.assertEqual(self.adapter.waits, [1, 2])
        self.crm.user_create({"email": "b@example.com"})
        self.billing.inject_failure("rate_limit", count=9)
        self.assertRaises(RateLimitError, self.sync.run_sync)
        self.assertEqual(self.adapter.waits, [1, 2, 1, 2, 4])

    def test_merge_keeps_an_opt_out_that_only_the_other_side_knew(self):
        for here, there in ((self.crm, self.billing), (self.billing, self.crm)):
            keep, drop = (here.user_create({"email": f"{here.name}-{n}@example.com"}) for n in "kd")
            self.sync.run_sync()
            copy = there.list_all()[-1]
            self.assertIn("-d@", copy["email"])
            there.user_update(copy["id"], {"opted_out": True})
            here.user_merge(keep, drop)
            self.sync.run_sync()
            for system in (here, there):
                self.assertIs(system.list_all()[-1]["opted_out"], True)

    def test_merge_keeps_an_opt_out_made_just_before_it(self):
        keep, drop, _ = self.people(3)
        self.crm.user_update(drop, {"opted_out": True})
        self.crm.user_merge(keep, drop)
        self.sync.run_sync()
        for system in (self.crm, self.billing):
            self.assertEqual([r["opted_out"] for r in system.list_all()], [True, False])

    def test_merge_and_then_delete_removes_both(self):
        keep, drop, _ = self.people(3)
        self.crm.user_update(drop, {"opted_out": True})
        self.crm.user_merge(keep, drop)
        self.crm.user_delete(keep)
        self.sync.run_sync()
        self.assertEqual([len(s.list_all()) for s in (self.crm, self.billing)], [1, 1])

    def test_merge_into_a_contact_it_never_saw_keeps_the_old_copy(self):
        drop = self.crm.user_create({"email": "d@example.com", "company": "Old Co"})
        self.sync.run_sync()
        copy_id = self.billing.list_all()[0]["id"]
        keep = self.crm.user_create({"email": "k@example.com", "name": "New"})
        self.crm.user_merge(keep, drop)
        self.sync.run_sync()
        rows = self.billing.list_all()
        self.assertEqual([(r["id"], r["email"], r["company"]) for r in rows],
                         [(copy_id, "k@example.com", "Old Co")])


class DemoSystemTest(unittest.TestCase):
    def setUp(self):
        self.system = ContactSystem("crm", prefix="DEMO-CRM")

    def test_pages(self):
        for i in range(175):
            self.system.user_create({"email": f"{i}@example.com"})
        sizes, cursor = [], 0
        while cursor is not None:
            page, cursor = self.system.list_page(cursor)
            sizes.append(len(page))
        self.assertEqual(sizes, [50, 50, 50, 25])  # 175 in pages of 50

    def test_forced_failures_fire_on_time_and_are_counted(self):
        limited = self.system.inject_failure("rate_limit", after=2, count=1)
        self.system.sync_create({})
        self.system.sync_create({})
        self.assertEqual(limited(), 0)
        self.assertRaises(RateLimitError, self.system.sync_create, {})
        crashed = self.system.inject_failure("crash")
        self.assertRaises(SimulatedCrash, self.system.sync_create, {})
        self.assertEqual(len(self.system.list_all()), 2)  # both refused before saving
        timed_out = self.system.inject_failure("timeout_after_save")
        self.assertRaises(SyncTimeoutError, self.system.sync_create, {})
        self.assertEqual(len(self.system.list_all()), 3)  # saved, then timed out
        self.assertEqual((limited(), crashed(), timed_out()), (1, 1, 1))
        self.assertRaises(ValueError, self.system.inject_failure, "typo")

    def test_replayed_notices_count_only_once_read(self):
        self.system.user_create({})
        counter = self.system.replay_events("duplicate")
        self.assertEqual(counter(), 0)
        first, second = self.system.read_events()
        self.assertEqual(first["event_id"], second["event_id"])
        self.assertEqual(counter(), 1)
        self.assertRaises(ValueError, self.system.replay_events, "typo")

    def test_merge_fills_gaps_but_leaves_opt_out_to_the_sync(self):
        keep = self.system.user_create({"name": "Keep"})
        drop = self.system.user_create({"name": "Drop", "company": "Co", "opted_out": True})
        self.system.user_merge(keep, drop)
        row, = self.system.list_all()
        self.assertEqual((row["name"], row["company"], row["opted_out"]), ("Keep", "Co", False))

    def test_time_without_a_zone_is_refused(self):
        self.assertRaises(ValueError, parse_utc, "2026-06-15T10:00:00")


class CommandLineTest(unittest.TestCase):
    def test_exit_codes(self):
        for args, code in (
            ([], 0),
            (["--strict"], 1),
            (["--sync", "careful", "--strict"], 0),
            (["--sync", "webhook", "--strict"], 1),
            (["--sync", "careful", "--basic-adapter", "--strict"], 1),
            (["--sync", "careful", "--scenario", "sync_loop", "--strict"], 1),
        ):
            self.assertEqual(quiet(cli.main, args)[0], code, args)

    def test_one_scenario_never_prints_an_overall_pass(self):
        for args in (["--scenario", "sync_loop"], ["--sync", "careful", "--scenario", "sync_loop"]):
            _, text = quiet(cli.main, args)
            self.assertIn("1 of 18 run", text)
            self.assertNotRegex(text, r"(OVERALL|Overall:?) +PASS")


class RepoTest(unittest.TestCase):
    def test_no_network_imports(self):
        banned = {"urllib", "http", "socket", "ssl", "requests", "httpx", "aiohttp", "subprocess"}
        files = [ROOT / "run.py", *(p for d in ("kit", "demo", "templates")
                                    for p in (ROOT / d).glob("*.py"))]
        self.assertEqual(len(files), 14)  # run.py + 5 in kit + 6 in demo + 2 in templates
        for path in files:
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else (
                    [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
                self.assertFalse({n.split(".")[0] for n in names} & banned, path)

    def test_readme_matches_the_program(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for args in ([], ["--sync", "careful", "--basic-adapter"]):
            _, output = quiet(cli.main, args)
            block = output.strip() if not args else output.strip().splitlines()[-1]
            self.assertTrue(block in readme, f"README output is out of date for {args}")
        for scenario in SCENARIOS:
            self.assertIn(f"`{scenario.id}`", readme)
        self.assertIn(f"The {len(SCENARIOS)} scenarios", readme)
        tests = unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
        for words in (f"**{tests.countTestCases()} automated tests", f"{len(BROKEN)} broken versions"):
            self.assertTrue(words in readme, words)

    def test_careful_sync_is_labelled_demo_only(self):
        self.assertTrue(CarefulSync.__module__ and (ROOT / "demo/sync_careful.py").read_text(
            encoding="utf-8").startswith('"""DEMO ONLY. DON\'T COPY THIS INTO PRODUCTION.'))
        self.assertEqual(list(DEMO_SYNCS), ["careful", "webhook", "batch"])


if __name__ == "__main__":
    unittest.main()
