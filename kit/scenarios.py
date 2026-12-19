"""The 18 scenarios. Each runs twice: once starting in the CRM, once in billing.

`t` is the wrapper in safety.py, `a` the side where the story starts, `b` the other.
Almost every check compares the complete contents of both sides, field by field.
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


@dataclass(frozen=True)
class Scenario:
    id: str
    title: str
    expected: str
    fn: Callable[[SafeAdapter, str, str], str]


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


def duplicate_event(t: SafeAdapter, a: str, b: str) -> str:
    c = contact("repeat")
    t.create(a, c)
    t.replay_events(a, "duplicate")
    t.run_sync()
    check(t, "After the create notice came twice", c)
    later(t)
    edit(t, a, c, name="Demo repeat, edited")
    t.replay_events(a, "duplicate")
    t.run_sync()
    check(t, "After the edit notice came twice", c)
    t.replay_events(a, "original")
    t.run_sync()
    check(t, "After the first create notice came again, late", c)
    return "1 contact on each side, and the later edit survived"


def out_of_order_events(t: SafeAdapter, a: str, b: str) -> str:
    c = contact("order")
    t.create(a, c)
    t.run_sync()
    t.advance_time(60)
    edit(t, a, c, phone="+1-555-0111")
    t.advance_time(60)
    edit(t, a, c, phone="+1-555-0122")
    t.replay_events(a, "reverse")
    t.run_sync()
    check(t, "After two edits arrived newest first", c)
    return "Both sides kept the newer phone"


def same_field_conflict(t: SafeAdapter, a: str, b: str) -> str:
    c = contact("conflict")
    t.create(a, c)
    t.run_sync()
    t.advance_time(60)
    edit(t, a, c, phone="+1-555-0131")
    t.advance_time(60)
    edit(t, b, c, phone="+1-555-0132")
    t.run_sync()
    t.run_sync()
    check(t, "After both sides changed the phone", c)
    return "Both sides agreed on the newer phone"


def different_field_merge(t: SafeAdapter, a: str, b: str) -> str:
    c = contact("fields")
    t.create(a, c)
    t.run_sync()
    later(t)
    edit(t, a, c, company="Demo New Co")
    later(t)
    edit(t, b, c, phone="+1-555-0144")
    t.run_sync()
    check(t, "After each side changed a different field", c)
    return "Both edits survived on both sides"


def sync_loop(t: SafeAdapter, a: str, b: str) -> str:
    c = contact("loop")
    t.create(a, c)
    t.run_sync()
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


def timeout_after_save(t: SafeAdapter, a: str, b: str) -> str:
    c = contact("timeout")
    t.create(a, c)
    t.inject_failure(b, "timeout_after_save")
    t.run_sync(allow=(SyncTimeoutError,))
    t.run_sync()
    check(t, "After a timeout and a retry", c)
    later(t)
    edit(t, a, c, name="Demo timeout, edited")
    t.run_sync()
    check(t, "After a later edit", c)
    return "1 contact on each side, still linked for later edits"


def delete_vs_edit(t: SafeAdapter, a: str, b: str) -> str:
    gone, stays = contact("deleted", 1), contact("bystander", 2)
    t.create(a, gone)
    t.create(a, stays)
    t.run_sync()
    check(t, "After the first sync", gone, stays)
    later(t)
    t.delete(a, id_of(t, a, gone))
    t.update(b, id_of(t, b, gone), {"phone": "+1-555-0177"})
    t.run_sync()
    t.run_sync()
    check(t, "After one side deleted a contact the other edited", stays)
    return "The deleted contact stayed deleted; the other was untouched"


def _merged_pair(t: SafeAdapter, a: str, dropped_opted_out: bool) -> Contact:
    """Sync two contacts, merge them on side a, and return the one that is left."""
    keep = contact("keep", 1, company="")
    drop = contact("drop", 2, phone="", opted_out=dropped_opted_out)
    keep_id, drop_id = t.create(a, keep), t.create(a, drop)
    t.run_sync()
    check(t, "Before the merge", keep, drop)
    later(t)
    t.merge(a, keep_id, drop_id)
    left = t.list_records(a)
    if len(left) != 1:
        raise NotSupported(f"merge() left {len(left)} contacts on {a}, expected 1")
    return {field: left[0][field] for field in FIELDS}


def contact_merge(t: SafeAdapter, a: str, b: str) -> str:
    c = _merged_pair(t, a, dropped_opted_out=False)
    t.run_sync()
    check(t, "After the merge", c)
    later(t)
    edit(t, a, c, name="Demo keep, edited")
    t.run_sync()
    check(t, "After an edit to the merged contact", c)
    return "1 contact on each side with the merged details"


def opt_out_merge(t: SafeAdapter, a: str, b: str) -> str:
    c = _merged_pair(t, a, dropped_opted_out=True)
    t.run_sync()
    check(t, "After merging away a contact that had opted out", {**c, "opted_out": True})
    return "The remaining contact is opted out on both sides"


def missing_vs_cleared(t: SafeAdapter, a: str, b: str) -> str:
    kept, cleared = contact("kept-phone", 1), contact("cleared-phone", 2)
    t.create(a, kept)
    t.create(a, cleared)
    t.run_sync()
    later(t)
    edit(t, b, kept, name="Demo kept-phone, edited")
    edit(t, b, cleared, phone="")
    t.run_sync()
    check(t, "After one edit without a phone and one that emptied it", kept, cleared)
    return "The phone left out stayed; the emptied phone is empty on both sides"


def timezone_and_clock_skew(t: SafeAdapter, a: str, b: str) -> str:
    # 10:05 at -04:00 is 14:05 UTC, so it is later than 14:01 UTC.
    c = contact("clock")
    t.set_time(a, "2026-06-15T14:00:00+00:00")
    t.set_time(b, "2026-06-15T10:00:00-04:00")
    t.create(a, c)
    t.run_sync()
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


def opt_out_wins(t: SafeAdapter, a: str, b: str) -> str:
    same_time, afterwards = contact("opt-out-1", 1), contact("opt-out-2", 2)
    t.create(a, same_time)
    t.create(a, afterwards)
    t.run_sync()
    check(t, "After the first sync", same_time, afterwards)
    later(t)
    edit(t, a, same_time, opted_out=True)
    edit(t, a, afterwards, opted_out=True)
    later(t)
    edit(t, b, same_time, name="Demo opt-out-1, edited", opted_out=False)
    same_time["opted_out"] = True
    t.update(a, id_of(t, a, afterwards), {"company": "Demo Opt Co"})
    afterwards["company"] = "Demo Opt Co"
    t.run_sync()
    check(t, "After one side opted out and the other sent a newer edit", same_time, afterwards)
    later(t)
    edit(t, b, afterwards, name="Demo opt-out-2, edited", opted_out=False)
    afterwards["opted_out"] = True
    t.run_sync()
    check(t, "After the other side sent False later", same_time, afterwards)
    return "Still opted out on both sides, and the other edits synced"


def opt_out_first_copy(t: SafeAdapter, a: str, b: str) -> str:
    new, existing = contact("opt-out-new", 1, opted_out=True), contact("opt-out-both", 2)
    t.create(a, new)
    t.create(a, {**existing, "opted_out": True})
    later(t)
    t.create(b, existing)
    existing["opted_out"] = True
    t.run_sync()
    check(t, "After the very first sync", new, existing)
    return "Opted out on both sides from the first sync"


def large_initial_import(t: SafeAdapter, a: str, b: str) -> str:
    people = many("import", IMPORT_SIZE)
    for c in people:
        t.create(a, c)
    t.run_sync()
    check(t, "After the import", *people)
    # One near each end, so one is past page 1 whichever way a tool sorts its list.
    later(t)
    for spot in (1, -2):
        edit(t, a, people[spot], phone="+1-555-0199")
    t.run_sync()
    check(t, "After edits near both ends of the list", *people)
    t.run_sync()
    check(t, "After one more sync", *people)
    return f"All {IMPORT_SIZE} contacts match, field by field, and later edits arrived"


def rate_limit_mid_batch(t: SafeAdapter, a: str, b: str) -> str:
    people = many("limit", 10)
    for c in people:
        t.create(a, c)
    t.inject_failure(b, "rate_limit", after=4, count=2)
    for _ in range(2):
        t.run_sync(allow=(RateLimitError,))
    t.run_sync()
    check(t, "After a rate limit part-way", *people)
    return "All 10 contacts arrived once"


def crash_and_retry(t: SafeAdapter, a: str, b: str) -> str:
    people = many("crash", 8)
    for c in people:
        t.create(a, c)
    t.inject_failure(b, "crash", after=3)
    t.run_sync(allow=(SimulatedCrash,))
    t.run_sync()
    check(t, "After a crash and a restart", *people)
    return "All 8 contacts arrived once"


def email_normalization(t: SafeAdapter, a: str, b: str) -> str:
    c = contact("same-person")
    t.create(a, {**c, "email": f"  {c['email'].upper()} ", "company": ""})
    t.create(b, {**c, "phone": ""})
    t.run_sync()
    t.run_sync()
    check(t, "After syncing one person spelled two ways", c)
    return "1 linked contact on each side with the details from both"


def empty_list(t: SafeAdapter, a: str, b: str) -> str:
    people = many("vanish", 5)
    for c in people:
        t.create(a, c)
    t.run_sync()
    check(t, "After the first sync", *people)
    t.inject_failure(a, "empty_list")
    t.run_sync(allow=(SyncStopped,))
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
             "1 contact on each side after the retry, still linked", timeout_after_save),
    Scenario("delete_vs_edit", "Delete on one side while the other edits",
             "The contact stays deleted and others are untouched", delete_vs_edit),
    Scenario("contact_merge", "Merge of two contacts",
             "1 contact on each side with the merged details", contact_merge),
    Scenario("missing_vs_cleared", "Field missing against field emptied",
             "A field left out stays; an emptied field is emptied", missing_vs_cleared),
    Scenario("timezone_and_clock_skew", "Time zones and clock differences",
             "The truly newer edit wins", timezone_and_clock_skew),
    Scenario("opt_out_wins", "Opt-out must always win",
             "Still opted out on both sides; other edits sync", opt_out_wins),
    Scenario("opt_out_first_copy", "Opted out before the first sync",
             "Opted out on both sides after one sync", opt_out_first_copy),
    Scenario("opt_out_merge", "Merging away an opted-out contact",
             "The remaining contact is opted out on both sides", opt_out_merge),
    Scenario("large_initial_import", "Big first import",
             f"All {IMPORT_SIZE} contacts match on every field, then and later",
             large_initial_import),
    Scenario("rate_limit_mid_batch", "Rate limit in the middle of a batch",
             "All 10 contacts arrive once", rate_limit_mid_batch),
    Scenario("crash_and_retry", "Retry after a crash",
             "All 8 contacts arrive once", crash_and_retry),
    Scenario("email_normalization", "Emails differing in capitals or spaces",
             "1 linked contact on each side with details from both", email_normalization),
    Scenario("empty_list", "One side suddenly looks empty",
             "Nobody is deleted or copied twice", empty_list),
)
