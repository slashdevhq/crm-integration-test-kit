"""The 18 scenarios.

Every function gets `t` (the wrapper in safety.py) and three sides: contacts are created
on `home`, the story then happens on `a`, and `b` is the side opposite `a`. The runner
tries every combination, because a sync may treat a contact's first home differently
from its copy. Scenarios about the first copy only run with home == a.

Nearly every check compares the complete contents of both sides, field by field.
All contacts are made up (example.com and 555-01xx).
"""
from dataclasses import dataclass
from typing import Any, Callable

from .adapter import (
    FIELDS,
    SIDES,
    NotSupported,
    RateLimitError,
    SimulatedCrash,
    SyncStopped,
    SyncTimeoutError,
)
from .safety import Broken, SafeAdapter, clean_email, kit_email

Contact = dict[str, Any]
IMPORT_SIZE = 175
EDIT_EVERY = 12  # so every page of 25 or more has edits from both sides


@dataclass(frozen=True)
class Scenario:
    id: str
    title: str
    expected: str
    fn: Callable[[SafeAdapter, str, str, str], str]
    change_on_copied_side: bool = True


def other(side: str) -> str:
    return "billing" if side == "crm" else "crm"


def contact(label: str, number: int = 1, **fields: Any) -> Contact:
    return {
        "email": kit_email(label),
        "name": f"Demo {label}",
        "phone": f"+1-555-01{number % 100:02d}",
        "company": f"Demo Co {number}",
        "opted_out": False,
        **fields,
    }


def many(label: str, total: int) -> list[Contact]:
    """Made-up contacts that all differ. Every tenth has opted out."""
    return [
        contact(f"{label}-{i:03d}", i, opted_out=i % 10 == 0) for i in range(1, total + 1)
    ]


def later(t: SafeAdapter) -> None:
    """Let a minute pass if the clocks can be moved. These scenarios work without it."""
    try:
        t.advance_time(60)
    except NotSupported:
        pass


def id_of(t: SafeAdapter, side: str, want: Contact) -> str:
    rows = [r for r in t.list_records(side) if clean_email(r["email"]) == want["email"]]
    if len(rows) != 1:
        raise Broken(f"{side} has {len(rows)} copies of one contact, expected 1")
    return rows[0]["id"]


def edit(t: SafeAdapter, side: str, want: Contact, **changes: Any) -> None:
    """Edit a contact on one side, and update what we expect to find everywhere."""
    t.update(side, id_of(t, side, want), changes)
    want.update(changes)


def check(t: SafeAdapter, when: str, *contacts: Contact) -> None:
    """Both sides must hold exactly these contacts, with every field right."""
    problems = []
    for side in SIDES:
        rows = t.list_records(side)
        if len(rows) != len(contacts):
            problems.append(f"{side} has {len(rows)} contact(s), expected {len(contacts)}")
        by_email = {clean_email(r["email"]): r for r in rows}
        for want in contacts:
            row = by_email.get(clean_email(want["email"]))
            if row is None:
                problems.append(f"{side} is missing {want['name']!r}")
                continue
            problems += [
                f"{side} has {field} {row[field]!r} for {want['name']!r}, expected {want[field]!r}"
                for field in FIELDS
                if field != "email" and row[field] != want[field]
            ]
    if problems:
        more = f"; and {len(problems) - 2} more" if len(problems) > 2 else ""
        raise Broken(f"{when}: {'; '.join(problems[:2])}{more}")


FORCED_ERRORS = {
    "timeout_after_save": SyncTimeoutError,
    "rate_limit": RateLimitError,
    "crash": SimulatedCrash,
}


def interrupt(t: SafeAdapter, b: str, kind: str, after: int = 0, count: int = 1) -> None:
    """Force a failure on side b, then let the sync try again until it is through."""
    before = t.list_records(b)
    t.inject_failure(b, kind, after, count)
    for attempt in range(count):
        if t.run_sync(allow=(FORCED_ERRORS[kind],)) is not None:
            break
        should_have_saved = kind == "timeout_after_save" or (kind == "crash" and after)
        if should_have_saved and t.list_records(b) == before:
            raise NotSupported(f"the forced {kind} came before anything was saved on {b}")
    t.run_sync()


def interrupt_later_changes(
    t: SafeAdapter, a: str, b: str, kind: str, people: list[Contact]
) -> None:
    """Contacts are already linked. Interrupt an edit, a delete and a new contact."""
    later(t)
    edit(t, a, people[0], company="Demo Interrupted Co")
    interrupt(t, b, kind)
    check(t, f"After an edit met a {kind}", *people)
    t.delete(a, id_of(t, a, people.pop(1)))
    interrupt(t, b, kind)
    check(t, f"After a delete met a {kind}", *people)
    people.append(contact("newcomer", 60))
    t.create(a, people[-1])
    interrupt(t, b, kind)
    check(t, f"After a new contact met a {kind}", *people)


def duplicate_event(t: SafeAdapter, home: str, a: str, b: str) -> str:
    c = contact("repeat")
    t.create(home, c)
    t.replay_events(home, "duplicate")
    t.run_sync()
    check(t, "After the create notice came twice", c)
    later(t)
    edit(t, a, c, name="Demo repeat, edited")
    t.replay_events(a, "duplicate")
    t.run_sync()
    check(t, "After the edit notice came twice", c)
    t.replay_events(home, "original")
    t.run_sync()
    check(t, "After the first create notice came again, late", c)
    return "1 contact on each side, and the later edit survived"


def out_of_order_events(t: SafeAdapter, home: str, a: str, b: str) -> str:
    c = contact("order")
    t.create(home, c)
    t.run_sync()
    check(t, "After the first sync", c)
    t.advance_time(60)
    edit(t, a, c, phone="+1-555-0111")
    t.advance_time(60)
    edit(t, a, c, phone="+1-555-0122")
    t.replay_events(a, "reverse")
    t.run_sync()
    check(t, "After two edits arrived newest first", c)
    return "Both sides kept the newer phone"


def same_field_conflict(t: SafeAdapter, home: str, a: str, b: str) -> str:
    c = contact("conflict")
    t.create(home, c)
    t.run_sync()
    check(t, "After the first sync", c)
    t.advance_time(60)
    edit(t, a, c, phone="+1-555-0131")
    t.advance_time(60)
    edit(t, b, c, phone="+1-555-0132")
    t.run_sync()
    t.run_sync()
    check(t, "After both sides changed the phone", c)
    return "Both sides agreed on the newer phone"


def different_field_merge(t: SafeAdapter, home: str, a: str, b: str) -> str:
    c = contact("fields")
    t.create(home, c)
    t.run_sync()
    check(t, "After the first sync", c)
    later(t)
    edit(t, a, c, company="Demo New Co")
    later(t)
    edit(t, b, c, phone="+1-555-0144")
    t.run_sync()
    check(t, "After each side changed a different field", c)
    return "Both edits survived on both sides"


def sync_loop(t: SafeAdapter, home: str, a: str, b: str) -> str:
    c = contact("loop")
    t.create(home, c)
    t.run_sync()
    check(t, "After the first sync", c)
    later(t)
    edit(t, a, c, name="Demo loop, edited")
    first = t.run_sync()
    if not getattr(first, f"writes_to_{b}") or getattr(first, f"writes_to_{a}") is None:
        check(t, "After one edit", c)
        raise NotSupported("run_sync() does not count the sync's writes")
    t.replay_events(b, "echo")
    for when in ("its own update came back", "the run after that"):
        stats = t.run_sync()
        writes = (stats.writes_to_crm, stats.writes_to_billing)
        if writes != (0, 0):
            raise Broken(f"After {when}: {writes[0]} write(s) to crm, {writes[1]} to billing")
    check(t, "After its own update came back", c)
    return "0 extra writes"


def timeout_after_save(t: SafeAdapter, home: str, a: str, b: str) -> str:
    people = [contact("timeout")]
    t.create(home, people[0])
    interrupt(t, other(home), "timeout_after_save")
    check(t, "After a timeout and a retry", *people)
    later(t)
    edit(t, a, people[0], name="Demo timeout, edited")
    for c in many("patient", 2):
        people.append(c)
        t.create(home, c)
    t.run_sync()
    check(t, "After a later edit", *people)
    interrupt_later_changes(t, a, b, "timeout_after_save", people)
    return "No copies, and later edits, deletes and new contacts got through timeouts too"


def delete_vs_edit(t: SafeAdapter, home: str, a: str, b: str) -> str:
    edited, plain, stays = contact("deleted", 1), contact("gone", 2), contact("bystander", 3)
    for c in (edited, plain, stays):
        t.create(home, c)
    t.run_sync()
    check(t, "After the first sync", edited, plain, stays)
    later(t)
    t.delete(a, id_of(t, a, edited))
    t.delete(a, id_of(t, a, plain))
    t.update(b, id_of(t, b, edited), {"phone": "+1-555-0177"})
    t.run_sync()
    t.run_sync()
    check(t, "After two deletes, one while the other side made an edit", stays)
    return "The deleted contacts stayed deleted; the other was untouched"


def new_pair(t: SafeAdapter, home: str, label: str, opted_out: bool = False) -> list[Contact]:
    """Two contacts to merge. Each has a detail the other lacks."""
    pair = [
        contact(f"keep-{label}", 1, company=""),
        contact(f"drop-{label}", 2, phone="", opted_out=opted_out),
    ]
    for c in pair:
        t.create(home, c)
    return pair


def merge(t: SafeAdapter, a: str, pair: list[Contact]) -> Contact:
    """Merge the pair on side a, and return the contact that is left there."""
    t.merge(a, id_of(t, a, pair[0]), id_of(t, a, pair[1]))
    emails = [c["email"] for c in pair]
    left = [r for r in t.list_records(a) if clean_email(r["email"]) in emails]
    if len(left) != 1:
        raise NotSupported(f"merge() left {len(left)} contacts on {a}, expected 1")
    return {field: left[0][field] for field in FIELDS}


def contact_merge(t: SafeAdapter, home: str, a: str, b: str) -> str:
    pair = new_pair(t, home, "plain")
    t.run_sync()
    check(t, "Before the merge", *pair)
    later(t)
    c = merge(t, a, pair)
    t.run_sync()
    check(t, "After the merge", c)
    later(t)
    edit(t, a, c, name="Demo keep, edited")
    t.run_sync()
    check(t, "After an edit to the merged contact", c)
    return "1 contact on each side with the merged details"


def opt_out_merge(t: SafeAdapter, home: str, a: str, b: str) -> str:
    early, late = new_pair(t, home, "early", opted_out=True), new_pair(t, home, "late")
    t.run_sync()
    check(t, "Before the merge", *early, *late)
    later(t)
    # This opt-out is only known on side b when side a merges the contact away.
    t.update(b, id_of(t, b, late[1]), {"opted_out": True})
    merged = [{**merge(t, a, pair), "opted_out": True} for pair in (early, late)]
    t.run_sync()
    check(t, "After merging away contacts that had opted out", *merged)
    return "The remaining contacts are opted out on both sides"


def missing_vs_cleared(t: SafeAdapter, home: str, a: str, b: str) -> str:
    kept, cleared = contact("kept-phone", 1), contact("cleared-phone", 2)
    t.create(home, kept)
    t.create(home, cleared)
    t.run_sync()
    check(t, "After the first sync", kept, cleared)
    later(t)
    edit(t, a, kept, name="Demo kept-phone, edited")
    edit(t, a, cleared, phone="")
    t.run_sync()
    check(t, "After one edit without a phone and one that emptied it", kept, cleared)
    return "The phone left out stayed; the emptied phone is empty on both sides"


def timezone_and_clock_skew(t: SafeAdapter, home: str, a: str, b: str) -> str:
    # 10:05 at -04:00 is 14:05 UTC, so it is later than 14:01 UTC.
    c = contact("clock")
    t.set_time(a, "2026-06-15T14:00:00+00:00")
    t.set_time(b, "2026-06-15T10:00:00-04:00")
    t.create(home, c)
    t.run_sync()
    check(t, "After the first sync", c)
    t.set_time(a, "2026-06-15T14:01:00+00:00")
    edit(t, a, c, phone="+1-555-0111")
    t.set_time(b, "2026-06-15T10:05:00-04:00")
    edit(t, b, c, phone="+1-555-0112")
    t.run_sync()
    check(t, "After edits in two time zones", c)

    # Side b runs 10 minutes fast. Its edit is synced, then a makes a later one.
    t.set_time(a, "2026-06-15T14:10:00+00:00")
    t.set_time(b, "2026-06-15T14:20:00+00:00")
    edit(t, b, c, company="Demo Fast Clock Co")
    t.run_sync()
    t.set_time(a, "2026-06-15T14:12:00+00:00")
    t.set_time(b, "2026-06-15T14:22:00+00:00")
    edit(t, a, c, company="Demo Later Co")
    t.run_sync()
    check(t, "After an edit on the side with the slower clock", c)
    return "The truly newer edit won both times"


def opt_out_wins(t: SafeAdapter, home: str, a: str, b: str) -> str:
    same_time, afterwards = contact("opt-out-1", 1), contact("opt-out-2", 2)
    t.create(home, same_time)
    t.create(home, afterwards)
    t.run_sync()
    check(t, "After the first sync", same_time, afterwards)
    later(t)
    edit(t, a, same_time, opted_out=True)
    edit(t, a, afterwards, opted_out=True, company="Demo Opt Co")
    later(t)
    edit(t, b, same_time, name="Demo opt-out-1, edited", opted_out=False)
    same_time["opted_out"] = True
    t.run_sync()
    check(t, "After one side opted out and the other sent a newer edit", same_time, afterwards)
    later(t)
    edit(t, b, afterwards, name="Demo opt-out-2, edited", opted_out=False)
    afterwards["opted_out"] = True
    t.run_sync()
    check(t, "After the other side sent False later", same_time, afterwards)
    return "Still opted out on both sides, and the other edits synced"


def opt_out_first_copy(t: SafeAdapter, home: str, a: str, b: str) -> str:
    people = []
    for when in ("first", "later"):
        run = "the very first sync" if when == "first" else "a later sync"
        new = contact(f"opt-out-new-{when}", 1, opted_out=True)
        existing = contact(f"opt-out-both-{when}", 2)
        t.create(a, new)
        t.create(a, {**existing, "opted_out": True})
        later(t)
        t.create(b, existing)
        people += [new, {**existing, "opted_out": True}]
        t.run_sync()
        check(t, f"After opted-out contacts were new in {run}", *people)
    return "Opted out on both sides from their first sync"


def large_initial_import(t: SafeAdapter, home: str, a: str, b: str) -> str:
    people = many("import", IMPORT_SIZE)
    for c in people:
        t.create(home, c)
    t.run_sync()
    check(t, "After the import", *people)
    later(t)
    for number, c in enumerate(people[::EDIT_EVERY]):
        edit(t, (a, b)[number % 2], c, phone="+1-555-0199")
    t.run_sync()
    check(t, "After edits all through the list", *people)
    # Past page 1 in a list sorted oldest first or by email.
    t.delete(a, id_of(t, a, people.pop(IMPORT_SIZE // 2)))
    for side in (a, b):
        people.append(contact(f"newcomer-{side}", 70))
        t.create(side, people[-1])
    t.run_sync()
    check(t, "After a delete and new contacts on both sides", *people)
    t.run_sync()
    check(t, "After one more sync", *people)
    return f"All {IMPORT_SIZE} contacts match, and so did every change after the import"


def rate_limit_mid_batch(t: SafeAdapter, home: str, a: str, b: str) -> str:
    people = many("limit", 10)
    for c in people:
        t.create(home, c)
    interrupt(t, other(home), "rate_limit", after=4, count=2)
    check(t, "After a rate limit part-way", *people)
    interrupt_later_changes(t, a, b, "rate_limit", people)
    return "Everyone arrived once, and later edits, deletes and new contacts got through"


def crash_and_retry(t: SafeAdapter, home: str, a: str, b: str) -> str:
    people = many("crash", 8)
    for c in people:
        t.create(home, c)
    interrupt(t, other(home), "crash", after=3)
    check(t, "After a crash and a restart", *people)
    interrupt_later_changes(t, a, b, "crash", people)
    return "Everyone arrived once, and later edits, deletes and new contacts got through"


def email_normalization(t: SafeAdapter, home: str, a: str, b: str) -> str:
    people = []
    for when in ("first", "later"):
        run = "the very first sync" if when == "first" else "a later sync"
        c = contact(f"same-person-{when}")
        t.create(a, {**c, "email": f"  {c['email'].upper()} ", "company": ""})
        t.create(b, {**c, "phone": ""})
        people.append(c)
        t.run_sync()
        t.run_sync()
        check(t, f"After one person, spelled two ways, was new in {run}", *people)
    later(t)
    for side, c in zip((a, b), people):
        edit(t, side, c, company="")
    t.run_sync()
    check(t, "After an edit emptied a field of people found on both sides", *people)
    return "1 linked contact on each side with the details from both"


def empty_list(t: SafeAdapter, home: str, a: str, b: str) -> str:
    people = many("vanish", 5)
    for c in people:
        t.create(home, c)
    t.run_sync()
    check(t, "After the first sync", *people)
    t.inject_failure(a, "empty_list")
    t.run_sync(allow=(SyncStopped,))
    t.require_proof()  # An unused empty answer would fool the kit's own check below.
    check(t, f"After {a} wrongly answered 'no contacts' once", *people)
    later(t)
    edit(t, a, people[0], phone="+1-555-0199")
    t.run_sync()
    check(t, "After the next normal sync", *people)
    return "Nobody was deleted or copied twice, and the sync carried on"


SCENARIOS: tuple[Scenario, ...] = (
    Scenario("duplicate_event", "Same notice delivered twice",
             "1 contact on each side with the latest edit", duplicate_event),
    Scenario("out_of_order_events", "Notices out of order",
             "Both sides keep the newer edit", out_of_order_events),
    Scenario("same_field_conflict", "Both sides changed the same field",
             "Both sides agree on the newer edit", same_field_conflict),
    Scenario("different_field_merge", "Both changed different fields",
             "Both edits survive on both sides", different_field_merge),
    Scenario("sync_loop", "Sync's own update coming back (loop)",
             "0 extra writes", sync_loop),
    Scenario("timeout_after_save", "Timeout after the other side saved",
             "No copies after the retry; later changes get through too", timeout_after_save),
    Scenario("delete_vs_edit", "Delete on one side while the other edits",
             "Deleted contacts stay deleted and others are untouched", delete_vs_edit),
    Scenario("contact_merge", "Merge of two contacts",
             "1 contact on each side with the merged details", contact_merge),
    Scenario("missing_vs_cleared", "Field missing against field emptied",
             "A field left out stays; an emptied field is emptied", missing_vs_cleared),
    Scenario("timezone_and_clock_skew", "Time zones and clock differences",
             "The truly newer edit wins", timezone_and_clock_skew),
    Scenario("opt_out_wins", "Opt-out must always win",
             "Still opted out on both sides; other edits sync", opt_out_wins),
    Scenario("opt_out_first_copy", "Opted out before the first sync",
             "Opted out on both sides after one sync", opt_out_first_copy,
             change_on_copied_side=False),
    Scenario("opt_out_merge", "Merging away an opted-out contact",
             "The remaining contacts are opted out on both sides", opt_out_merge),
    Scenario("large_initial_import", "Big first import",
             f"All {IMPORT_SIZE} contacts match on every field, then and later",
             large_initial_import, change_on_copied_side=False),
    Scenario("rate_limit_mid_batch", "Rate limit in the middle of a batch",
             "Everyone arrives once; later changes get through too", rate_limit_mid_batch),
    Scenario("crash_and_retry", "Retry after a crash",
             "Everyone arrives once; later changes get through too", crash_and_retry),
    Scenario("email_normalization", "Emails differing in capitals or spaces",
             "1 linked contact on each side with details from both", email_normalization,
             change_on_copied_side=False),
    Scenario("empty_list", "One side suddenly looks empty",
             "Nobody is deleted or copied twice", empty_list),
)
