"""DEMO ONLY. DON'T COPY THIS INTO PRODUCTION.

Stand-in sync 1: a small two-way sync that handles all 18 scenarios against the made-up
systems in this folder. It keeps its links in memory, has no logging or alerts, and has
never talked to a real CRM.

How it works: a change notice only means "go and look". The sync then reads both complete
lists and compares every linked pair with the values it saw last time. Repeated, late or
echoed notices therefore change nothing.
"""
import time
from dataclasses import dataclass
from typing import Any

from kit.adapter import RateLimitError, SyncStopped

from .systems import ContactSystem, SYNC_FIELDS, parse_utc

RETRY_WAITS = (1, 2, 4)  # seconds
MAX_DELETES_PER_RUN = 3
OTHER = {"crm": "billing", "billing": "crm"}

Record = dict[str, Any]


@dataclass
class Link:
    ids: dict[str, str]  # {"crm": ..., "billing": ...}
    last: Record  # the values both sides had after the last sync


def clean(field: str, value: Any) -> Any:
    return value.strip().lower() if field == "email" else value


def newest(field: str, crm: Record, billing: Record) -> Any:
    crm_time = parse_utc(crm["field_updated_at"][field])
    billing_time = parse_utc(billing["field_updated_at"][field])
    return clean(field, (billing if billing_time > crm_time else crm)[field])


class CarefulSync:
    def __init__(self, crm: ContactSystem, billing: ContactSystem) -> None:
        self.systems = {"crm": crm, "billing": billing}
        self.sleep = time.sleep
        self.reset()

    def reset(self) -> None:
        self.links: list[Link] = []
        self.needs_a_person: list[str] = []  # emails shared by several people

    def run_sync(self) -> None:
        for side in OTHER:
            self.systems[side].read_events()
            self.systems[side].clear_events()
            self._follow_merges(side)
        records = {side: {r["id"]: r for r in self._fetch_all(side)} for side in OTHER}
        self._copy_deletes(records)
        for link in self.links:
            crm, billing = (records[side][link.ids[side]] for side in OTHER)
            self._update_pair(link, crm, billing)
        self._link_or_copy_new(records)

    # --- Talking to the two systems ---

    def _fetch_all(self, side: str) -> list[Record]:
        records, cursor = [], 0
        while cursor is not None:
            page, cursor = self.systems[side].list_page(cursor)
            records += page
        return records

    def _send(self, write: Any, *args: Any) -> Any:
        for wait in RETRY_WAITS:
            try:
                return write(*args)
            except RateLimitError:
                self.sleep(wait)
        return write(*args)

    # --- Merges and deletes ---

    def _find(self, side: str, record_id: str) -> Link | None:
        return next((link for link in self.links if link.ids[side] == record_id), None)

    def _follow_merges(self, side: str) -> None:
        system, other = self.systems[side], self.systems[OTHER[side]]
        for merge in system.list_merges():
            keep = system.get(merge["keep_id"])
            dropped = self._find(side, merge["drop_id"])
            if keep is None:
                continue
            drop_copy = other.get(dropped.ids[OTHER[side]]) if dropped else None
            opted_out = merge["dropped_opted_out"] or (drop_copy and drop_copy["opted_out"])
            if opted_out and not keep["opted_out"]:
                self._send(system.sync_update, keep["id"], {"opted_out": True})
            if dropped is None:
                continue
            kept = self._find(side, keep["id"])
            if kept is None:
                dropped.ids[side] = keep["id"]  # The old copy now belongs to the survivor.
                continue
            if drop_copy and other.get(kept.ids[OTHER[side]]):
                self._send(other.sync_merge, kept.ids[OTHER[side]], drop_copy["id"])
            self.links.remove(dropped)

    def _copy_deletes(self, records: dict[str, dict[str, Record]]) -> None:
        for side, other in OTHER.items():
            gone = [link for link in self.links if link.ids[side] not in records[side]]
            # The brake: an empty or much shorter list is more likely a fault than a wish.
            if gone and (not records[side] or len(gone) > MAX_DELETES_PER_RUN):
                raise SyncStopped(f"{len(gone)} contacts vanished from {side}. Ask a person.")
            for link in gone:
                if link.ids[other] in records[other]:
                    self._send(self.systems[other].sync_delete, link.ids[other])
                    del records[other][link.ids[other]]
                self.links.remove(link)

    # --- Edits ---

    def _agree(self, field: str, crm: Record, billing: Record, last: Record | None) -> Any:
        """Decide the one value both sides should have."""
        ours, theirs = clean(field, crm[field]), clean(field, billing[field])
        if field == "opted_out":
            return ours or theirs  # To undo an opt-out, a person has to change both sides.
        if last is None:  # First meeting: a filled-in value beats a blank one.
            return newest(field, crm, billing) if ours and theirs else ours or theirs
        if theirs == last[field]:
            return ours
        if ours == last[field]:
            return theirs
        return newest(field, crm, billing)

    def _update_pair(self, link: Link, crm: Record, billing: Record) -> None:
        agreed = {f: self._agree(f, crm, billing, link.last or None) for f in SYNC_FIELDS}
        for side, record in (("crm", crm), ("billing", billing)):
            changes = {f: v for f, v in agreed.items() if clean(f, record[f]) != v}
            if changes:
                self._send(self.systems[side].sync_update, record["id"], changes)
        link.last = agreed

    # --- New contacts ---

    def _link_or_copy_new(self, records: dict[str, dict[str, Record]]) -> None:
        new: dict[str, dict[str, list[Record]]] = {}
        for side in OTHER:
            linked = {link.ids[side] for link in self.links}
            for record in records[side].values():
                if record["id"] not in linked:
                    email = clean("email", record["email"])
                    new.setdefault(email, {"crm": [], "billing": []})[side].append(record)
        self.needs_a_person = []
        for email, found in new.items():
            crm, billing = found["crm"], found["billing"]
            if email and len(crm) == len(billing) == 1:
                link = Link({"crm": crm[0]["id"], "billing": billing[0]["id"]}, {})
                self._update_pair(link, crm[0], billing[0])
                self.links.append(link)
            elif email and crm and billing:
                self.needs_a_person.append(email)  # Never guess who is who.
            else:  # Nobody to match. A blank email never matches anybody.
                for side in OTHER:
                    for record in found[side]:
                        self._copy(side, record)

    def _copy(self, side: str, record: Record) -> None:
        values = {f: clean(f, record[f]) for f in SYNC_FIELDS}
        # If this times out, the run stops. The next one finds the saved copy by email.
        copy_id = self._send(self.systems[OTHER[side]].sync_create, values)
        self.links.append(Link({side: record["id"], OTHER[side]: copy_id}, values))
