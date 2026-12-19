"""Stand-in sync 1: a careful two-way sync designed to handle all 15 scenarios.

Key guards:
- Event deduplication by event_id and out-of-order rejection by UTC timestamp
- Echo filtering by sync_tag and 3-way comparison against last-synced field values
- Full pagination on both sides
- Normalized email matching before creating (prevents duplicates on initial match,
  timeout after save, and crash recovery)
- Per-record link checkpointing and bounded retries on rate limits
- Tombstones for deletes, merge propagation, and one-way opt-out latching
"""
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from kit.adapter import RateLimitError, SyncTimeoutError

from .systems import ContactSystem, SYNC_FIELDS, parse_utc

MAX_RATE_LIMIT_RETRIES = 4


def norm_email(email: Any) -> str:
    return str(email or "").strip().lower()


@dataclass
class Link:
    crm_id: str
    billing_id: str
    base: dict[str, Any]
    opted_out_locked: bool = False


class CarefulSync:
    """Two-way sync between a CRM and billing system with full safety guards."""

    SYNC_TAG = "careful-sync-v1"

    def __init__(self, crm: ContactSystem, billing: ContactSystem) -> None:
        self.crm = crm
        self.billing = billing
        self.reset()

    def reset(self) -> None:
        self.links: list[Link] = []
        self.processed_events: set[str] = set()
        self.seen_field_times: dict[tuple[str, str, str], datetime] = {}
        self.tombstoned_ids: set[tuple[str, str]] = set()
        self.merged_drop_ids: set[tuple[str, str]] = set()
        self.dropped_stale_events: int = 0

    def _fetch_all(self, system: ContactSystem) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        cursor: int | None = 0
        while cursor is not None:
            page, cursor = system.list_page(cursor=cursor)
            records.extend(page)
        return records

    def _find_link(self, side: str, record_id: str) -> Link | None:
        for link in self.links:
            if side == "crm" and link.crm_id == record_id:
                return link
            if side == "billing" and link.billing_id == record_id:
                return link
        return None

    def _remove_link(self, link: Link) -> None:
        if link in self.links:
            self.links.remove(link)

    def _call_with_retry(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        for attempt in range(MAX_RATE_LIMIT_RETRIES):
            try:
                return fn(*args, **kwargs)
            except RateLimitError:
                if attempt == MAX_RATE_LIMIT_RETRIES - 1:
                    raise

    def _process_events(self) -> None:
        events = self.crm.drain_events() + self.billing.drain_events()
        for event in events:
            eid = event["event_id"]
            if eid in self.processed_events:
                continue
            self.processed_events.add(eid)

            if event.get("actor") == "sync" or event.get("sync_tag") == self.SYNC_TAG:
                continue

            side = event["side"]
            other_side = "billing" if side == "crm" else "crm"
            other_sys = self.billing if side == "crm" else self.crm
            kind = event["kind"]

            if kind == "merge":
                self._handle_merge_event(side, event["keep_id"], event["drop_id"], other_sys)
            elif kind == "delete":
                self._handle_delete_event(side, event["record_id"], other_side, other_sys)
            elif kind == "update":
                event_time = parse_utc(event["at"])
                for field in event.get("fields", {}):
                    key = (side, event["record_id"], field)
                    prev = self.seen_field_times.get(key)
                    if prev is not None and event_time < prev:
                        self.dropped_stale_events += 1
                    else:
                        self.seen_field_times[key] = event_time

    def _handle_merge_event(
        self, side: str, keep_id: str, drop_id: str, other_sys: ContactSystem
    ) -> None:
        self.merged_drop_ids.add((side, drop_id))
        keep_link = self._find_link(side, keep_id)
        drop_link = self._find_link(side, drop_id)
        if keep_link and drop_link and keep_link is not drop_link:
            other_keep = keep_link.billing_id if side == "crm" else keep_link.crm_id
            other_drop = drop_link.billing_id if side == "crm" else drop_link.crm_id
            if other_sys.get(other_keep) and other_sys.get(other_drop):
                self._call_with_retry(
                    other_sys.sync_merge, other_keep, other_drop, sync_tag=self.SYNC_TAG
                )
            elif other_sys.get(other_drop):
                self._call_with_retry(
                    other_sys.sync_delete, other_drop, sync_tag=self.SYNC_TAG
                )
            self._remove_link(drop_link)
        elif drop_link:
            other_drop = drop_link.billing_id if side == "crm" else drop_link.crm_id
            if other_sys.get(other_drop):
                self._call_with_retry(
                    other_sys.sync_delete, other_drop, sync_tag=self.SYNC_TAG
                )
            self._remove_link(drop_link)

    def _handle_delete_event(
        self,
        side: str,
        record_id: str,
        other_side: str,
        other_sys: ContactSystem,
    ) -> None:
        self.tombstoned_ids.add((side, record_id))
        link = self._find_link(side, record_id)
        if link is None:
            return
        other_id = link.billing_id if side == "crm" else link.crm_id
        self.tombstoned_ids.add((other_side, other_id))
        if other_sys.get(other_id) is not None:
            self._call_with_retry(
                other_sys.sync_delete, other_id, sync_tag=self.SYNC_TAG
            )
        self._remove_link(link)

    def _reconcile_linked(
        self, crm_by_id: dict[str, dict[str, Any]], bill_by_id: dict[str, dict[str, Any]]
    ) -> None:
        for link in list(self.links):
            c = crm_by_id.get(link.crm_id)
            b = bill_by_id.get(link.billing_id)
            if c is None and b is None:
                self._remove_link(link)
                continue
            if c is None and b is not None:
                self.tombstoned_ids.add(("crm", link.crm_id))
                self.tombstoned_ids.add(("billing", link.billing_id))
                self._call_with_retry(
                    self.billing.sync_delete, link.billing_id, sync_tag=self.SYNC_TAG
                )
                bill_by_id.pop(link.billing_id, None)
                self._remove_link(link)
                continue
            if b is None and c is not None:
                self.tombstoned_ids.add(("crm", link.crm_id))
                self.tombstoned_ids.add(("billing", link.billing_id))
                self._call_with_retry(
                    self.crm.sync_delete, link.crm_id, sync_tag=self.SYNC_TAG
                )
                crm_by_id.pop(link.crm_id, None)
                self._remove_link(link)
                continue

            assert c is not None and b is not None
            crm_patch: dict[str, Any] = {}
            bill_patch: dict[str, Any] = {}
            new_base = dict(link.base)

            for field in SYNC_FIELDS:
                c_val = c[field]
                b_val = b[field]
                base_val = link.base[field]

                if field == "opted_out":
                    if c_val or b_val or link.opted_out_locked:
                        link.opted_out_locked = True
                        if not c_val:
                            crm_patch["opted_out"] = True
                        if not b_val:
                            bill_patch["opted_out"] = True
                        new_base["opted_out"] = True
                    continue

                if field == "email":
                    c_changed = norm_email(c_val) != norm_email(base_val)
                    b_changed = norm_email(b_val) != norm_email(base_val)
                    same_now = norm_email(c_val) == norm_email(b_val)
                else:
                    c_changed = c_val != base_val
                    b_changed = b_val != base_val
                    same_now = c_val == b_val

                if same_now:
                    new_base[field] = norm_email(c_val) if field == "email" else c_val
                    continue

                if c_changed and not b_changed:
                    winner = norm_email(c_val) if field == "email" else c_val
                    bill_patch[field] = winner
                    new_base[field] = winner
                elif b_changed and not c_changed:
                    winner = norm_email(b_val) if field == "email" else b_val
                    crm_patch[field] = winner
                    new_base[field] = winner
                else:
                    c_ts = parse_utc(c["field_updated_at"].get(field, c["updated_at"]))
                    b_ts = parse_utc(b["field_updated_at"].get(field, b["updated_at"]))
                    if b_ts > c_ts:
                        winner = norm_email(b_val) if field == "email" else b_val
                        crm_patch[field] = winner
                        new_base[field] = winner
                    else:
                        winner = norm_email(c_val) if field == "email" else c_val
                        bill_patch[field] = winner
                        new_base[field] = winner

            if crm_patch:
                self._call_with_retry(
                    self.crm.sync_update, link.crm_id, crm_patch, sync_tag=self.SYNC_TAG
                )
            if bill_patch:
                self._call_with_retry(
                    self.billing.sync_update,
                    link.billing_id,
                    bill_patch,
                    sync_tag=self.SYNC_TAG,
                )
            link.base = new_base

    def _link_existing_pair(self, c: dict[str, Any], b: dict[str, Any]) -> Link:
        """Link two unlinked records that share the same normalized email."""
        crm_patch: dict[str, Any] = {}
        bill_patch: dict[str, Any] = {}
        base: dict[str, Any] = {}

        clean_email = norm_email(c["email"])
        if c["email"] != clean_email:
            crm_patch["email"] = clean_email
        if b["email"] != clean_email:
            bill_patch["email"] = clean_email
        base["email"] = clean_email

        for field in ("name", "phone", "company"):
            c_val, b_val = c[field], b[field]
            if c_val == b_val:
                base[field] = c_val
            elif c_val and not b_val:
                bill_patch[field] = c_val
                base[field] = c_val
            elif b_val and not c_val:
                crm_patch[field] = b_val
                base[field] = b_val
            else:
                c_ts = parse_utc(c["field_updated_at"].get(field, c["updated_at"]))
                b_ts = parse_utc(b["field_updated_at"].get(field, b["updated_at"]))
                if b_ts > c_ts:
                    crm_patch[field] = b_val
                    base[field] = b_val
                else:
                    bill_patch[field] = c_val
                    base[field] = c_val

        opted = bool(c["opted_out"] or b["opted_out"])
        if opted and not c["opted_out"]:
            crm_patch["opted_out"] = True
        if opted and not b["opted_out"]:
            bill_patch["opted_out"] = True
        base["opted_out"] = opted

        if crm_patch:
            self._call_with_retry(
                self.crm.sync_update, c["id"], crm_patch, sync_tag=self.SYNC_TAG
            )
        if bill_patch:
            self._call_with_retry(
                self.billing.sync_update, b["id"], bill_patch, sync_tag=self.SYNC_TAG
            )

        link = Link(
            crm_id=c["id"],
            billing_id=b["id"],
            base=base,
            opted_out_locked=opted,
        )
        self.links.append(link)
        return link

    def _create_counterpart(
        self,
        source_side: str,
        source_rec: dict[str, Any],
        target_sys: ContactSystem,
    ) -> Link | None:
        clean_email = norm_email(source_rec["email"])
        payload = {
            "email": clean_email,
            "name": source_rec["name"],
            "phone": source_rec["phone"],
            "company": source_rec["company"],
            "opted_out": bool(source_rec["opted_out"]),
        }
        try:
            new_id = self._call_with_retry(
                target_sys.sync_create, payload, sync_tag=self.SYNC_TAG
            )
        except SyncTimeoutError:
            # Check whether the remote side actually saved before timing out.
            for rec in self._fetch_all(target_sys):
                if norm_email(rec["email"]) == clean_email:
                    new_id = rec["id"]
                    break
            else:
                raise

        if source_side == "crm":
            link = Link(
                crm_id=source_rec["id"],
                billing_id=new_id,
                base=dict(payload),
                opted_out_locked=bool(payload["opted_out"]),
            )
        else:
            link = Link(
                crm_id=new_id,
                billing_id=source_rec["id"],
                base=dict(payload),
                opted_out_locked=bool(payload["opted_out"]),
            )
        self.links.append(link)
        return link

    def run_sync(self) -> None:
        self._process_events()

        crm_all = self._fetch_all(self.crm)
        bill_all = self._fetch_all(self.billing)
        crm_by_id = {r["id"]: r for r in crm_all}
        bill_by_id = {r["id"]: r for r in bill_all}

        self._reconcile_linked(crm_by_id, bill_by_id)

        linked_crm = {link.crm_id for link in self.links}
        linked_bill = {link.billing_id for link in self.links}

        unlinked_bill_by_email: dict[str, dict[str, Any]] = {}
        for b in bill_by_id.values():
            if b["id"] not in linked_bill and ("billing", b["id"]) not in self.tombstoned_ids:
                key = norm_email(b["email"])
                if key and key not in unlinked_bill_by_email:
                    unlinked_bill_by_email[key] = b

        for c in crm_all:
            cid = c["id"]
            if cid in linked_crm or ("crm", cid) in self.tombstoned_ids:
                continue
            if ("crm", cid) in self.merged_drop_ids:
                continue
            email_key = norm_email(c["email"])
            existing_b = unlinked_bill_by_email.pop(email_key, None) if email_key else None
            if existing_b is not None:
                self._link_existing_pair(c, existing_b)
                linked_crm.add(cid)
                linked_bill.add(existing_b["id"])
            else:
                link = self._create_counterpart("crm", c, self.billing)
                if link is not None:
                    linked_crm.add(link.crm_id)
                    linked_bill.add(link.billing_id)

        for b in bill_all:
            bid = b["id"]
            if bid in linked_bill or ("billing", bid) in self.tombstoned_ids:
                continue
            if ("billing", bid) in self.merged_drop_ids:
                continue
            link = self._create_counterpart("billing", b, self.crm)
            if link is not None:
                linked_crm.add(link.crm_id)
                linked_bill.add(link.billing_id)
