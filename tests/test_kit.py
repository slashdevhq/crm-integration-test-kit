"""Tests for the test kit runner, verdict rules, COULDN'T CHECK logic and all 15 scenarios.

Every scenario is verified to PASS on a careful sync AND to FAIL when the
matching guard is intentionally broken. Expected counts are computed by hand.
"""
import io
import unittest
from contextlib import redirect_stdout
from typing import Any

import run as cli
from demo.adapters import BasicCapabilitiesAdapter, InMemorySyncAdapter, make_demo_adapter
from demo.sync_careful import CarefulSync
from demo.systems import ContactSystem, SYNC_FIELDS
from kit.adapter import SyncAdapter, SyncStats, validate_side
from kit.runner import (
    COULD_NOT_CHECK,
    FAIL,
    PASS,
    ScenarioResult,
    SuiteReport,
    format_comparison,
    format_report,
    run_scenario,
    run_suite,
)
from kit.scenarios import SCENARIOS

SCENARIO_BY_ID = {s.id: s for s in SCENARIOS}


class VerdictRulesTest(unittest.TestCase):
    """Verify overall verdict never says PASS when anything failed or was skipped."""

    def test_empty_results_is_could_not_check(self) -> None:
        # 0 passed, 0 failed, 0 couldn't check -> cannot claim PASS.
        report = SuiteReport("empty", ())
        self.assertEqual(report.passed, 0)
        self.assertEqual(report.failed, 0)
        self.assertEqual(report.could_not_check, 0)
        self.assertEqual(report.overall, COULD_NOT_CHECK)

    def test_all_pass_is_pass(self) -> None:
        # 2 passed + 0 failed + 0 couldn't check = 2 -> PASS.
        results = (
            ScenarioResult("s1", "One", PASS, "exp", "ok"),
            ScenarioResult("s2", "Two", PASS, "exp", "ok"),
        )
        report = SuiteReport("good", results)
        self.assertEqual(report.passed, 2)
        self.assertEqual(report.failed, 0)
        self.assertEqual(report.could_not_check, 0)
        self.assertEqual(report.overall, PASS)

    def test_any_could_not_check_prevents_pass(self) -> None:
        # 2 passed + 0 failed + 1 couldn't check = 3 -> COULDN'T CHECK (never PASS).
        results = (
            ScenarioResult("s1", "One", PASS, "exp", "ok"),
            ScenarioResult("s2", "Two", PASS, "exp", "ok"),
            ScenarioResult("s3", "Three", COULD_NOT_CHECK, "exp", "Could not check: no clock"),
        )
        report = SuiteReport("partial", results)
        self.assertEqual(report.passed, 2)
        self.assertEqual(report.failed, 0)
        self.assertEqual(report.could_not_check, 1)
        self.assertEqual(report.overall, COULD_NOT_CHECK)
        rendered = format_report(report)
        self.assertIn("Overall: COULDN'T CHECK", rendered)
        self.assertIn("Could not check (overall cannot be PASS):", rendered)
        self.assertIn("s3", rendered)

    def test_fail_beats_could_not_check(self) -> None:
        # 1 passed + 1 failed + 1 couldn't check = 3 -> FAIL.
        results = (
            ScenarioResult("s1", "One", PASS, "exp", "ok"),
            ScenarioResult("s2", "Two", FAIL, "exp", "wrong"),
            ScenarioResult("s3", "Three", COULD_NOT_CHECK, "exp", "skipped"),
        )
        report = SuiteReport("mixed", results)
        self.assertEqual(report.passed, 1)
        self.assertEqual(report.failed, 1)
        self.assertEqual(report.could_not_check, 1)
        self.assertEqual(report.overall, FAIL)


class BasicAdapterCapabilitiesTest(unittest.TestCase):
    """Verify an adapter without time/merge/event/fault controls gets COULDN'T CHECK."""

    def test_basic_adapter_runs_6_and_skips_9(self) -> None:
        # Hand-counted across the 15 scenarios:
        # 6 scenarios run with CRUD + run_sync alone:
        #   different_field_merge, delete_vs_edit, missing_vs_cleared,
        #   opt_out_wins, large_initial_import, email_normalization
        # 9 scenarios require optional controls (clock, merge, replay, or fault injection):
        #   duplicate_event, out_of_order_events, same_field_conflict, sync_loop,
        #   timeout_after_save, contact_merge, timezone_and_clock_skew,
        #   rate_limit_mid_batch, crash_and_retry
        # Sum: 6 + 9 = 15.
        adapter = make_demo_adapter("careful", basic=True)
        report = run_suite(adapter)

        expected_pass = {
            "different_field_merge",
            "delete_vs_edit",
            "missing_vs_cleared",
            "opt_out_wins",
            "large_initial_import",
            "email_normalization",
        }
        expected_skipped = {
            "duplicate_event",
            "out_of_order_events",
            "same_field_conflict",
            "sync_loop",
            "timeout_after_save",
            "contact_merge",
            "timezone_and_clock_skew",
            "rate_limit_mid_batch",
            "crash_and_retry",
        }
        actual_pass = {r.id for r in report.results if r.status == PASS}
        actual_skipped = {r.id for r in report.results if r.status == COULD_NOT_CHECK}

        self.assertEqual(len(SCENARIOS), 15)
        self.assertEqual(report.passed, 6)
        self.assertEqual(report.failed, 0)
        self.assertEqual(report.could_not_check, 9)
        self.assertEqual(actual_pass, expected_pass)
        self.assertEqual(actual_skipped, expected_skipped)
        self.assertEqual(report.overall, COULD_NOT_CHECK)

    def test_sync_loop_reports_could_not_check_without_write_counts(self) -> None:
        inner = InMemorySyncAdapter("careful", CarefulSync)

        class NoStatsAdapter(SyncAdapter):
            name = "no-stats"

            def reset(self) -> None:
                inner.reset()

            def create(self, side: str, fields: dict[str, Any]) -> str:
                return inner.create(side, fields)

            def update(self, side: str, record_id: str, fields: dict[str, Any]) -> None:
                inner.update(side, record_id, fields)

            def delete(self, side: str, record_id: str) -> None:
                inner.delete(side, record_id)

            def list_records(self, side: str) -> list[dict[str, Any]]:
                return inner.list_records(side)

            def replay_events(self, side: str, mode: str) -> None:
                inner.replay_events(side, mode)

            def run_sync(self) -> SyncStats:
                inner.run_sync()
                return SyncStats(writes_to_crm=None, writes_to_billing=None)

        result = run_scenario(NoStatsAdapter(), SCENARIO_BY_ID["sync_loop"])
        self.assertEqual(result.status, COULD_NOT_CHECK)
        self.assertIn("write counts", result.found)


class ScenarioMutationDetectionTest(unittest.TestCase):
    """Break one guard at a time on CarefulSync and confirm the exact scenario catches it."""

    def _run_broken(self, sync_cls: type[Any], scenario_id: str) -> ScenarioResult:
        adapter = InMemorySyncAdapter("broken", sync_cls)
        return run_scenario(adapter, SCENARIO_BY_ID[scenario_id])

    def test_duplicate_event_catches_missing_dedup(self) -> None:
        class NoDedup(CarefulSync):
            def _process_events(self) -> None:
                for event in self.crm.drain_events():
                    if event["kind"] == "create":
                        self.billing.sync_create(event["fields"])

        res = self._run_broken(NoDedup, "duplicate_event")
        self.assertEqual(res.status, FAIL)

    def test_out_of_order_catches_blind_event_apply(self) -> None:
        class BlindOrder(CarefulSync):
            def run_sync(self) -> None:
                events = self.crm.drain_events()
                if not self.links:
                    super().run_sync()
                    return
                for event in events:
                    if event["kind"] == "update":
                        link = self._find_link("crm", event["record_id"])
                        if link:
                            self.billing.sync_update(link.billing_id, event["fields"])

        res = self._run_broken(BlindOrder, "out_of_order_events")
        self.assertEqual(res.status, FAIL)

    def test_same_field_conflict_catches_crm_always_wins(self) -> None:
        class CrmAlwaysWins(CarefulSync):
            def _reconcile_linked(self, crm_by_id, bill_by_id) -> None:
                for link in self.links:
                    c = crm_by_id[link.crm_id]
                    b = bill_by_id[link.billing_id]
                    if c["phone"] != b["phone"]:
                        self.billing.sync_update(link.billing_id, {"phone": c["phone"]})
                        link.base["phone"] = c["phone"]

        res = self._run_broken(CrmAlwaysWins, "same_field_conflict")
        self.assertEqual(res.status, FAIL)

    def test_different_field_merge_catches_whole_record_overwrite(self) -> None:
        class WholeRecordLWW(CarefulSync):
            def _reconcile_linked(self, crm_by_id, bill_by_id) -> None:
                for link in self.links:
                    c = crm_by_id[link.crm_id]
                    b = bill_by_id[link.billing_id]
                    # Billing is newer in this scenario; copying whole record wipes CRM company.
                    self.crm.sync_update(link.crm_id, {f: b[f] for f in SYNC_FIELDS})

        res = self._run_broken(WholeRecordLWW, "different_field_merge")
        self.assertEqual(res.status, FAIL)

    def test_sync_loop_catches_missing_echo_guard(self) -> None:
        class EchoesBack(CarefulSync):
            def _process_events(self) -> None:
                for event in self.billing.drain_events():
                    if event.get("actor") == "sync":
                        link = self._find_link("billing", event["record_id"])
                        if link:
                            self.crm.sync_update(link.crm_id, event["fields"])
                super()._process_events()

        res = self._run_broken(EchoesBack, "sync_loop")
        self.assertEqual(res.status, FAIL)

    def test_timeout_after_save_catches_blind_retry(self) -> None:
        class BlindCreate(CarefulSync):
            def run_sync(self) -> None:
                linked = {link.crm_id for link in self.links}
                for c in self._fetch_all(self.crm):
                    if c["id"] not in linked:
                        # Calls create directly without checking if email already exists.
                        bid = self.billing.sync_create({f: c[f] for f in SYNC_FIELDS})
                        linked.add(c["id"])
                        created = self.billing.get(bid)
                        assert created is not None
                        self._link_existing_pair(c, created)

        res = self._run_broken(BlindCreate, "timeout_after_save")
        self.assertEqual(res.status, FAIL)

    def test_delete_vs_edit_catches_resurrection(self) -> None:
        class ResurrectDeleted(CarefulSync):
            def _process_events(self) -> None:
                self.crm.drain_events()
                self.billing.drain_events()

            def _reconcile_linked(self, crm_by_id, bill_by_id) -> None:
                for link in list(self.links):
                    if link.crm_id not in crm_by_id and link.billing_id in bill_by_id:
                        b = bill_by_id[link.billing_id]
                        self.crm.sync_create({f: b[f] for f in SYNC_FIELDS})

        res = self._run_broken(ResurrectDeleted, "delete_vs_edit")
        self.assertEqual(res.status, FAIL)

    def test_contact_merge_catches_ignored_merge(self) -> None:
        class IgnoreMerge(CarefulSync):
            def _handle_merge_event(self, side, keep_id, drop_id, other_sys) -> None:
                pass

            def _reconcile_linked(self, crm_by_id, bill_by_id) -> None:
                # Ignore missing dropped side so billing keeps its orphan.
                kept = {k: v for k, v in bill_by_id.items()}
                for link in list(self.links):
                    if link.crm_id not in crm_by_id:
                        self._remove_link(link)
                super()._reconcile_linked(crm_by_id, kept)

        res = self._run_broken(IgnoreMerge, "contact_merge")
        self.assertEqual(res.status, FAIL)

    def test_missing_vs_cleared_catches_skipping_empty_strings(self) -> None:
        class SkipBlanks(CarefulSync):
            def _reconcile_linked(self, crm_by_id, bill_by_id) -> None:
                for link in self.links:
                    c, b = crm_by_id[link.crm_id], bill_by_id[link.billing_id]
                    patch = {f: b[f] for f in SYNC_FIELDS if b[f] != "" and b[f] != c[f]}
                    if patch:
                        self.crm.sync_update(link.crm_id, patch)

        res = self._run_broken(SkipBlanks, "missing_vs_cleared")
        self.assertEqual(res.status, FAIL)

    def test_timezone_and_clock_skew_catches_raw_string_compare(self) -> None:
        class RawStringTime(CarefulSync):
            def _reconcile_linked(self, crm_by_id, bill_by_id) -> None:
                for link in self.links:
                    c, b = crm_by_id[link.crm_id], bill_by_id[link.billing_id]
                    if c["phone"] != b["phone"]:
                        # Bug: compares ISO strings alphabetically ("10:05..." < "14:01...").
                        if c["updated_at"] >= b["updated_at"]:
                            self.billing.sync_update(link.billing_id, {"phone": c["phone"]})
                        else:
                            self.crm.sync_update(link.crm_id, {"phone": b["phone"]})

        res = self._run_broken(RawStringTime, "timezone_and_clock_skew")
        self.assertEqual(res.status, FAIL)

    def test_opt_out_wins_catches_lww_clearing_opt_out(self) -> None:
        class NoOptOutLatch(CarefulSync):
            def _reconcile_linked(self, crm_by_id, bill_by_id) -> None:
                for link in self.links:
                    c, b = crm_by_id[link.crm_id], bill_by_id[link.billing_id]
                    # Overwrites opted_out with newer side's False.
                    if b["updated_at"] > c["updated_at"]:
                        self.crm.sync_update(
                            link.crm_id, {"opted_out": b["opted_out"], "name": b["name"]}
                        )
                    elif c["updated_at"] > b["updated_at"]:
                        self.billing.sync_update(
                            link.billing_id, {"opted_out": c["opted_out"], "company": c["company"]}
                        )

        res = self._run_broken(NoOptOutLatch, "opt_out_wins")
        self.assertEqual(res.status, FAIL)

    def test_large_initial_import_catches_missing_pagination(self) -> None:
        class PageOneOnly(CarefulSync):
            def _fetch_all(self, system: ContactSystem) -> list[dict[str, Any]]:
                page, _ = system.list_page(cursor=0)
                return page

        res = self._run_broken(PageOneOnly, "large_initial_import")
        self.assertEqual(res.status, FAIL)

    def test_rate_limit_catches_dropping_429(self) -> None:
        class Drop429(CarefulSync):
            def reset(self) -> None:
                super().reset()
                self.attempted: set[str] = set()

            def run_sync(self) -> None:
                for c in self._fetch_all(self.crm):
                    if c["id"] in self.attempted:
                        continue
                    self.attempted.add(c["id"])
                    try:
                        self.billing.sync_create({f: c[f] for f in SYNC_FIELDS})
                    except Exception:
                        continue

        res = self._run_broken(Drop429, "rate_limit_mid_batch")
        self.assertEqual(res.status, FAIL)

    def test_crash_and_retry_catches_uncheckpointed_duplicates(self) -> None:
        class EndOfBatchOnly(CarefulSync):
            def run_sync(self) -> None:
                created = []
                for c in self._fetch_all(self.crm):
                    if not self._find_link("crm", c["id"]):
                        bid = self.billing.sync_create({f: c[f] for f in SYNC_FIELDS})
                        created.append((c, bid))
                for c, bid in created:
                    rec = self.billing.get(bid)
                    assert rec is not None
                    self._link_existing_pair(c, rec)

        res = self._run_broken(EndOfBatchOnly, "crash_and_retry")
        self.assertEqual(res.status, FAIL)

    def test_email_normalization_catches_raw_email_match(self) -> None:
        class RawEmailMatch(CarefulSync):
            def run_sync(self) -> None:
                bill_emails = {r["email"] for r in self._fetch_all(self.billing)}
                crm_emails = {r["email"] for r in self._fetch_all(self.crm)}
                for c in self._fetch_all(self.crm):
                    if c["email"] not in bill_emails:
                        self.billing.sync_create({f: c[f] for f in SYNC_FIELDS})
                for b in self._fetch_all(self.billing):
                    if b["email"] not in crm_emails:
                        self.crm.sync_create({f: b[f] for f in SYNC_FIELDS})

        res = self._run_broken(RawEmailMatch, "email_normalization")
        self.assertEqual(res.status, FAIL)


class DefensiveAndCliTest(unittest.TestCase):
    """Check defensive input validation, crash isolation and CLI exit codes."""

    def test_invalid_side_rejected(self) -> None:
        with self.assertRaises(ValueError):
            validate_side("erp")

    def test_unhandled_sync_crash_becomes_fail_not_abort(self) -> None:
        class CrashingAdapter(BasicCapabilitiesAdapter):
            def run_sync(self) -> SyncStats:
                raise RuntimeError("unexpected database error")

        adapter = CrashingAdapter(InMemorySyncAdapter("crasher", CarefulSync))
        res = run_scenario(adapter, SCENARIO_BY_ID["different_field_merge"])
        self.assertEqual(res.status, FAIL)
        self.assertIn("RuntimeError", res.found)

    def test_cli_exit_codes(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(cli.main([]), 0)
            self.assertEqual(cli.main(["--sync", "careful", "--strict"]), 0)
            self.assertEqual(cli.main(["--sync", "webhook", "--strict"]), 1)
            self.assertEqual(
                cli.main(["--sync", "careful", "--basic-adapter", "--strict"]), 1
            )
        output = buf.getvalue()
        self.assertIn("OVERALL", output)
        self.assertIn("COULDN'T CHECK", output)

    def test_format_comparison_shows_overall_and_scores(self) -> None:
        reports = [run_suite(make_demo_adapter(n)) for n in ("careful", "webhook", "batch")]
        table = format_comparison(reports)
        self.assertIn("careful", table)
        self.assertIn("webhook", table)
        self.assertIn("batch", table)
        self.assertIn("15/0/0", table)
        self.assertIn("2/13/0", table)
        self.assertIn("4/11/0", table)


if __name__ == "__main__":
    unittest.main()
