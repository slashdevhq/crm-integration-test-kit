"""Two made-up in-memory contact systems (a CRM and a billing tool).

Supports pagination (50 contacts per page), timezone-aware clocks, an event queue
with replay controls, merges, deletes and fault injection for testing syncs.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Any

from kit.adapter import RateLimitError, SimulatedCrash, SyncTimeoutError

SYNC_FIELDS = ("email", "name", "phone", "company", "opted_out")
DEFAULT_START = datetime(2026, 6, 15, 10, 0, 0, tzinfo=timezone.utc)


def parse_utc(iso_timestamp: str) -> datetime:
    """Parse an ISO 8601 timestamp with offset into UTC."""
    dt = datetime.fromisoformat(iso_timestamp.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError(f"Timestamp must include a time zone offset: {iso_timestamp!r}")
    return dt.astimezone(timezone.utc)


class ContactSystem:
    """Small in-memory contact store representing either the CRM or billing tool."""

    def __init__(self, name: str, prefix: str, page_size: int = 50) -> None:
        self.name = name
        self.prefix = prefix
        self.page_size = page_size
        self.reset()

    def reset(self) -> None:
        self.now: datetime = DEFAULT_START
        self._seq: int = 0
        self._event_seq: int = 0
        self._records: dict[str, dict[str, Any]] = {}
        self._deleted: dict[str, dict[str, Any]] = {}
        self._merged: dict[str, dict[str, Any]] = {}
        self._pending_events: list[dict[str, Any]] = []
        self._last_user_event: dict[str, Any] | None = None
        self._last_sync_event: dict[str, Any] | None = None
        self._sync_writes: int = 0
        self._faults: dict[str, dict[str, int]] = {}

    # --- Clock controls ---

    def set_time(self, iso_timestamp: str) -> None:
        dt = datetime.fromisoformat(iso_timestamp.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            raise ValueError(f"Timestamp must include a time zone offset: {iso_timestamp!r}")
        self.now = dt

    def advance_time(self, seconds: int) -> None:
        self.now = self.now + timedelta(seconds=seconds)

    # --- Fault injection ---

    def inject_failure(self, kind: str, after: int = 0, count: int = 1) -> None:
        if kind not in ("timeout_after_save", "rate_limit", "crash"):
            raise ValueError(f"Unknown failure kind: {kind!r}")
        if after < 0 or count < 0:
            raise ValueError("after and count must be non-negative")
        self._faults[kind] = {"after": after, "remaining": count}

    def _consume_fault(self, kind: str) -> bool:
        fault = self._faults.get(kind)
        if not fault or fault["remaining"] <= 0:
            return False
        if fault["after"] > 0:
            fault["after"] -= 1
            return False
        fault["remaining"] -= 1
        return True

    def _check_pre_write_faults(self) -> None:
        if self._consume_fault("rate_limit"):
            raise RateLimitError(f"{self.name} returned 429 Too Many Requests")
        if self._consume_fault("crash"):
            raise SimulatedCrash(f"sync process crashed while writing to {self.name}")

    def _check_post_write_faults(self) -> None:
        if self._consume_fault("timeout_after_save"):
            raise SyncTimeoutError(
                f"{self.name} timed out before replying (record was already saved)"
            )

    # --- Internal record helpers ---

    def _next_id(self) -> str:
        self._seq += 1
        return f"{self.prefix}-{self._seq:04d}"

    def _next_event_id(self) -> str:
        self._event_seq += 1
        return f"{self.name}-evt-{self._event_seq:04d}"

    def _make_record(self, record_id: str, fields: dict[str, Any]) -> dict[str, Any]:
        ts = self.now.isoformat()
        rec: dict[str, Any] = {
            "id": record_id,
            "email": str(fields.get("email", "")),
            "name": str(fields.get("name", "")),
            "phone": str(fields.get("phone", "")),
            "company": str(fields.get("company", "")),
            "opted_out": bool(fields.get("opted_out", False)),
            "updated_at": ts,
            "field_updated_at": {f: ts for f in SYNC_FIELDS},
        }
        return rec

    def _apply_create(
        self, fields: dict[str, Any], actor: str, sync_tag: str | None = None
    ) -> tuple[str, dict[str, Any]]:
        record_id = self._next_id()
        rec = self._make_record(record_id, fields)
        self._records[record_id] = rec
        event = {
            "event_id": self._next_event_id(),
            "kind": "create",
            "side": self.name,
            "record_id": record_id,
            "fields": {f: rec[f] for f in SYNC_FIELDS},
            "at": rec["updated_at"],
            "actor": actor,
            "sync_tag": sync_tag,
        }
        return record_id, event

    def _apply_update(
        self,
        record_id: str,
        fields: dict[str, Any],
        actor: str,
        sync_tag: str | None = None,
    ) -> dict[str, Any]:
        if record_id not in self._records:
            raise KeyError(f"{self.name} record {record_id!r} not found")
        rec = self._records[record_id]
        ts = self.now.isoformat()
        applied: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in SYNC_FIELDS:
                continue
            clean = bool(value) if key == "opted_out" else str(value)
            rec[key] = clean
            rec["field_updated_at"][key] = ts
            applied[key] = clean
        rec["updated_at"] = ts
        event = {
            "event_id": self._next_event_id(),
            "kind": "update",
            "side": self.name,
            "record_id": record_id,
            "fields": applied,
            "at": ts,
            "actor": actor,
            "sync_tag": sync_tag,
        }
        return event

    def _apply_delete(
        self, record_id: str, actor: str, sync_tag: str | None = None
    ) -> dict[str, Any]:
        rec = self._records.pop(record_id, None)
        ts = self.now.isoformat()
        self._deleted[record_id] = {
            "id": record_id,
            "email": rec["email"] if rec else "",
            "deleted_at": ts,
        }
        event = {
            "event_id": self._next_event_id(),
            "kind": "delete",
            "side": self.name,
            "record_id": record_id,
            "fields": {},
            "at": ts,
            "actor": actor,
            "sync_tag": sync_tag,
        }
        return event

    def _apply_merge(
        self,
        keep_id: str,
        drop_id: str,
        actor: str,
        sync_tag: str | None = None,
    ) -> dict[str, Any]:
        if keep_id not in self._records or drop_id not in self._records:
            raise KeyError(
                f"Cannot merge {drop_id!r} into {keep_id!r} on {self.name}: missing record"
            )
        if keep_id == drop_id:
            raise ValueError("Cannot merge a contact into itself")
        keep = self._records[keep_id]
        drop = self._records.pop(drop_id)
        ts = self.now.isoformat()
        for field in ("name", "phone", "company"):
            if not keep[field] and drop[field]:
                keep[field] = drop[field]
                keep["field_updated_at"][field] = ts
        if drop["opted_out"] and not keep["opted_out"]:
            keep["opted_out"] = True
            keep["field_updated_at"]["opted_out"] = ts
        keep["updated_at"] = ts
        self._merged[drop_id] = {
            "keep_id": keep_id,
            "drop_id": drop_id,
            "at": ts,
        }
        event = {
            "event_id": self._next_event_id(),
            "kind": "merge",
            "side": self.name,
            "record_id": keep_id,
            "keep_id": keep_id,
            "drop_id": drop_id,
            "fields": {f: keep[f] for f in SYNC_FIELDS},
            "at": ts,
            "actor": actor,
            "sync_tag": sync_tag,
        }
        return event

    # --- User / test-harness mutations ---

    def user_create(self, fields: dict[str, Any]) -> str:
        record_id, event = self._apply_create(fields, actor="user")
        self._pending_events.append(event)
        self._last_user_event = deepcopy(event)
        return record_id

    def user_update(self, record_id: str, fields: dict[str, Any]) -> None:
        event = self._apply_update(record_id, fields, actor="user")
        self._pending_events.append(event)
        self._last_user_event = deepcopy(event)

    def user_delete(self, record_id: str) -> None:
        event = self._apply_delete(record_id, actor="user")
        self._pending_events.append(event)
        self._last_user_event = deepcopy(event)

    def user_merge(self, keep_id: str, drop_id: str) -> None:
        event = self._apply_merge(keep_id, drop_id, actor="user")
        self._pending_events.append(event)
        self._last_user_event = deepcopy(event)

    # --- Sync write API (subject to fault injection and write counting) ---

    def sync_create(
        self, fields: dict[str, Any], sync_tag: str | None = None
    ) -> str:
        self._check_pre_write_faults()
        record_id, event = self._apply_create(fields, actor="sync", sync_tag=sync_tag)
        self._sync_writes += 1
        self._last_sync_event = deepcopy(event)
        self._check_post_write_faults()
        return record_id

    def sync_update(
        self,
        record_id: str,
        fields: dict[str, Any],
        sync_tag: str | None = None,
    ) -> None:
        self._check_pre_write_faults()
        event = self._apply_update(record_id, fields, actor="sync", sync_tag=sync_tag)
        self._sync_writes += 1
        self._last_sync_event = deepcopy(event)
        self._check_post_write_faults()

    def sync_delete(
        self, record_id: str, sync_tag: str | None = None
    ) -> None:
        self._check_pre_write_faults()
        event = self._apply_delete(record_id, actor="sync", sync_tag=sync_tag)
        self._sync_writes += 1
        self._last_sync_event = deepcopy(event)
        self._check_post_write_faults()

    def sync_merge(
        self, keep_id: str, drop_id: str, sync_tag: str | None = None
    ) -> None:
        self._check_pre_write_faults()
        event = self._apply_merge(keep_id, drop_id, actor="sync", sync_tag=sync_tag)
        self._sync_writes += 1
        self._last_sync_event = deepcopy(event)
        self._check_post_write_faults()

    # --- Event queue & replay controls ---

    def replay_events(self, mode: str) -> None:
        if mode == "duplicate":
            if self._last_user_event is None:
                raise RuntimeError(f"No user event available to duplicate on {self.name}")
            self._pending_events.append(deepcopy(self._last_user_event))
        elif mode == "reverse":
            self._pending_events.reverse()
        elif mode == "echo":
            if self._last_sync_event is None:
                raise RuntimeError(f"No sync write available to echo on {self.name}")
            echoed = deepcopy(self._last_sync_event)
            echoed["event_id"] = self._next_event_id()
            bumped = (self.now + timedelta(seconds=1)).isoformat()
            echoed["at"] = bumped
            rec = self._records.get(echoed["record_id"])
            if rec is not None:
                rec["updated_at"] = bumped
            self._pending_events.append(echoed)
        else:
            raise ValueError(f"Unknown replay mode: {mode!r}")

    def drain_events(self) -> list[dict[str, Any]]:
        events = deepcopy(self._pending_events)
        self._pending_events.clear()
        return events

    def peek_events(self) -> list[dict[str, Any]]:
        return deepcopy(self._pending_events)

    def clear_events(self) -> None:
        self._pending_events.clear()

    # --- Read API ---

    def list_all(self) -> list[dict[str, Any]]:
        return [deepcopy(r) for r in self._records.values()]

    def list_page(
        self, cursor: int = 0, limit: int | None = None
    ) -> tuple[list[dict[str, Any]], int | None]:
        size = self.page_size if limit is None else min(limit, self.page_size)
        if size <= 0:
            raise ValueError("limit must be positive")
        all_recs = list(self._records.values())
        chunk = [deepcopy(r) for r in all_recs[cursor : cursor + size]]
        next_cursor = cursor + size if cursor + size < len(all_recs) else None
        return chunk, next_cursor

    def get(self, record_id: str) -> dict[str, Any] | None:
        rec = self._records.get(record_id)
        return deepcopy(rec) if rec is not None else None

    def is_deleted(self, record_id: str) -> bool:
        return record_id in self._deleted

    def list_merges(self) -> list[dict[str, Any]]:
        return [deepcopy(m) for m in self._merged.values()]

    @property
    def sync_writes(self) -> int:
        return self._sync_writes

    def reset_write_counter(self) -> None:
        self._sync_writes = 0
