"""Stand-in sync 2: reacts to change notices (webhooks), with common mistakes.

DEMO ONLY. The mistakes are there on purpose.

What it gets right:
- Sends only the fields present in each update event (different-field edits merge)
- Processes every waiting create notice (a big first import copies every contact)

Common mistakes left in on purpose:
- No event deduplication or timestamp ordering
- No echo/loop filter on its own writes
- Ignores blank text fields (so clearing a phone never propagates)
- Ignores deletes and merges, and overwrites opt-out with newer False values
- Drops events that hit a rate limit, and replays unacked batches on timeout/crash
- Never matches existing contacts by normalized email
"""
from typing import Any

from kit.adapter import RateLimitError

from .systems import ContactSystem


class WebhookSync:
    """Naive event-driven sync demonstrating common webhook pitfalls."""

    def __init__(self, crm: ContactSystem, billing: ContactSystem) -> None:
        self.crm = crm
        self.billing = billing
        self.reset()

    def reset(self) -> None:
        self.crm_to_bill: dict[str, str] = {}
        self.bill_to_crm: dict[str, str] = {}

    def _apply_side_events(
        self,
        events: list[dict[str, Any]],
        source_side: str,
        target_sys: ContactSystem,
    ) -> list[tuple[str, str]]:
        new_links: list[tuple[str, str]] = []
        id_map = self.crm_to_bill if source_side == "crm" else self.bill_to_crm
        for event in events:
            kind = event["kind"]
            rec_id = event["record_id"]
            fields = event.get("fields", {})

            if kind == "create":
                try:
                    other_id = target_sys.sync_create(fields)
                except RateLimitError:
                    # Common mistake: catch 429, log it and drop the event.
                    continue
                if source_side == "crm":
                    new_links.append((rec_id, other_id))
                else:
                    new_links.append((other_id, rec_id))
            elif kind == "update":
                other_id = id_map.get(rec_id)
                if other_id is None:
                    # Check links created earlier in this same pass.
                    for cid, bid in new_links:
                        if source_side == "crm" and cid == rec_id:
                            other_id = bid
                            break
                        if source_side == "billing" and bid == rec_id:
                            other_id = cid
                            break
                if other_id is None:
                    continue
                # Common mistake: skip empty strings so clearing a field does nothing.
                patch = {k: v for k, v in fields.items() if v != ""}
                if not patch:
                    continue
                try:
                    target_sys.sync_update(other_id, patch)
                except RateLimitError:
                    continue
            # Common mistake: 'delete' and 'merge' events are ignored.
        return new_links

    def run_sync(self) -> None:
        crm_events = self.crm.read_events()
        bill_events = self.billing.read_events()

        new_links = self._apply_side_events(crm_events, "crm", self.billing)
        new_links.extend(self._apply_side_events(bill_events, "billing", self.crm))

        # Common mistake: only acknowledge events and save links after the whole pass finishes.
        for cid, bid in new_links:
            self.crm_to_bill[cid] = bid
            self.bill_to_crm[bid] = cid
        self.crm.clear_events()
        self.billing.clear_events()
