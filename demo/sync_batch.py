"""Stand-in sync 3: checks both lists on a schedule, with common mistakes.

DEMO ONLY. The mistakes are there on purpose.

What it gets right:
- Reads current contacts and never reads change notices
- Compares UTC timestamps on same-field edits
- Checks whether values changed before writing

Common mistakes left in on purpose:
- Fetches only page 1 (50 contacts) and forgets pagination
- Record-level last-write-wins (overwrites unrelated fields and loses to clock skew)
- Resurrects contacts deleted on one side when the other side is edited
- Ignores deletes and merges, skips empty strings, and overwrites opt-out with False
- Advances its watermark past rate-limited records and checkpoints links only at the end
"""
from datetime import datetime
from typing import Any

from kit.adapter import RateLimitError

from .systems import ContactSystem, SYNC_FIELDS, parse_utc


class BatchSync:
    """Naive polling sync demonstrating common batch-job pitfalls."""

    def __init__(self, crm: ContactSystem, billing: ContactSystem) -> None:
        self.crm = crm
        self.billing = billing
        self.reset()

    def reset(self) -> None:
        self.crm_to_bill: dict[str, str] = {}
        self.bill_to_crm: dict[str, str] = {}
        self.last_synced_at: datetime | None = None

    def _is_changed_since_watermark(self, rec: dict[str, Any]) -> bool:
        if self.last_synced_at is None:
            return True
        return parse_utc(rec["updated_at"]) > self.last_synced_at

    def _bump(self, current: datetime | None, ts: datetime) -> datetime:
        if current is None or ts > current:
            return ts
        return current

    def run_sync(self) -> None:
        # Common mistake: fetch only page 1 and ignore the pagination cursor.
        crm_recs, _ = self.crm.list_page(cursor=0)
        bill_recs, _ = self.billing.list_page(cursor=0)
        crm_by_id = {r["id"]: r for r in crm_recs}
        bill_by_id = {r["id"]: r for r in bill_recs}

        new_links: list[tuple[str, str]] = []
        max_seen = self.last_synced_at

        # 1. Reconcile already-linked pairs.
        for cid, bid in list(self.crm_to_bill.items()):
            c = crm_by_id.get(cid)
            b = bill_by_id.get(bid)
            if c is None and b is not None:
                # Common mistake: if CRM deleted it while billing edited it, recreate on CRM.
                if self._is_changed_since_watermark(b):
                    recreated_id = self.crm.sync_create(
                        {f: b[f] for f in SYNC_FIELDS}
                    )
                    new_links.append((recreated_id, bid))
                    max_seen = self._bump(max_seen, parse_utc(b["updated_at"]))
                continue
            if c is None or b is None:
                continue

            c_ts = parse_utc(c["updated_at"])
            b_ts = parse_utc(b["updated_at"])
            max_seen = self._bump(max_seen, max(c_ts, b_ts))

            if all(c[f] == b[f] for f in SYNC_FIELDS):
                continue

            # Common mistake: record-level last-write-wins, skipping blank text fields.
            if c_ts >= b_ts:
                patch = {f: c[f] for f in SYNC_FIELDS if c[f] != ""}
                try:
                    self.billing.sync_update(bid, patch)
                except RateLimitError:
                    continue
            else:
                patch = {f: b[f] for f in SYNC_FIELDS if b[f] != ""}
                try:
                    self.crm.sync_update(cid, patch)
                except RateLimitError:
                    continue

        # 2. Push unlinked CRM records to billing (no email lookup before create).
        for c in crm_recs:
            cid = c["id"]
            if cid in self.crm_to_bill:
                continue
            if not self._is_changed_since_watermark(c):
                continue
            max_seen = self._bump(max_seen, parse_utc(c["updated_at"]))
            try:
                bid = self.billing.sync_create({f: c[f] for f in SYNC_FIELDS})
            except RateLimitError:
                # Common mistake: skip rate-limited records while still advancing watermark.
                continue
            new_links.append((cid, bid))

        # 3. Push unlinked billing records to CRM.
        newly_linked_bill = {bid for _, bid in new_links}
        for b in bill_recs:
            bid = b["id"]
            if bid in self.bill_to_crm or bid in newly_linked_bill:
                continue
            if not self._is_changed_since_watermark(b):
                continue
            max_seen = self._bump(max_seen, parse_utc(b["updated_at"]))
            try:
                cid = self.crm.sync_create({f: b[f] for f in SYNC_FIELDS})
            except RateLimitError:
                continue
            new_links.append((cid, bid))

        # Common mistake: save links and watermark only at the end of the whole run.
        for cid, bid in new_links:
            self.crm_to_bill[cid] = bid
            self.bill_to_crm[bid] = cid
        self.last_synced_at = max_seen
