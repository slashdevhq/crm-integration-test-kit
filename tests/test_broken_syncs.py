"""Syncs broken on purpose. Each one must FAIL the scenario written for that bug."""
import unittest

from kit.runner import FAIL, PASS
from tests.event_sync import GUARDS, EventSync
from tests.helpers import BY_ID, break_careful, run_sync_class

EDIT_LOOP = "        for link in self.links:\n            crm, billing ="
DELETES = "            for link in gone:\n"
START = "    def run_sync(self) -> None:\n"
COUNT_RUNS = START + "        self.run = getattr(self, 'run', 0) + 1\n"
NEW_PAIR = "            if email and len(crm) == len(billing) == 1:\n"
SHARED = "            elif email and crm and billing:\n"
AGREE = "        ours, theirs = clean(field, crm[field]), clean(field, billing[field])\n"
FINISHED = "        self._link_or_copy_new(records)\n"
RESET = "        self.links: list[Link] = []\n"
DONE = ((RESET, RESET + "        self.done = False\n"),
        (FINISHED, FINISHED + "        self.done = True\n"))
NEW = '                if record["id"] not in linked:\n'
AGREED = ("        agreed = {f: self._agree(f, crm, billing, link.last or None) "
          "for f in SYNC_FIELDS}\n")
SEND_EDIT = '                self._send(self.systems[side].sync_update, record["id"], changes)\n'
SEND_DELETE = "                    self._send(self.systems[other].sync_delete, link.ids[other])\n"
# A copied contact's link names the side it was first created on first.
COPIED = "next(iter(link.ids)) != side"


def skip_missing(side):
    """Quietly ignore contacts that are gone from one side."""
    return (EDIT_LOOP, EDIT_LOOP.replace(
        "            crm, billing =",
        f"            if link.ids['{side}'] not in records['{side}']: continue\n"
        "            crm, billing ="))


def ignore_deletes(side):
    return (DELETES, DELETES.replace("in gone", f"in ([] if side == '{side}' else gone)"))


def ignore_past_page_1(side, seen="[:50]"):
    return (EDIT_LOOP, EDIT_LOOP.replace(
        "            crm, billing =",
        f"            if link.ids['{side}'] not in list(records['{side}']){seen}: continue\n"
        "            crm, billing ="))


def blind_echo(side, other):
    """React to the sync's own writes coming back from one side."""
    return (START, START + (
        f"        for e in self.systems['{side}'].read_events():\n"
        f"            link = self._find('{side}', e['record_id'])\n"
        f"            if e['actor'] == 'sync' and link:\n"
        f"                self.systems['{other}'].sync_update(link.ids['{other}'], e['fields'])\n"))


def one_way(side):
    """Never copy new contacts from one side."""
    return ("                for side in OTHER:\n                    for record in found[side]:",
            f"                for side in OTHER:\n"
            f"                    for record in [] if side == '{side}' else found[side]:")


NO_MATCH = ((NEW_PAIR, "            if False:\n"), (SHARED, "            elif False:\n"))

# What is broken: (how, the scenario that must fail, words its report must contain)
BROKEN = {
    # Opt-outs
    "a later False switches an opt-out off": (
        [('if field == "opted_out":', "if False:")], "opt_out_wins", "sent False later"),
    "the newest opt-out setting wins": (
        [("return ours or theirs  #", "return newest(field, crm, billing)  #")],
        "opt_out_wins", "sent a newer edit"),
    "opt-out is lost when a contact is first copied": (
        [("for f in SYNC_FIELDS}\n        # If", "for f in SYNC_FIELDS}\n"
          "        values['opted_out'] = False\n        # If")],
        "opt_out_first_copy", "very first sync"),
    "opt-out is cleared when two existing contacts are linked": (
        [("return ours or theirs  #", "return bool(last) and (ours or theirs)  #")],
        "opt_out_first_copy", "the very first sync"),
    "opt-out is lost when an opted-out contact is merged away": (
        [("if opted_out and not", "if False and not")], "opt_out_merge", "merging away"),
    "opt-out made on the side a contact was copied to is undone": (
        [(AGREED, AGREED + "        home = next(iter(link.ids))\n        if link.last: agreed"
          "['opted_out'] = (crm if home == 'crm' else billing)['opted_out']\n")],
        "opt_out_wins", "Created in crm, changed in billing"),
    "opt-out only the other side knew is lost in a merge": (
        [(' or (drop_copy and drop_copy["opted_out"])', "")], "opt_out_merge", "merging away"),
    "opt-out is lost when a contact is first copied on a later run": (
        [*DONE, ("for f in SYNC_FIELDS}\n        # If", "for f in SYNC_FIELDS}\n"
                 "        if self.done: values['opted_out'] = False\n        # If")],
        "opt_out_first_copy", "a later sync"),
    "opt-out is lost past contact 50 of the import": (
        [("for f in SYNC_FIELDS}\n        # If", "for f in SYNC_FIELDS}\n"
          "        if len(self.links) >= 50: values['opted_out'] = False\n        # If")],
        "large_initial_import", "After the import"),
    # The side a contact was copied to is treated as less important
    "a contact deleted on the side it was copied to comes back": (
        [(DELETES, DELETES + f"                if {COPIED}:\n"
          "                    new = self._send(self.systems[side].sync_create, link.last)\n"
          "                    link.ids[side] = new\n"
          "                    records[side][new] = self.systems[side].get(new)\n"
          "                    continue\n")],
        "delete_vs_edit", "Created in billing, changed in crm"),
    "an empty list on the copied side means copy everyone again": (
        [("            if gone and (", f"            if gone and all({COPIED} for link in gone):\n"
          "                for link in gone: self.links.remove(link)\n                continue\n"
          "            if gone and (")],
        "empty_list", "Created in crm, changed in billing"),
    # After the first run
    "new contacts are only copied on the first run": (
        [*DONE, (NEW, NEW.replace(":\n", " and not self.done:\n"))],
        "large_initial_import", "new contacts on both sides"),
    "new contacts past page 1 are missed after the first run": (
        [*DONE, (NEW, NEW.replace(":\n", " and not (self.done and "
                                  "list(records[side]).index(record['id']) >= 50):\n"))],
        "large_initial_import", "new contacts on both sides"),
    "contacts are matched by email on the first run only": (
        [*DONE, (NEW_PAIR, NEW_PAIR.replace("if email", "if not self.done and email")),
         (SHARED, "            elif False:\n")],
        "email_normalization", "a later sync"),
    "a new contact saved before a timeout is copied again after the first run": (
        [*DONE, (NEW_PAIR, NEW_PAIR.replace("if email", "if not self.done and email")),
         (SHARED, "            elif False:\n")],
        "timeout_after_save", "After a new contact met a timeout_after_save"),
    "people found on both sides are not linked": (
        [("                self.links.append(link)\n            elif", "            elif")],
        "email_normalization", "emptied a field"),
    # One direction missing
    "new billing contacts never reach the CRM": (
        [one_way("billing")], "duplicate_event", "Starting in billing"),
    "new CRM contacts never reach billing": (
        [one_way("crm")], "duplicate_event", "Starting in crm"),
    "billing deletes never reach the CRM": (
        [ignore_deletes("billing"), skip_missing("billing")], "delete_vs_edit",
        "Starting in billing"),
    "CRM deletes never reach billing": (
        [ignore_deletes("crm"), skip_missing("crm")], "delete_vs_edit", "Starting in crm"),
    "billing contacts past page 1 are ignored after the import": (
        [ignore_past_page_1("billing")], "large_initial_import", "all through the list"),
    "CRM contacts past page 1 are ignored after the import": (
        [ignore_past_page_1("crm")], "large_initial_import", "all through the list"),
    "only the last 50 contacts are looked at after the import": (
        [ignore_past_page_1("crm", "[-50:]")], "large_initial_import", "all through the list"),
    "its own write coming back from the CRM is sent to billing": (
        [blind_echo("crm", "billing")], "sync_loop", "0 write(s) to crm, 1 to billing"),
    "its own write coming back from billing is sent to the CRM": (
        [blind_echo("billing", "crm")], "sync_loop", "1 write(s) to crm, 0 to billing"),
    "contacts in the middle of the list are ignored after the import": (
        [ignore_past_page_1("crm", "[:50] + list(records['crm'])[120:]")],
        "large_initial_import", "all through the list"),
    "one page of 40 in the middle is ignored after the import": (
        [ignore_past_page_1("billing", "[:60] + list(records['billing'])[100:]")],
        "large_initial_import", "all through the list"),
    # Big lists
    "only page 1 is read": (
        [("records += page", "records += page; cursor = None")],
        "large_initial_import", "After the import"),
    "name and phone are dropped after contact 50": (
        [("        values = {", "        if len(self.links) >= 50: record = "
          "{**record, 'name': '', 'phone': ''}\n        values = {")],
        "large_initial_import", "After the import"),
    "a run over unchanged contacts blanks a name": (
        [(START, COUNT_RUNS + "        if self.run == 4: self.systems['billing']"
          ".sync_update(self.links[0].ids['billing'], {'name': ''})\n")],
        "large_initial_import", "one more sync"),
    # Edits
    "the CRM always wins": (
        [("return newest(field, crm, billing)\n\n", "return ours\n\n")],
        "same_field_conflict", "both sides changed the phone"),
    "the newest whole record wins": (
        [(AGREE, AGREE + "        if last: return clean(field, (crm if parse_utc("
          "crm['updated_at']) >= parse_utc(billing['updated_at']) else billing)[field])\n")],
        "different_field_merge", "a different field"),
    "blank values are never sent": (
        [("if clean(f, record[f]) != v}", "if clean(f, record[f]) != v and v != ''}")],
        "missing_vs_cleared", "emptied it"),
    "a field left out is treated as blank": (
        [(AGREE, AGREE + "        if last and field == 'phone' and "
          "crm['name'] != billing['name']: return ''\n")], "missing_vs_cleared", "emptied it"),
    "the newest time wins even when only one side changed": (
        [("if theirs == last[field]:", "if False:"), ("if ours == last[field]:", "if False:")],
        "timezone_and_clock_skew", "slower clock"),
    "times are compared as text, ignoring the time zone": (
        [("return newest(field, crm, billing)\n\n", "return (billing if billing"
          "['field_updated_at'][field] > crm['field_updated_at'][field] else crm)[field]\n\n")],
        "timezone_and_clock_skew", "two time zones"),
    # Failures and retries
    "a retry after a timeout does not look for the saved contact": (
        NO_MATCH, "timeout_after_save", "a timeout and a retry"),
    "a contact saved before a timeout is found but not linked": (
        [(NEW_PAIR, "            if False:\n")], "timeout_after_save", "a later edit"),
    "a rate-limited contact is dropped": (
        [("self.sleep(wait)", "return 'lost'")], "rate_limit_mid_batch", "a rate limit part-way"),
    "a rate-limited edit is dropped": (
        [(SEND_EDIT, "                try: self.systems[side].sync_update(record['id'], changes)\n"
          "                except RateLimitError: pass\n")],
        "rate_limit_mid_batch", "After an edit met a rate_limit"),
    "a rate-limited delete is dropped, so the contact comes back": (
        [(SEND_DELETE, "                    try: self.systems[other].sync_delete(link.ids[other])\n"
          "                    except RateLimitError: pass\n")],
        "rate_limit_mid_batch", "After a delete met a rate_limit"),
    "an edit is noted as done before it is sent": (
        [(AGREED, AGREED + "        link.last, before = agreed, link.last\n"
          "        if before == agreed: return\n")],
        "crash_and_retry", "After an edit met a crash"),
    "a delete is noted as done before it is sent": (
        [(DELETES, DELETES + "                self.links.remove(link)\n"),
         ("                self.links.remove(link)\n\n", "\n")],
        "crash_and_retry", "After a delete met a crash"),
    "a restart after a crash copies everything again": (
        [*NO_MATCH, (START, START + "        kept = list(self.links); self.links = []\n"),
         (FINISHED, FINISHED + "        self.links += kept\n")],
        "crash_and_retry", "a crash and a restart"),
    "emails must match letter for letter": (
        [('email = clean("email", record["email"])', 'email = record["email"]')],
        "email_normalization", "spelled two ways"),
    "there is no brake on deletes": (
        [("if gone and (", "if False and (")], "empty_list", "wrongly answered"),
    "the brake never lets go": (
        [("                raise SyncStopped", "                self.stuck = True\n"
          "                raise SyncStopped"),
         (START, START + "        if getattr(self, 'stuck', False): return\n")],
        "empty_list", "next normal sync"),
    # Merges
    "merges and the deletes they cause are ignored": (
        [("            self._follow_merges(side)\n", ""), ignore_deletes("crm"),
         skip_missing("crm")], "contact_merge", "After the merge"),
    "edits stop after a merge": (
        [(EDIT_LOOP, EDIT_LOOP.replace("            crm, billing =",
          "            if any(s.list_merges() for s in self.systems.values()): continue\n"
          "            crm, billing ="))], "contact_merge", "edit to the merged contact"),
    # Loops
    "an idle run two syncs later still writes": (
        [(FINISHED, FINISHED + "        if self.run == 4: self.systems['crm']"
          ".sync_update(self.links[0].ids['crm'], {})\n"), (START, COUNT_RUNS)],
        "sync_loop", "the run after that"),
    "it counts a write but the edit never arrives": (
        [(START, COUNT_RUNS + "        if self.run == 2: [s.sync_update(self.links[0].ids[n], {})"
          " for n, s in self.systems.items()]\n        if self.run >= 2: "
          "[s.read_events() for s in self.systems.values()]; return\n")],
        "sync_loop", "After its own update came back: "),
}


class BrokenSyncTest(unittest.TestCase):
    def test_each_broken_sync_fails_its_scenario_for_the_right_reason(self):
        for name, (replacements, scenario_id, words) in BROKEN.items():
            with self.subTest(name):
                result = run_sync_class(break_careful(*replacements), scenario_id)
                self.assertEqual(result.status, FAIL, result.found)
                self.assertIn(words, result.found)

    def test_a_sync_that_does_nothing_fails_every_scenario(self):
        idle = type("Idle", (break_careful(),), {"run_sync": lambda self: None})
        for scenario_id in BY_ID:
            with self.subTest(scenario_id):
                result = run_sync_class(idle, scenario_id)
                self.assertEqual(result.status, FAIL)
                if scenario_id in (
                    "out_of_order_events", "same_field_conflict", "different_field_merge",
                    "sync_loop", "delete_vs_edit", "missing_vs_cleared", "opt_out_wins",
                    "timezone_and_clock_skew", "empty_list",
                ):
                    self.assertIn("After the first sync", result.found)
                if scenario_id in ("contact_merge", "opt_out_merge"):
                    self.assertIn("Before the merge", result.found)


    def test_a_sync_that_stops_after_its_first_run_is_not_excused_for_missing_counts(self):
        once = break_careful((START, COUNT_RUNS + "        if self.run > 1: return\n"),
                             (RESET, RESET + "        self.run = 0\n"))
        result = run_sync_class(once, "sync_loop")
        self.assertEqual(result.status, FAIL)
        self.assertIn("After one edit", result.found)


class NoticeDrivenSyncTest(unittest.TestCase):
    CAUGHT_BY = {
        "skip repeats": "duplicate_event",
        "skip own writes": "sync_loop",
        "skip older edits": "out_of_order_events",
        "remember deletes": "delete_vs_edit",
        "keep opt-outs": "opt_out_wins",
    }

    def test_with_all_guards_it_passes(self):
        for scenario_id in self.CAUGHT_BY.values():
            result = run_sync_class(EventSync, scenario_id)
            self.assertEqual(result.status, PASS, result.found)

    def test_leaving_out_any_one_guard_fails(self):
        self.assertEqual(set(self.CAUGHT_BY), set(GUARDS))
        for guard, scenario_id in self.CAUGHT_BY.items():
            with self.subTest(guard):
                broken = type("Broken", (EventSync,), {"without": guard})
                result = run_sync_class(broken, scenario_id)
                self.assertEqual(result.status, FAIL)
                if guard == "skip repeats":
                    self.assertIn("create notice came twice", result.found)

    def test_a_repeat_of_an_edit_is_caught_on_its_own(self):
        class CopiesOnRepeatedEdit(EventSync):
            def handle(self, side, event):
                if event["kind"] == "update" and event["event_id"] in self.seen:
                    self.copy(side, self.contacts[side, event["record_id"]])
                super().handle(side, event)

        result = run_sync_class(CopiesOnRepeatedEdit, "duplicate_event")
        self.assertEqual(result.status, FAIL)
        self.assertIn("edit notice came twice", result.found)

    def test_a_repeat_of_the_first_notice_is_caught_on_its_own(self):
        """Only the very first notice, sent again late, is handled badly."""

        class ForgetsOldNotices(EventSync):
            def run_sync(self):
                self.seen = set(sorted(self.seen)[1:]) if len(self.seen) > 1 else self.seen
                super().run_sync()

        result = run_sync_class(ForgetsOldNotices, "duplicate_event")
        self.assertEqual(result.status, FAIL)
        self.assertIn("came again, late", result.found)


if __name__ == "__main__":
    unittest.main()
