"""Fifteen two-way CRM sync failure scenarios.

All contacts, emails and phone numbers are made up (example.com and 555-01xx).
"""
from dataclasses import dataclass
from typing import Any, Callable

from .adapter import (
    NotSupported,
    RateLimitError,
    SimulatedCrash,
    SyncAdapter,
    SyncStats,
    SyncTimeoutError,
)

START_TIME = "2026-06-15T10:00:00+00:00"


@dataclass(frozen=True)
class ScenarioOutcome:
    """Result returned by a single scenario function."""

    passed: bool
    found: str


@dataclass(frozen=True)
class Scenario:
    """Definition of one scenario in the test kit."""

    id: str
    title: str
    summary: str
    expected: str
    fn: Callable[[SyncAdapter], ScenarioOutcome]


def _norm_email(email: Any) -> str:
    return str(email or "").strip().lower()


def _by_email(records: list[dict[str, Any]], email: str) -> list[dict[str, Any]]:
    target = _norm_email(email)
    return [r for r in records if _norm_email(r.get("email")) == target]


def _try_set_start_time(adapter: SyncAdapter) -> None:
    for side in ("crm", "billing"):
        try:
            adapter.set_time(side, START_TIME)
        except NotSupported:
            return


def _try_advance_time(adapter: SyncAdapter, seconds: int) -> None:
    try:
        adapter.advance_time(seconds)
    except NotSupported:
        pass


def _run_sync_allowing(
    adapter: SyncAdapter, *allowed: type[Exception]
) -> SyncStats | None:
    try:
        return adapter.run_sync()
    except allowed:
        return None


def _scenario_duplicate_event(adapter: SyncAdapter) -> ScenarioOutcome:
    _try_set_start_time(adapter)
    cid = adapter.create(
        "crm",
        {
            "email": "demo01@example.com",
            "name": "Demo Contact 01",
            "phone": "+1-555-0101",
            "company": "Demo Co 01",
        },
    )
    adapter.replay_events("crm", "duplicate")
    adapter.run_sync()

    crm_after = _by_email(adapter.list_records("crm"), "demo01@example.com")
    bill_after = _by_email(adapter.list_records("billing"), "demo01@example.com")
    if len(crm_after) != 1 or len(bill_after) != 1:
        return ScenarioOutcome(
            False,
            f"After duplicate create event: crm has {len(crm_after)} copy(s), "
            f"billing has {len(bill_after)} copy(s)",
        )

    _try_advance_time(adapter, 60)
    adapter.update("crm", cid, {"name": "Demo Contact 01 Updated"})
    adapter.replay_events("crm", "duplicate")
    adapter.run_sync()

    crm_final = _by_email(adapter.list_records("crm"), "demo01@example.com")
    bill_final = _by_email(adapter.list_records("billing"), "demo01@example.com")
    if len(crm_final) != 1 or len(bill_final) != 1:
        return ScenarioOutcome(
            False,
            f"After duplicate update event: crm has {len(crm_final)}, billing has {len(bill_final)}",
        )
    if (
        crm_final[0].get("name") != "Demo Contact 01 Updated"
        or bill_final[0].get("name") != "Demo Contact 01 Updated"
    ):
        return ScenarioOutcome(
            False,
            f"crm name={crm_final[0].get('name')!r}, billing name={bill_final[0].get('name')!r}",
        )
    return ScenarioOutcome(
        True,
        "1 contact on each side, both named 'Demo Contact 01 Updated'",
    )


def _scenario_out_of_order_events(adapter: SyncAdapter) -> ScenarioOutcome:
    _try_set_start_time(adapter)
    cid = adapter.create(
        "crm",
        {
            "email": "demo02@example.com",
            "name": "Demo Original",
            "phone": "+1-555-0102",
        },
    )
    adapter.run_sync()

    adapter.advance_time(60)
    adapter.update("crm", cid, {"name": "Demo First Edit"})
    adapter.advance_time(60)
    adapter.update("crm", cid, {"name": "Demo Newer Edit"})
    adapter.replay_events("crm", "reverse")
    adapter.run_sync()

    crm_recs = _by_email(adapter.list_records("crm"), "demo02@example.com")
    bill_recs = _by_email(adapter.list_records("billing"), "demo02@example.com")
    if len(crm_recs) != 1 or len(bill_recs) != 1:
        return ScenarioOutcome(
            False,
            f"crm has {len(crm_recs)} record(s), billing has {len(bill_recs)} record(s)",
        )
    c_name, b_name = crm_recs[0].get("name"), bill_recs[0].get("name")
    if c_name != "Demo Newer Edit" or b_name != "Demo Newer Edit":
        return ScenarioOutcome(
            False, f"crm name={c_name!r}, billing name={b_name!r}"
        )
    return ScenarioOutcome(
        True, "Both sides kept 'Demo Newer Edit' despite reversed delivery"
    )


def _scenario_same_field_conflict(adapter: SyncAdapter) -> ScenarioOutcome:
    _try_set_start_time(adapter)
    c_a = adapter.create(
        "crm",
        {
            "email": "demo03a@example.com",
            "name": "Demo Conflict A",
            "phone": "+1-555-0130",
        },
    )
    c_b = adapter.create(
        "crm",
        {
            "email": "demo03b@example.com",
            "name": "Demo Conflict B",
            "phone": "+1-555-0130",
        },
    )
    adapter.run_sync()

    b_a_list = _by_email(adapter.list_records("billing"), "demo03a@example.com")
    b_b_list = _by_email(adapter.list_records("billing"), "demo03b@example.com")
    if len(b_a_list) != 1 or len(b_b_list) != 1:
        return ScenarioOutcome(
            False,
            f"Initial sync failed: billing has {len(b_a_list)} for A and {len(b_b_list)} for B",
        )
    b_a, b_b = b_a_list[0]["id"], b_b_list[0]["id"]

    # Contact A: billing edit is newer. Contact B: crm edit is newer.
    adapter.advance_time(60)
    adapter.update("crm", c_a, {"phone": "+1-555-0131"})
    adapter.update("billing", b_b, {"phone": "+1-555-0133"})

    adapter.advance_time(60)
    adapter.update("billing", b_a, {"phone": "+1-555-0132"})
    adapter.update("crm", c_b, {"phone": "+1-555-0134"})

    adapter.run_sync()
    adapter.run_sync()

    crm_all = adapter.list_records("crm")
    bill_all = adapter.list_records("billing")
    ca = _by_email(crm_all, "demo03a@example.com")
    ba = _by_email(bill_all, "demo03a@example.com")
    cb = _by_email(crm_all, "demo03b@example.com")
    bb = _by_email(bill_all, "demo03b@example.com")
    if not (len(ca) == len(ba) == len(cb) == len(bb) == 1):
        return ScenarioOutcome(
            False,
            f"Unexpected record counts: A=({len(ca)}, {len(ba)}), B=({len(cb)}, {len(bb)})",
        )

    phones = (
        ca[0].get("phone"),
        ba[0].get("phone"),
        cb[0].get("phone"),
        bb[0].get("phone"),
    )
    if phones != ("+1-555-0132", "+1-555-0132", "+1-555-0134", "+1-555-0134"):
        return ScenarioOutcome(
            False,
            f"A phones: crm={phones[0]!r}, billing={phones[1]!r}; "
            f"B phones: crm={phones[2]!r}, billing={phones[3]!r}",
        )
    return ScenarioOutcome(
        True,
        "Both sides agreed on the newer phone for A (+1-555-0132) and B (+1-555-0134)",
    )


def _scenario_different_field_merge(adapter: SyncAdapter) -> ScenarioOutcome:
    _try_set_start_time(adapter)
    cid = adapter.create(
        "crm",
        {
            "email": "demo04@example.com",
            "name": "Demo Contact 04",
            "phone": "+1-555-0104",
            "company": "Demo Old Co",
        },
    )
    adapter.run_sync()
    bill_list = _by_email(adapter.list_records("billing"), "demo04@example.com")
    if len(bill_list) != 1:
        return ScenarioOutcome(
            False, f"Initial sync failed: billing has {len(bill_list)} record(s)"
        )
    bid = bill_list[0]["id"]

    _try_advance_time(adapter, 60)
    adapter.update("crm", cid, {"company": "Demo New Co"})
    _try_advance_time(adapter, 60)
    adapter.update("billing", bid, {"phone": "+1-555-0144"})
    adapter.run_sync()

    crm_recs = _by_email(adapter.list_records("crm"), "demo04@example.com")
    bill_recs = _by_email(adapter.list_records("billing"), "demo04@example.com")
    if len(crm_recs) != 1 or len(bill_recs) != 1:
        return ScenarioOutcome(
            False, f"crm has {len(crm_recs)}, billing has {len(bill_recs)}"
        )
    c, b = crm_recs[0], bill_recs[0]
    ok = (
        c.get("company") == "Demo New Co"
        and b.get("company") == "Demo New Co"
        and c.get("phone") == "+1-555-0144"
        and b.get("phone") == "+1-555-0144"
    )
    if not ok:
        return ScenarioOutcome(
            False,
            f"crm=(company={c.get('company')!r}, phone={c.get('phone')!r}), "
            f"billing=(company={b.get('company')!r}, phone={b.get('phone')!r})",
        )
    return ScenarioOutcome(
        True, "Both sides kept company='Demo New Co' and phone='+1-555-0144'"
    )


def _scenario_sync_loop(adapter: SyncAdapter) -> ScenarioOutcome:
    _try_set_start_time(adapter)
    cid = adapter.create(
        "crm",
        {
            "email": "demo05@example.com",
            "name": "Demo Contact 05",
            "phone": "+1-555-0105",
        },
    )
    adapter.run_sync()

    _try_advance_time(adapter, 60)
    adapter.update("crm", cid, {"name": "Demo Contact 05 Edited"})
    adapter.run_sync()

    adapter.replay_events("billing", "echo")
    stats = adapter.run_sync()
    if stats.writes_to_crm is None or stats.writes_to_billing is None:
        raise NotSupported(
            "adapter did not report write counts to confirm the echoed update stopped"
        )
    if stats.writes_to_crm > 0 or stats.writes_to_billing > 0:
        return ScenarioOutcome(
            False,
            f"Echo triggered {stats.writes_to_crm} write(s) to crm and "
            f"{stats.writes_to_billing} write(s) to billing",
        )
    crm_recs = _by_email(adapter.list_records("crm"), "demo05@example.com")
    bill_recs = _by_email(adapter.list_records("billing"), "demo05@example.com")
    if (
        len(crm_recs) != 1
        or len(bill_recs) != 1
        or crm_recs[0].get("name") != "Demo Contact 05 Edited"
        or bill_recs[0].get("name") != "Demo Contact 05 Edited"
    ):
        return ScenarioOutcome(
            False,
            f"Records drifted after echo: crm={crm_recs!r}, billing={bill_recs!r}",
        )
    return ScenarioOutcome(
        True, "0 writes triggered by echoed update; both sides stayed unchanged"
    )


def _scenario_timeout_after_save(adapter: SyncAdapter) -> ScenarioOutcome:
    _try_set_start_time(adapter)
    cid = adapter.create(
        "crm",
        {
            "email": "demo06@example.com",
            "name": "Demo Contact 06",
            "phone": "+1-555-0106",
        },
    )
    adapter.inject_failure("billing", "timeout_after_save", after=0, count=1)
    _run_sync_allowing(adapter, SyncTimeoutError)
    adapter.run_sync()

    crm_recs = _by_email(adapter.list_records("crm"), "demo06@example.com")
    bill_recs = _by_email(adapter.list_records("billing"), "demo06@example.com")
    if len(crm_recs) != 1 or len(bill_recs) != 1:
        return ScenarioOutcome(
            False,
            f"After retry: crm has {len(crm_recs)} record(s), "
            f"billing has {len(bill_recs)} record(s)",
        )

    _try_advance_time(adapter, 60)
    adapter.update("crm", cid, {"name": "Demo Contact 06 Verified"})
    adapter.run_sync()

    bill_after = _by_email(adapter.list_records("billing"), "demo06@example.com")
    if len(bill_after) != 1 or bill_after[0].get("name") != "Demo Contact 06 Verified":
        return ScenarioOutcome(
            False,
            f"Follow-up edit did not reach the recovered billing contact: {bill_after!r}",
        )
    return ScenarioOutcome(
        True,
        "1 contact in billing after retry, and follow-up edit synced to the same record",
    )


def _scenario_delete_vs_edit(adapter: SyncAdapter) -> ScenarioOutcome:
    _try_set_start_time(adapter)
    cid = adapter.create(
        "crm",
        {
            "email": "demo07@example.com",
            "name": "Demo Contact 07",
            "phone": "+1-555-0107",
        },
    )
    adapter.run_sync()
    bill_list = _by_email(adapter.list_records("billing"), "demo07@example.com")
    if len(bill_list) != 1:
        return ScenarioOutcome(
            False, f"Initial sync failed: billing has {len(bill_list)} record(s)"
        )
    bid = bill_list[0]["id"]

    _try_advance_time(adapter, 60)
    adapter.delete("crm", cid)
    adapter.update("billing", bid, {"phone": "+1-555-0177"})
    adapter.run_sync()
    adapter.run_sync()

    crm_recs = _by_email(adapter.list_records("crm"), "demo07@example.com")
    bill_recs = _by_email(adapter.list_records("billing"), "demo07@example.com")
    if len(crm_recs) != 0 or len(bill_recs) != 0:
        return ScenarioOutcome(
            False,
            f"crm has {len(crm_recs)} active record(s), "
            f"billing has {len(bill_recs)} active record(s)",
        )
    return ScenarioOutcome(
        True,
        "0 active records on both sides; no crash and no silent resurrection",
    )


def _scenario_contact_merge(adapter: SyncAdapter) -> ScenarioOutcome:
    _try_set_start_time(adapter)
    id_a = adapter.create(
        "crm",
        {
            "email": "demo08a@example.com",
            "name": "Demo Merge Primary",
            "phone": "+1-555-0108",
            "company": "",
        },
    )
    id_b = adapter.create(
        "crm",
        {
            "email": "demo08b@example.com",
            "name": "Demo Merge Secondary",
            "phone": "",
            "company": "Demo Kept Co",
        },
    )
    adapter.run_sync()

    _try_advance_time(adapter, 60)
    adapter.merge("crm", keep_id=id_a, drop_id=id_b)
    adapter.run_sync()

    _try_advance_time(adapter, 60)
    adapter.update("crm", id_a, {"name": "Demo Merge Primary Updated"})
    adapter.run_sync()

    crm_all = adapter.list_records("crm")
    bill_all = adapter.list_records("billing")
    if len(crm_all) != 1 or len(bill_all) != 1:
        return ScenarioOutcome(
            False,
            f"crm has {len(crm_all)} record(s), billing has {len(bill_all)} record(s)",
        )
    b = bill_all[0]
    ok = (
        _norm_email(b.get("email")) == "demo08a@example.com"
        and b.get("company") == "Demo Kept Co"
        and b.get("name") == "Demo Merge Primary Updated"
    )
    if not ok:
        return ScenarioOutcome(
            False,
            f"Surviving billing record mismatch: email={b.get('email')!r}, "
            f"company={b.get('company')!r}, name={b.get('name')!r}",
        )
    return ScenarioOutcome(
        True,
        "1 contact on each side with merged company 'Demo Kept Co' and follow-up edit applied",
    )


def _scenario_missing_vs_cleared(adapter: SyncAdapter) -> ScenarioOutcome:
    _try_set_start_time(adapter)
    adapter.create(
        "crm",
        {
            "email": "demo09a@example.com",
            "name": "Demo Keep Phone",
            "phone": "+1-555-0109",
            "company": "Demo Co 09",
        },
    )
    adapter.create(
        "crm",
        {
            "email": "demo09b@example.com",
            "name": "Demo Clear Phone",
            "phone": "+1-555-0190",
            "company": "Demo Co 09",
        },
    )
    adapter.run_sync()

    bill_all = adapter.list_records("billing")
    b1_list = _by_email(bill_all, "demo09a@example.com")
    b2_list = _by_email(bill_all, "demo09b@example.com")
    if len(b1_list) != 1 or len(b2_list) != 1:
        return ScenarioOutcome(
            False,
            f"Initial sync failed: billing has {len(b1_list)} for 09a and {len(b2_list)} for 09b",
        )

    _try_advance_time(adapter, 60)
    adapter.update("billing", b1_list[0]["id"], {"name": "Demo Keep Phone Updated"})
    adapter.update("billing", b2_list[0]["id"], {"phone": ""})
    adapter.run_sync()

    crm_all = adapter.list_records("crm")
    c1 = _by_email(crm_all, "demo09a@example.com")
    c2 = _by_email(crm_all, "demo09b@example.com")
    if len(c1) != 1 or len(c2) != 1:
        return ScenarioOutcome(
            False, f"Unexpected crm counts: 09a={len(c1)}, 09b={len(c2)}"
        )

    keep_phone = c1[0].get("phone")
    keep_name = c1[0].get("name")
    clear_phone = c2[0].get("phone")
    if (
        keep_name != "Demo Keep Phone Updated"
        or keep_phone != "+1-555-0109"
        or clear_phone != ""
    ):
        return ScenarioOutcome(
            False,
            f"Omitted-field contact: name={keep_name!r}, phone={keep_phone!r}; "
            f"Cleared-field contact: phone={clear_phone!r}",
        )
    return ScenarioOutcome(
        True,
        "Omitted phone stayed '+1-555-0109'; explicitly emptied phone cleared to ''",
    )


def _scenario_timezone_and_clock_skew(adapter: SyncAdapter) -> ScenarioOutcome:
    # Part A: different time zone offsets (10:05-04:00 is 14:05 UTC, later than 14:01+00:00).
    adapter.set_time("crm", "2026-06-15T14:00:00+00:00")
    adapter.set_time("billing", "2026-06-15T10:00:00-04:00")
    cid = adapter.create(
        "crm",
        {
            "email": "demo10@example.com",
            "name": "Demo TZ",
            "phone": "+1-555-0110",
            "company": "Demo Start Co",
        },
    )
    adapter.run_sync()
    bill_list = _by_email(adapter.list_records("billing"), "demo10@example.com")
    if len(bill_list) != 1:
        return ScenarioOutcome(
            False, f"Initial sync failed: billing has {len(bill_list)} record(s)"
        )
    bid = bill_list[0]["id"]

    adapter.set_time("crm", "2026-06-15T14:01:00+00:00")
    adapter.update("crm", cid, {"phone": "+1-555-0111"})
    adapter.set_time("billing", "2026-06-15T10:05:00-04:00")
    adapter.update("billing", bid, {"phone": "+1-555-0112"})
    adapter.run_sync()

    crm_a = _by_email(adapter.list_records("crm"), "demo10@example.com")
    bill_a = _by_email(adapter.list_records("billing"), "demo10@example.com")
    if (
        len(crm_a) != 1
        or len(bill_a) != 1
        or crm_a[0].get("phone") != "+1-555-0112"
        or bill_a[0].get("phone") != "+1-555-0112"
    ):
        return ScenarioOutcome(
            False,
            f"Time zone check failed: crm phone={crm_a[0].get('phone') if crm_a else None!r}, "
            f"billing phone={bill_a[0].get('phone') if bill_a else None!r}",
        )

    # Part B: billing clock is 10 minutes fast during an earlier synced edit.
    adapter.set_time("crm", "2026-06-15T14:10:00+00:00")
    adapter.set_time("billing", "2026-06-15T14:20:00+00:00")
    adapter.update("billing", bid, {"company": "Demo Earlier Skewed"})
    adapter.run_sync()

    # Two real minutes later, CRM edits company at its accurate 14:12 UTC clock.
    adapter.set_time("crm", "2026-06-15T14:12:00+00:00")
    adapter.set_time("billing", "2026-06-15T14:22:00+00:00")
    adapter.update("crm", cid, {"company": "Demo Later Accurate"})
    adapter.run_sync()

    crm_b = _by_email(adapter.list_records("crm"), "demo10@example.com")
    bill_b = _by_email(adapter.list_records("billing"), "demo10@example.com")
    if (
        len(crm_b) != 1
        or len(bill_b) != 1
        or crm_b[0].get("company") != "Demo Later Accurate"
        or bill_b[0].get("company") != "Demo Later Accurate"
    ):
        return ScenarioOutcome(
            False,
            f"Clock skew check failed: crm company={crm_b[0].get('company') if crm_b else None!r}, "
            f"billing company={bill_b[0].get('company') if bill_b else None!r}",
        )
    return ScenarioOutcome(
        True,
        "UTC offset edit (+1-555-0112) and later edit under 10-min clock skew both won",
    )


def _scenario_opt_out_wins(adapter: SyncAdapter) -> ScenarioOutcome:
    _try_set_start_time(adapter)
    c1 = adapter.create(
        "crm",
        {
            "email": "demo11a@example.com",
            "name": "Demo OptOut A",
            "phone": "+1-555-0111",
            "opted_out": False,
        },
    )
    c2 = adapter.create(
        "crm",
        {
            "email": "demo11b@example.com",
            "name": "Demo OptOut B",
            "phone": "+1-555-0112",
            "opted_out": False,
        },
    )
    adapter.run_sync()

    bill_all = adapter.list_records("billing")
    b1_list = _by_email(bill_all, "demo11a@example.com")
    b2_list = _by_email(bill_all, "demo11b@example.com")
    if len(b1_list) != 1 or len(b2_list) != 1:
        return ScenarioOutcome(
            False,
            f"Initial sync failed: billing has {len(b1_list)} for 11a and {len(b2_list)} for 11b",
        )
    b1, b2 = b1_list[0]["id"], b2_list[0]["id"]

    _try_advance_time(adapter, 60)
    adapter.update("crm", c1, {"opted_out": True})
    adapter.update("billing", b2, {"opted_out": True})

    _try_advance_time(adapter, 120)
    adapter.update("billing", b1, {"name": "Demo OptOut A Edited", "opted_out": False})
    adapter.update("crm", c2, {"company": "Demo Co 11", "opted_out": False})
    adapter.run_sync()

    crm_all = adapter.list_records("crm")
    bill_all = adapter.list_records("billing")
    ca = _by_email(crm_all, "demo11a@example.com")
    ba = _by_email(bill_all, "demo11a@example.com")
    cb = _by_email(crm_all, "demo11b@example.com")
    bb = _by_email(bill_all, "demo11b@example.com")
    if not (len(ca) == len(ba) == len(cb) == len(bb) == 1):
        return ScenarioOutcome(
            False,
            f"Unexpected counts: A=({len(ca)}, {len(ba)}), B=({len(cb)}, {len(bb)})",
        )

    all_opted_out = all(r[0].get("opted_out") is True for r in (ca, ba, cb, bb))
    edits_kept = (
        ca[0].get("name") == "Demo OptOut A Edited"
        and ba[0].get("name") == "Demo OptOut A Edited"
        and cb[0].get("company") == "Demo Co 11"
        and bb[0].get("company") == "Demo Co 11"
    )
    if not all_opted_out or not edits_kept:
        return ScenarioOutcome(
            False,
            f"opted_out=(A crm={ca[0].get('opted_out')}, A bill={ba[0].get('opted_out')}, "
            f"B crm={cb[0].get('opted_out')}, B bill={bb[0].get('opted_out')}); "
            f"edits_kept={edits_kept}",
        )
    return ScenarioOutcome(
        True,
        "opted_out stayed True on both sides in both directions while other edits synced",
    )


def _scenario_large_initial_import(adapter: SyncAdapter) -> ScenarioOutcome:
    _try_set_start_time(adapter)
    total = 175
    expected_emails = set()
    for i in range(1, total + 1):
        email = f"demo-bulk-{i:03d}@example.com"
        expected_emails.add(email)
        adapter.create(
            "crm",
            {
                "email": email,
                "name": f"Demo Bulk {i:03d}",
                "phone": f"+1-555-01{i % 100:02d}",
            },
        )

    adapter.run_sync()
    bill_first = adapter.list_records("billing")
    bill_emails = {_norm_email(r.get("email")) for r in bill_first}
    if len(bill_first) != total or bill_emails != expected_emails:
        return ScenarioOutcome(
            False,
            f"After first sync: billing has {len(bill_first)} record(s) "
            f"({len(bill_emails)} unique emails) out of {total}",
        )

    adapter.run_sync()
    crm_second = adapter.list_records("crm")
    bill_second = adapter.list_records("billing")
    if len(crm_second) != total or len(bill_second) != total:
        return ScenarioOutcome(
            False,
            f"After second sync: crm has {len(crm_second)}, billing has {len(bill_second)}",
        )
    return ScenarioOutcome(
        True, f"All {total} contacts synced across pages and stayed at {total} on re-run"
    )


def _scenario_rate_limit_mid_batch(adapter: SyncAdapter) -> ScenarioOutcome:
    _try_set_start_time(adapter)
    total = 10
    expected_emails = set()
    for i in range(1, total + 1):
        email = f"demo-rl-{i:02d}@example.com"
        expected_emails.add(email)
        adapter.create(
            "crm",
            {
                "email": email,
                "name": f"Demo RateLimit {i:02d}",
                "phone": f"+1-555-01{i:02d}",
            },
        )

    adapter.inject_failure("billing", "rate_limit", after=4, count=2)
    _run_sync_allowing(adapter, RateLimitError)
    adapter.run_sync()

    crm_recs = adapter.list_records("crm")
    bill_recs = adapter.list_records("billing")
    bill_emails = {_norm_email(r.get("email")) for r in bill_recs}
    if len(crm_recs) != total or len(bill_recs) != total or bill_emails != expected_emails:
        missing = len(expected_emails - bill_emails)
        dupes = len(bill_recs) - len(bill_emails)
        return ScenarioOutcome(
            False,
            f"billing has {len(bill_recs)} record(s) out of {total} "
            f"({missing} missing, {dupes} duplicate(s))",
        )
    return ScenarioOutcome(
        True, f"All {total} contacts reached billing with 0 missing and 0 duplicates"
    )


def _scenario_crash_and_retry(adapter: SyncAdapter) -> ScenarioOutcome:
    _try_set_start_time(adapter)
    total = 8
    expected_emails = set()
    for i in range(1, total + 1):
        email = f"demo-crash-{i:02d}@example.com"
        expected_emails.add(email)
        adapter.create(
            "crm",
            {
                "email": email,
                "name": f"Demo Crash {i:02d}",
                "phone": f"+1-555-01{i + 10:02d}",
            },
        )

    adapter.inject_failure("billing", "crash", after=3, count=1)
    _run_sync_allowing(adapter, SimulatedCrash)
    adapter.run_sync()

    crm_recs = adapter.list_records("crm")
    bill_recs = adapter.list_records("billing")
    bill_emails = {_norm_email(r.get("email")) for r in bill_recs}
    if len(crm_recs) != total or len(bill_recs) != total or bill_emails != expected_emails:
        missing = len(expected_emails - bill_emails)
        dupes = len(bill_recs) - len(bill_emails)
        return ScenarioOutcome(
            False,
            f"After restart: billing has {len(bill_recs)} record(s) out of {total} "
            f"({missing} missing, {dupes} duplicate(s))",
        )
    return ScenarioOutcome(
        True, f"After mid-batch crash and restart: all {total} contacts synced, 0 duplicates"
    )


def _scenario_email_normalization(adapter: SyncAdapter) -> ScenarioOutcome:
    _try_set_start_time(adapter)
    adapter.create(
        "crm",
        {
            "email": "  Demo.User15@Example.COM  ",
            "name": "Demo CRM Name",
            "phone": "+1-555-0115",
            "company": "",
        },
    )
    adapter.create(
        "billing",
        {
            "email": "demo.user15@example.com",
            "name": "Demo Billing Name",
            "phone": "",
            "company": "Demo Billing Co",
        },
    )

    adapter.run_sync()
    adapter.run_sync()

    crm_all = adapter.list_records("crm")
    bill_all = adapter.list_records("billing")
    if len(crm_all) != 1 or len(bill_all) != 1:
        return ScenarioOutcome(
            False,
            f"crm has {len(crm_all)} record(s), billing has {len(bill_all)} record(s)",
        )
    c, b = crm_all[0], bill_all[0]
    ok = (
        c.get("phone") == "+1-555-0115"
        and b.get("phone") == "+1-555-0115"
        and c.get("company") == "Demo Billing Co"
        and b.get("company") == "Demo Billing Co"
    )
    if not ok:
        return ScenarioOutcome(
            False,
            f"Matched records lost fields: crm=(phone={c.get('phone')!r}, "
            f"company={c.get('company')!r}), billing=(phone={b.get('phone')!r}, "
            f"company={b.get('company')!r})",
        )
    return ScenarioOutcome(
        True,
        "1 linked contact on each side with both phone and company preserved",
    )


SCENARIOS: tuple[Scenario, ...] = (
    Scenario(
        id="duplicate_event",
        title="Same event delivered twice",
        summary="A create or update notice arrives twice and must not create a copy or undo edits.",
        expected="1 contact on each side with the updated name",
        fn=_scenario_duplicate_event,
    ),
    Scenario(
        id="out_of_order_events",
        title="Events out of order",
        summary="An older edit arrives after a newer edit and must not overwrite the newer value.",
        expected="Both sides keep 'Demo Newer Edit'",
        fn=_scenario_out_of_order_events,
    ),
    Scenario(
        id="same_field_conflict",
        title="Both sides changed the same field",
        summary="Both systems edit the same field between syncs and must agree on the newer edit.",
        expected="Both sides agree on the newer phone in both directions",
        fn=_scenario_same_field_conflict,
    ),
    Scenario(
        id="different_field_merge",
        title="Both changed different fields",
        summary="One side edits company while the other edits phone, and both edits must survive.",
        expected="Both sides have company='Demo New Co' and phone='+1-555-0144'",
        fn=_scenario_different_field_merge,
    ),
    Scenario(
        id="sync_loop",
        title="Sync's own update coming back (loop)",
        summary="The sync's own write echoes back as an event and must trigger 0 further writes.",
        expected="0 writes on the echo pass; both sides unchanged",
        fn=_scenario_sync_loop,
    ),
    Scenario(
        id="timeout_after_save",
        title="Timeout after the other side saved",
        summary="Billing saves a contact then times out; retrying must link it instead of duplicating.",
        expected="1 contact in billing after retry, linked for later edits",
        fn=_scenario_timeout_after_save,
    ),
    Scenario(
        id="delete_vs_edit",
        title="Delete on one side while the other edits",
        summary="CRM deletes a contact while billing edits it; the sync must not crash or recreate it.",
        expected="0 active contacts on both sides and no crash",
        fn=_scenario_delete_vs_edit,
    ),
    Scenario(
        id="contact_merge",
        title="Merge of two contacts",
        summary="Two CRM duplicates merge into one; billing must not keep an orphan duplicate.",
        expected="1 contact on each side with merged fields and follow-up edits",
        fn=_scenario_contact_merge,
    ),
    Scenario(
        id="missing_vs_cleared",
        title="Field missing against field emptied",
        summary="An omitted field must leave the value intact, while an explicit blank must clear it.",
        expected="Omitted phone stays '+1-555-0109'; emptied phone becomes ''",
        fn=_scenario_missing_vs_cleared,
    ),
    Scenario(
        id="timezone_and_clock_skew",
        title="Time zones and clock differences",
        summary="Different time zones and a 10-minute fast clock must not block the truly newer edit.",
        expected="UTC-later edit and post-sync accurate edit both win",
        fn=_scenario_timezone_and_clock_skew,
    ),
    Scenario(
        id="opt_out_wins",
        title="Opt-out must always win",
        summary="Once opted out on either side, a newer update from the other side must never turn it off.",
        expected="opted_out stays True on both sides while other edits still sync",
        fn=_scenario_opt_out_wins,
    ),
    Scenario(
        id="large_initial_import",
        title="Big first import",
        summary="An initial sync across multiple API pages must copy every contact without duplicating.",
        expected="All 175 contacts synced and unchanged on a second sync",
        fn=_scenario_large_initial_import,
    ),
    Scenario(
        id="rate_limit_mid_batch",
        title="Rate limit in the middle of a batch",
        summary="A mid-batch rate limit must retry or resume without dropping contacts.",
        expected="All 10 contacts synced with 0 missing and 0 duplicates",
        fn=_scenario_rate_limit_mid_batch,
    ),
    Scenario(
        id="crash_and_retry",
        title="Retry after a crash",
        summary="Restarting after a mid-batch crash must finish the rest without duplicating earlier saves.",
        expected="All 8 contacts synced with 0 duplicates after restart",
        fn=_scenario_crash_and_retry,
    ),
    Scenario(
        id="email_normalization",
        title="Emails differing in capitals or spaces",
        summary="Capitals and extra spaces around an email must match the same person, not duplicate.",
        expected="1 linked contact on each side with fields from both",
        fn=_scenario_email_normalization,
    ),
)
