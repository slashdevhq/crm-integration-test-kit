"""The kit must not touch accounts or contacts that are not its own, and must not blame
the sync for a problem in the adapter. These tests act as a careless adapter author."""
import itertools
import unittest

from demo.adapters import InMemorySyncAdapter
from demo.sync_careful import CarefulSync
from kit.adapter import (
    NotSupported,
    RateLimitError,
    SimulatedCrash,
    SyncAdapter,
    SyncStats,
    SyncTimeoutError,
)
from kit.runner import COULD_NOT_CHECK, FAIL, PASS, run_suite
from kit.safety import SWITCH, SafeAdapter, SafetyStop, kit_email
from kit.scenarios import SCENARIOS
from templates.my_adapter import MySyncAdapter
from tests.test_broken_syncs import BROKEN
from tests.helpers import BY_ID, break_careful, quiet, run_one

REAL = {"email": "real.person@customer.example", "name": "REAL"}


class Recording(InMemorySyncAdapter):
    """Notes every change the kit asks for."""

    def __init__(self):
        super().__init__("recording", CarefulSync)
        self.changes = []

    def create(self, side, fields):
        self.changes.append("create")
        return super().create(side, fields)

    def delete(self, side, record_id):
        self.changes.append("delete")
        super().delete(side, record_id)

    def real_people(self):
        return sum(r["name"] == "REAL" for s in ("crm", "billing") for r in self.list_records(s))


class BeforeTheFirstWriteTest(unittest.TestCase):
    def refused(self, adapter):
        with self.assertRaises(SafetyStop) as stop:
            quiet(run_suite, adapter)
        return str(stop.exception)

    def test_not_confirmed_is_refused_even_with_its_own_init(self):
        for value in (False, None, "yes", 1):
            adapter = Recording()  # has its own __init__
            setattr(adapter, SWITCH, value)
            self.assertIn("Nothing was changed", self.refused(adapter))
            self.assertEqual(adapter.changes, [])

    def test_confirmation_is_off_by_default(self):
        self.assertIs(getattr(SyncAdapter, SWITCH), False)
        self.assertIs(getattr(MySyncAdapter, SWITCH), False)
        self.refused(MySyncAdapter())

    def test_one_real_contact_on_either_side_is_refused_and_survives(self):
        for side in ("crm", "billing"):
            adapter = Recording()
            adapter.systems[side].user_create(REAL)
            self.assertIn(f"{side} holds 1 contact(s)", self.refused(adapter))
            self.assertEqual((adapter.changes, adapter.real_people()), ([], 1))

    def test_an_address_that_only_looks_like_ours_is_refused(self):
        for email in ("x" + kit_email("a"), kit_email("a") + ".au", "crm-sync-kit.a@example.org",
                      "crm-sync-kit.a@examplescom", "demo@example.com", "", None):
            adapter = Recording()
            adapter.systems["crm"].user_create({"email": email})
            self.assertIn("crm holds 1", self.refused(adapter))
            self.assertEqual(adapter.changes, [])

    def test_an_account_it_cannot_read_or_name_is_refused(self):
        for change in (
            {"list_records": lambda side: 1 / 0},
            {"list_records": lambda side: None},
            {"list_records": lambda side: [{"id": 1, "email": kit_email("a")}]},
            {"describe_account": lambda side: ""},
            {"describe_account": lambda side: 1 / 0},
        ):
            adapter = Recording()
            vars(adapter).update(change)
            self.refused(adapter)
            self.assertEqual(adapter.changes, [])

    def test_both_accounts_are_shown_before_the_first_write(self):
        adapter = Recording()
        seen = []
        adapter.describe_account = lambda side: seen.append(list(adapter.changes)) or f"acct {side}"
        _, printed = quiet(run_suite, adapter, [BY_ID["different_field_merge"]])
        self.assertIn("crm = acct crm (0 contacts)", printed)
        self.assertIn("billing = acct billing (0 contacts)", printed)
        self.assertEqual(seen, [[], []])


    def test_a_scenario_cannot_be_run_around_the_account_check(self):
        for adapter in (Recording(), MySyncAdapter()):
            t = SafeAdapter(adapter)
            for scenario in SCENARIOS:
                with self.assertRaises(SafetyStop):
                    scenario.fn(t, "crm", "crm", "billing")
            for call in (lambda: t.create("crm", {"email": kit_email("a")}),
                         lambda: t.delete("crm", "1"), t.run_sync):
                self.assertRaises(SafetyStop, call)
        self.assertEqual(Recording().changes, [])

    def test_a_refused_account_stays_closed(self):
        adapter = Recording()
        adapter.systems["crm"].user_create(REAL)
        t = SafeAdapter(adapter)
        for call in (t.open, lambda: t.create("crm", {"email": kit_email("a")})):
            with self.assertRaises(SafetyStop):
                quiet(call)
        self.assertEqual(adapter.changes, [])

    def test_a_scenario_cannot_use_an_address_outside_the_kit(self):
        adapter = Recording()
        t = SafeAdapter(adapter)
        quiet(t.open)
        self.assertRaises(ValueError, t.create, "crm", REAL)
        self.assertEqual(adapter.changes, [])


class CleaningUpTest(unittest.TestCase):
    def left(self, adapter):
        return [len(adapter.list_records(side)) for side in ("crm", "billing")]

    def test_everything_the_kit_and_the_sync_made_is_gone_afterwards(self):
        adapter = Recording()
        report, printed = quiet(run_suite, adapter)
        self.assertEqual(report.overall, PASS)
        self.assertEqual(self.left(adapter), [0, 0])
        self.assertTrue(printed.endswith("recording: after clean-up, 0 contact(s) left in crm.\n"
                                         "recording: after clean-up, 0 contact(s) left in billing.\n"))

    def test_contacts_left_by_an_earlier_run_are_recognised(self):
        adapter = Recording()
        adapter.systems["billing"].user_create({"email": " " + kit_email("old").upper()})
        report, _ = quiet(run_suite, adapter)
        self.assertEqual((report.overall, self.left(adapter)), (PASS, [0, 0]))

    def test_deleting_something_already_gone_is_fine(self):
        class GoneAlready(Recording):
            def delete(self, side, record_id):
                super().delete(side, record_id)
                raise RuntimeError("404 not found")

        adapter = GoneAlready()
        report, printed = quiet(run_suite, adapter, [BY_ID["different_field_merge"]])
        self.assertEqual((report.passed, self.left(adapter)), (1, [0, 0]))
        self.assertNotIn("Problem", printed)

    def test_a_delete_that_does_not_delete_is_reported_by_name(self):
        adapter = Recording()
        asked = []
        adapter.delete = lambda side, record_id: asked.append(record_id)
        report, printed = quiet(run_suite, adapter, [BY_ID["different_field_merge"]])
        self.assertLess(len(asked), 10)  # it does not keep trying
        self.assertIn("after clean-up, 1 contact(s) left in crm. Problem: a test contact could not "
                      "be deleted", printed)
        self.assertIn("delete test contacts by hand", printed)
        self.assertEqual(report.passed, 0)
        self.assertIn("could not be deleted", report.results[-1].found)

    def test_a_background_sync_that_keeps_adding_contacts_does_not_hang_it(self):
        class StillRunning(Recording):
            def delete(self, side, record_id):
                super().delete(side, record_id)
                self.systems[side].user_create({"email": kit_email("again")})

        adapter = StillRunning()
        adapter.systems["crm"].user_create({"email": kit_email("a")})
        report, printed = quiet(run_suite, adapter, [BY_ID["sync_loop"]])
        self.assertEqual(report.passed, 0)
        self.assertIn("keeps adding them back", report.results[0].found)
        self.assertIn("1 contact(s) left in crm. Problem", printed)

    def test_a_list_cut_off_after_one_page_is_still_emptied(self):
        adapter = Recording()
        adapter.list_records = lambda side: adapter.systems[side].list_all()[:50]
        report, printed = quiet(run_suite, adapter, [BY_ID["large_initial_import"]])
        self.assertEqual(report.passed, 0)
        self.assertEqual(adapter.systems["crm"].list_all(), [])
        self.assertIn("list_records() does not show every contact", printed)

    def test_a_list_that_hides_contacts_stops_the_run_and_is_reported(self):
        adapter = Recording()
        adapter.list_records = lambda side: []
        report, printed = quiet(run_suite, adapter)
        self.assertEqual((report.passed, adapter.changes), (0, ["create"]))
        self.assertIn("cannot see what is in these accounts", report.results[-1].found)
        self.assertIn("0 contact(s) left in crm. list_records() does not show every", printed)

    def test_an_account_that_cannot_be_read_at_the_end_is_reported(self):
        class GoesOffline(Recording):
            def run_sync(self):
                self.list_records = lambda side: 1 / 0
                return super().run_sync()

        _, printed = quiet(run_suite, GoesOffline(), [BY_ID["different_field_merge"]])
        self.assertIn("an unknown number of contact(s) left in billing. Problem", printed)

    def test_a_real_contact_added_during_the_run_stops_it_and_survives(self):
        class SomebodyElse(Recording):
            def run_sync(self):
                if not self.real_people():
                    self.systems["crm"].user_create(REAL)
                return super().run_sync()

        adapter = SomebodyElse()
        report, _ = quiet(run_suite, adapter)
        self.assertEqual(adapter.real_people(), 2)  # the sync copied it to billing
        self.assertEqual(self.left(adapter), [1, 1])
        self.assertEqual(report.passed, 0)
        self.assertIn("Stopped for safety", report.results[-1].found)

    def test_a_kit_contact_that_was_given_a_real_address_is_never_deleted(self):
        class Reused(Recording):
            def run_sync(self):
                first = self.list_records("crm")[0]["id"]
                self.systems["crm"].user_update(first, REAL)
                return super().run_sync()

        adapter = Reused()
        report, _ = quiet(run_suite, adapter)
        self.assertEqual((report.passed, adapter.real_people()), (0, 2))

    def test_stopping_with_ctrl_c_still_cleans_up(self):
        class Interrupted(Recording):
            def run_sync(self):
                raise KeyboardInterrupt

        adapter = Interrupted()
        with self.assertRaises(KeyboardInterrupt):
            quiet(run_suite, adapter)
        self.assertEqual(self.left(adapter), [0, 0])

    def test_a_sync_that_loses_the_email_fails_and_its_copy_is_left_alone(self):
        sync = break_careful(("        # If this times out", "        values['email'] = ''\n"
                                                               "        # If this times out"))
        adapter = InMemorySyncAdapter("loses-email", sync)
        report, printed = quiet(run_suite, adapter, [BY_ID["different_field_merge"]])
        self.assertEqual(report.results[0].status, FAIL)
        self.assertEqual(self.left(adapter), [0, 1])
        self.assertIn("1 contact(s) left in billing. Open this account", printed)

    def test_a_contact_the_kit_made_is_left_alone_once_its_email_is_blank(self):
        class Blanked(Recording):
            def run_sync(self):
                self.systems["crm"].user_update(self.list_records("crm")[0]["id"], {"email": ""})
                return super().run_sync()

        adapter = Blanked()
        report, printed = quiet(run_suite, adapter)
        self.assertEqual((report.passed, self.left(adapter)[0]), (0, 1))
        self.assertIn("1 contact(s) left in crm. Open this account", printed)

    def test_an_extra_copy_under_another_email_cannot_pass(self):
        sync = break_careful(("        self._link_or_copy_new(records)\n",
                              "        self._link_or_copy_new(records)\n"
                              "        self.systems['billing'].sync_create({'email': 'x@y.example'})"
                              "\n"))
        result = run_one(InMemorySyncAdapter("extra", sync), "different_field_merge")
        self.assertEqual(result.status, FAIL)
        self.assertIn("without a kit test email", result.found)


def with_changes(**methods):
    return type("Changed", (InMemorySyncAdapter,), methods)("changed", CarefulSync)


class ProofTest(unittest.TestCase):
    """A control that quietly does nothing must never end in a PASS."""

    def assert_not_checked(self, adapter, scenario_ids, words="no proof"):
        for scenario_id in scenario_ids:
            with self.subTest(scenario_id):
                result = run_one(adapter, scenario_id)
                self.assertEqual(result.status, COULD_NOT_CHECK, result.found)
                self.assertIn(words, result.found)

    def test_forced_failures_that_never_fire(self):
        for nothing in (None, 0, 3, lambda: 0, lambda: None):
            adapter = with_changes(inject_failure=lambda *a, **k: nothing)
            self.assert_not_checked(
                adapter, ["timeout_after_save", "rate_limit_mid_batch", "crash_and_retry",
                          "empty_list"])

    def test_a_counter_that_crashes_does_not_stop_the_run(self):
        adapter = with_changes(inject_failure=lambda *a, **k: lambda: 1 / 0)
        self.assert_not_checked(adapter, ["empty_list"], "the counter did not work (ZeroDivision")
        report, _ = quiet(run_suite, adapter)
        self.assertEqual((report.passed, report.could_not_check), (14, 4))

    def test_a_count_that_was_already_there_before_the_sync_ran(self):
        adapter = with_changes(inject_failure=lambda s, side, kind, after=0, count=1: lambda: 9,
                               replay_events=lambda *a: lambda: 9)
        self.assert_not_checked(adapter, [
            "timeout_after_save", "rate_limit_mid_batch", "crash_and_retry", "empty_list",
            "duplicate_event", "out_of_order_events", "sync_loop"])

    def test_the_kit_cannot_use_up_a_forced_failure_itself(self):
        """The adapter and the sync share one fake server: whoever calls next gets the failure."""

        def shared(sync_cls):
            class Shared(InMemorySyncAdapter):
                def list_records(self, side):
                    system = self.systems[side]
                    for kind in ("timeout_after_save", "rate_limit", "crash"):
                        if system._fails_now(kind):
                            raise OSError(kind)
                    return [] if system._fails_now("empty_list") else super().list_records(side)

            return Shared("shared", sync_cls)

        report, _ = quiet(run_suite, shared(CarefulSync))
        # Only "after 4 writes" is spoiled on such a server: lists would count as calls too.
        self.assertEqual(report.failed, 0)
        for name in ("there is no brake on deletes", "a rate-limited edit is dropped",
                     "a delete is noted as done before it is sent"):
            replacements, scenario_id, words = BROKEN[name]
            result = run_one(shared(break_careful(*replacements)), scenario_id)
            self.assertEqual(result.status, FAIL, result.found)
            self.assertIn(words, result.found)
        never_lists = type("NeverLists", (CarefulSync,), {"_copy_deletes": lambda *a: None})
        blind = shared(never_lists)
        for system in blind.systems.values():
            system.list_page = lambda cursor, system=system: (system.list_all(), None)
        result = run_one(blind, "empty_list")
        self.assertEqual(result.status, COULD_NOT_CHECK, result.found)

    def test_a_failure_that_comes_before_anything_is_saved(self):
        def nothing_saved(self, side, kind, after=0, count=1):
            system, fails = self.systems[side], self.systems[side]._fails_now
            counter = system.inject_failure("rate_limit", count=count)

            def fails_early(asked):
                if asked == "rate_limit" and fails("rate_limit"):
                    raise (SyncTimeoutError if kind == "timeout_after_save" else SimulatedCrash)
                return False

            system._fails_now = fails_early
            return counter

        for scenario_id in ("timeout_after_save", "crash_and_retry"):
            self.assert_not_checked(with_changes(inject_failure=nothing_saved), [scenario_id],
                                    "before anything was saved")

    def test_notices_that_never_arrive(self):
        for nothing in (None, lambda: 0):
            adapter = with_changes(replay_events=lambda *a: nothing)
            self.assert_not_checked(
                adapter, ["duplicate_event", "out_of_order_events", "sync_loop"])

    def test_one_notice_cannot_be_out_of_order(self):
        adapter = with_changes(replay_events=lambda *a: itertools.count().__next__)  # 0, then 1
        self.assert_not_checked(adapter, ["out_of_order_events"])

    def test_clocks_that_never_move(self):
        for nothing in (None, 0, 59):
            adapter = with_changes(advance_time=lambda self, seconds: nothing)
            self.assert_not_checked(adapter, ["same_field_conflict", "out_of_order_events"])
        for nothing in (None, "nonsense", "2026-06-15T10:00:00+00:00"):
            adapter = with_changes(set_time=lambda *a: nothing)
            self.assert_not_checked(adapter, ["timezone_and_clock_skew"])

    def test_write_counts_that_stay_at_zero(self):
        def run_sync(self):
            InMemorySyncAdapter.run_sync(self)
            return SyncStats(0, 0)

        self.assert_not_checked(with_changes(run_sync=run_sync), ["sync_loop"], "does not count")

    def test_a_merge_that_does_nothing(self):
        adapter = with_changes(merge=lambda *a: None)
        self.assert_not_checked(adapter, ["contact_merge", "opt_out_merge"], "expected 1")


class WhoseFaultIsItTest(unittest.TestCase):
    def check(self, adapter, scenario_id, status, words):
        result = run_one(adapter, scenario_id)
        self.assertEqual(result.status, status, result.found)
        self.assertIn(words, result.found)

    def test_adapter_mistakes_are_not_blamed_on_the_sync(self):
        base = InMemorySyncAdapter

        def unfinished(*args):
            raise NotImplementedError

        def no_result(self):
            base.run_sync(self)

        def first_page(self, side):
            return base.list_records(self, side)[:50]

        def ignores_blanks(self, side, record_id, fields):
            base.update(self, side, record_id, {k: v for k, v in fields.items() if v != ""})

        def text_opt_out(self, side):
            return [{**r, "opted_out": "no"} for r in base.list_records(self, side)]

        def crashes(self, side, record_id, fields):
            raise KeyError("phone")

        for changes, scenario_id, words in (
            ({"create": unfinished}, "duplicate_event", "create() is not finished"),
            ({"run_sync": unfinished}, "duplicate_event", "run_sync() is not finished"),
            ({"run_sync": no_result}, "duplicate_event", "must return SyncStats"),
            ({"list_records": first_page}, "large_initial_import", "Read every page"),
            ({"create": lambda *a: None}, "duplicate_event", "did not return"),
            ({"create": lambda *a: "ID-1"}, "different_field_merge", "does not show a contact"),
            ({"update": lambda *a: None}, "different_field_merge", "but reads back"),
            ({"update": ignores_blanks}, "missing_vs_cleared", "phone was set to ''"),
            ({"delete": lambda *a: None}, "delete_vs_edit", "still listed on"),
            ({"list_records": text_opt_out}, "duplicate_event", "opted_out as True or False"),
            ({"update": crashes}, "different_field_merge", "update() raised KeyError"),
        ):
            with self.subTest(words):
                self.check(with_changes(**changes), scenario_id, COULD_NOT_CHECK, words)
                self.check(with_changes(**changes), scenario_id, COULD_NOT_CHECK, "Adapter problem")

    def test_real_interruptions_and_untranslated_errors(self):
        def real_timeout(self):
            raise SyncTimeoutError("read timed out")

        def untranslated(self):
            try:
                return InMemorySyncAdapter.run_sync(self)
            except SyncTimeoutError:
                raise OSError("ReadTimeout") from None

        self.check(with_changes(run_sync=real_timeout), "different_field_merge",
                   COULD_NOT_CHECK, "Run it again")
        self.check(with_changes(run_sync=untranslated), "timeout_after_save",
                   COULD_NOT_CHECK, "kit's own error types")

    def test_a_crashing_sync_is_a_fail(self):
        def crash(self):
            raise ValueError("boom")

        self.check(with_changes(run_sync=crash), "different_field_merge", FAIL, "ValueError: boom")

    def test_a_sync_that_gives_up_for_good_is_a_fail(self):
        def limited(self):
            InMemorySyncAdapter.run_sync(self)
            raise RateLimitError("429")

        self.check(with_changes(run_sync=limited), "rate_limit_mid_batch", FAIL, "still stops")


class TemplateTest(unittest.TestCase):
    """Fill in the starter file the way its instructions say, and run it for real."""

    def test_filled_in_template_works_and_needs_no_clean_up_code(self):
        inner = InMemorySyncAdapter("inner", CarefulSync)
        gone_is_an_error = []

        class Filled(MySyncAdapter):
            I_CONFIRMED_BOTH_ACCOUNTS_ARE_EMPTY_TEST_ACCOUNTS = True

            def delete(self, side, record_id):
                if inner.systems[side].get(record_id) is None:
                    gone_is_an_error.append(record_id)
                    raise RuntimeError("404 not found")
                inner.delete(side, record_id)

            def run_sync(self):
                inner.run_sync()
                return SyncStats()

        for method in ("describe_account", "reset_sync_state", "create", "update", "list_records"):
            setattr(Filled, method, staticmethod(getattr(inner, method)))
        report, printed = quiet(run_suite, Filled())
        # 18 scenarios: 7 need only the required methods, 11 need an optional one.
        self.assertEqual((report.passed, report.failed, report.could_not_check), (7, 0, 11))
        self.assertEqual(report.overall, COULD_NOT_CHECK)
        self.assertEqual([len(inner.list_records(s)) for s in ("crm", "billing")], [0, 0])
        self.assertEqual(gone_is_an_error, [])
        self.assertIn("after clean-up, 0 contact(s) left in billing.\n", printed)

    def test_optional_controls_are_not_supported_until_written(self):
        adapter = MySyncAdapter()
        for call in (lambda: adapter.set_time("crm", ""), lambda: adapter.advance_time(1),
                     lambda: adapter.merge("crm", "1", "2"),
                     lambda: adapter.replay_events("crm", "echo"),
                     lambda: adapter.inject_failure("crm", "crash")):
            self.assertRaises(NotSupported, call)
        self.assertEqual(len(SCENARIOS), 18)


if __name__ == "__main__":
    unittest.main()
