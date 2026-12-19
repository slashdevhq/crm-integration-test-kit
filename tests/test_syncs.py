"""Tests for the in-memory CRM/billing systems, all three stand-in syncs and safety guards.

Expected counts are worked out by hand in comments.
"""
import ast
import unittest
from pathlib import Path

from demo.adapters import InMemorySyncAdapter, make_demo_adapter
from demo.sync_careful import CarefulSync
from demo.systems import ContactSystem
from kit.adapter import RateLimitError, SimulatedCrash, SyncTimeoutError
from kit.runner import FAIL, PASS, run_scenario, run_suite
from kit.scenarios import SCENARIOS

ROOT = Path(__file__).resolve().parent.parent
SCENARIO_BY_ID = {s.id: s for s in SCENARIOS}


class ContactSystemTest(unittest.TestCase):
    """Verify pagination, partial updates, merges and fault injection on ContactSystem."""

    def test_pagination_splits_175_records_into_four_pages(self) -> None:
        # 175 records at 50 per page -> 50 + 50 + 50 + 25 = 175 across 4 pages.
        sys_crm = ContactSystem("crm", prefix="DEMO-CRM", page_size=50)
        for i in range(1, 176):
            sys_crm.user_create({"email": f"demo-{i:03d}@example.com"})

        sizes: list[int] = []
        cursor: int | None = 0
        while cursor is not None:
            page, cursor = sys_crm.list_page(cursor=cursor)
            sizes.append(len(page))

        self.assertEqual(sizes, [50, 50, 50, 25])
        self.assertEqual(sum(sizes), 175)

    def test_partial_update_keeps_omitted_fields_and_clears_blank_fields(self) -> None:
        sys_crm = ContactSystem("crm", prefix="DEMO-CRM")
        rid = sys_crm.user_create(
            {
                "email": "demo@example.com",
                "name": "Demo One",
                "phone": "+1-555-0101",
                "company": "Demo Co",
            }
        )
        sys_crm.user_update(rid, {"name": "Demo Renamed"})
        after_omit = sys_crm.get(rid)
        assert after_omit is not None
        self.assertEqual(after_omit["name"], "Demo Renamed")
        self.assertEqual(after_omit["phone"], "+1-555-0101")

        sys_crm.user_update(rid, {"phone": ""})
        after_clear = sys_crm.get(rid)
        assert after_clear is not None
        self.assertEqual(after_clear["phone"], "")

    def test_merge_fills_missing_fields_and_removes_dropped_record(self) -> None:
        sys_crm = ContactSystem("crm", prefix="DEMO-CRM")
        keep = sys_crm.user_create(
            {"email": "keep@example.com", "name": "Keep", "phone": "+1-555-0101"}
        )
        drop = sys_crm.user_create(
            {
                "email": "drop@example.com",
                "company": "Inherited Co",
                "opted_out": True,
            }
        )
        sys_crm.user_merge(keep, drop)
        self.assertIsNone(sys_crm.get(drop))
        kept = sys_crm.get(keep)
        assert kept is not None
        self.assertEqual(kept["company"], "Inherited Co")
        self.assertTrue(kept["opted_out"])
        self.assertEqual(len(sys_crm.list_all()), 1)

    def test_naive_timestamp_rejected(self) -> None:
        sys_crm = ContactSystem("crm", prefix="DEMO-CRM")
        with self.assertRaises(ValueError):
            sys_crm.set_time("2026-06-15T10:00:00")

    def test_timeout_after_save_persists_record_before_raising(self) -> None:
        sys_bill = ContactSystem("billing", prefix="DEMO-BILL")
        sys_bill.inject_failure("timeout_after_save", after=0, count=1)
        with self.assertRaises(SyncTimeoutError):
            sys_bill.sync_create({"email": "timeout@example.com"})
        # Even though the call raised SyncTimeoutError, the 1 record was saved.
        self.assertEqual(len(sys_bill.list_all()), 1)

    def test_rate_limit_and_crash_fire_after_exact_write_count(self) -> None:
        sys_bill = ContactSystem("billing", prefix="DEMO-BILL")
        sys_bill.inject_failure("rate_limit", after=2, count=1)
        sys_bill.sync_create({"email": "a@example.com"})
        sys_bill.sync_create({"email": "b@example.com"})
        with self.assertRaises(RateLimitError):
            sys_bill.sync_create({"email": "c@example.com"})
        # 2 succeeded before rate limit; 3rd call failed without saving -> 2 saved.
        self.assertEqual(len(sys_bill.list_all()), 2)

        sys_bill.inject_failure("crash", after=1, count=1)
        sys_bill.sync_create({"email": "c@example.com"})
        with self.assertRaises(SimulatedCrash):
            sys_bill.sync_create({"email": "d@example.com"})
        # 2 + 1 = 3 saved before crash.
        self.assertEqual(len(sys_bill.list_all()), 3)


class StandInSyncResultsTest(unittest.TestCase):
    """Verify exact hand-worked outcomes for all three stand-in syncs."""

    def test_careful_sync_passes_all_15_scenarios(self) -> None:
        # 15 passed + 0 failed + 0 couldn't check = 15 -> PASS.
        report = run_suite(make_demo_adapter("careful"))
        self.assertEqual(report.passed, 15)
        self.assertEqual(report.failed, 0)
        self.assertEqual(report.could_not_check, 0)
        self.assertEqual(report.overall, PASS)

    def test_careful_sync_actually_drops_stale_out_of_order_event(self) -> None:
        adapter = InMemorySyncAdapter("careful", CarefulSync)
        res = run_scenario(adapter, SCENARIO_BY_ID["out_of_order_events"])
        self.assertEqual(res.status, PASS)
        # Reversed queue delivers newer (T+120) first, then older (T+60): 1 stale event dropped.
        self.assertEqual(adapter.sync.dropped_stale_events, 1)

    def test_webhook_sync_fails_expected_13_scenarios(self) -> None:
        # Passes 2 (different_field_merge, large_initial_import), fails 13.
        # Sum: 2 + 13 + 0 = 15 -> FAIL.
        report = run_suite(make_demo_adapter("webhook"))
        passed_ids = {r.id for r in report.results if r.status == PASS}
        self.assertEqual(passed_ids, {"different_field_merge", "large_initial_import"})
        self.assertEqual(report.passed, 2)
        self.assertEqual(report.failed, 13)
        self.assertEqual(report.could_not_check, 0)
        self.assertEqual(report.overall, FAIL)

    def test_batch_sync_fails_expected_11_scenarios(self) -> None:
        # Passes 4 (duplicate_event, out_of_order_events, same_field_conflict, sync_loop),
        # fails 11. Sum: 4 + 11 + 0 = 15 -> FAIL.
        report = run_suite(make_demo_adapter("batch"))
        passed_ids = {r.id for r in report.results if r.status == PASS}
        self.assertEqual(
            passed_ids,
            {"duplicate_event", "out_of_order_events", "same_field_conflict", "sync_loop"},
        )
        self.assertEqual(report.passed, 4)
        self.assertEqual(report.failed, 11)
        self.assertEqual(report.could_not_check, 0)
        self.assertEqual(report.overall, FAIL)


class SafetyInvariantsTest(unittest.TestCase):
    """Verify the kit has no network code and the starter template refuses live runs by default."""

    def test_no_network_imports_in_kit_or_demo(self) -> None:
        banned = {"urllib", "http", "socket", "requests", "httpx", "aiohttp"}
        checked = 0
        for folder in (ROOT / "kit", ROOT / "demo"):
            for path in sorted(folder.glob("*.py")):
                checked += 1
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            top = alias.name.split(".")[0]
                            self.assertNotIn(top, banned, f"Found {top} in {path}")
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        top = node.module.split(".")[0]
                        self.assertNotIn(top, banned, f"Found {top} in {path}")
        # kit/ has 4 .py files + demo/ has 6 .py files = 10 files checked.
        self.assertEqual(checked, 10)

    def test_template_refuses_to_run_without_test_account_confirmation(self) -> None:
        from templates.my_adapter import MySyncAdapter

        with self.assertRaises(RuntimeError) as ctx:
            MySyncAdapter()
        self.assertIn("test accounts", str(ctx.exception).lower())


if __name__ == "__main__":
    unittest.main()
