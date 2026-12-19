"""A made-up in-memory contact system, used once as the CRM and once as the billing tool.

It has pages of 50 contacts, a clock with a time zone, a queue of change notices, merges,
and failures the tests can force.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Any

from kit.adapter import (
    FIELDS as SYNC_FIELDS,
    Counter,
    RateLimitError,
    SimulatedCrash,
    SyncTimeoutError,
)

START = datetime(2026, 6, 15, 10, 0, 0, tzinfo=timezone.utc)


def parse_utc(iso_timestamp: str) -> datetime:
    """Read a timestamp with a time zone and convert it to UTC."""
    moment = datetime.fromisoformat(iso_timestamp)
    if moment.tzinfo is None:
        raise ValueError(f"Timestamp has no time zone: {iso_timestamp!r}")
    return moment.astimezone(timezone.utc)


class ContactSystem:
    def __init__(self, name: str, prefix: str, page_size: int = 50) -> None:
        self.name = name
        self.prefix = prefix
        self.page_size = page_size
        self.sync_writes = 0
        self._records: dict[str, dict[str, Any]] = {}
        self._last_number = 0
        self.reset_test_controls()

    def reset_test_controls(self) -> None:
        """Reset clock, notices, merge history and forced failures. Contacts stay."""
        self.now = START
        self._queue: list[dict[str, Any]] = []
        self._log: list[dict[str, Any]] = []
        self._last_event_number = 0
        self._merges: list[dict[str, Any]] = []
        self._faults: dict[str, dict[str, int]] = {}

    # --- Test controls ---

    def set_time(self, iso_timestamp: str) -> None:
        parse_utc(iso_timestamp)
        self.now = datetime.fromisoformat(iso_timestamp)

    def advance_time(self, seconds: int) -> None:
        self.now += timedelta(seconds=seconds)

    def inject_failure(self, kind: str, after: int = 0, count: int = 1) -> Counter:
        if kind not in ("timeout_after_save", "rate_limit", "crash", "empty_list"):
            raise ValueError(f"Unknown failure: {kind!r}")
        fault = {"after": after, "remaining": count, "fired": 0}
        self._faults[kind] = fault
        return lambda: fault["fired"]

    def _fails_now(self, kind: str) -> bool:
        fault = self._faults.get(kind)
        if fault is None or fault["remaining"] == 0:
            return False
        if fault["after"] > 0:
            fault["after"] -= 1
            return False
        fault["remaining"] -= 1
        fault["fired"] += 1
        return True

    def replay_events(self, mode: str) -> Counter:
        by = "sync" if mode == "echo" else "user"
        past = [e for e in self._log if e["actor"] == by]
        if mode == "reverse":
            self._queue.reverse()
            marked = self._queue
        elif mode == "duplicate":
            marked = [deepcopy(past[-1])]
        elif mode == "original":
            marked = [deepcopy(past[0])]
        elif mode == "echo":
            # Like many real tools: a new notice ID, and a fresh "last updated" time.
            stamp = (self.now + timedelta(seconds=1)).isoformat()
            marked = [{**deepcopy(past[-1]), "event_id": self._next_event_id(), "at": stamp}]
            if marked[0]["record_id"] in self._records:
                self._records[marked[0]["record_id"]]["updated_at"] = stamp
        else:
            raise ValueError(f"Unknown replay mode: {mode!r}")
        if mode != "reverse":
            self._queue += marked
        read = {"count": 0}
        for event in marked:
            event["read_counter"] = read
        return lambda: read["count"]

    # --- Changing contacts ---

    def _next_event_id(self) -> str:
        self._last_event_number += 1
        return f"{self.name}-evt-{self._last_event_number:04d}"

    def _announce(self, kind: str, record_id: str, fields: dict[str, Any], actor: str,
                  **extra: Any) -> None:
        event = {
            "event_id": self._next_event_id(), "kind": kind, "side": self.name,
            "record_id": record_id, "fields": fields, "at": self.now.isoformat(),
            "actor": actor, **extra,
        }
        self._log.append(event)
        if actor == "user":
            self._queue.append(deepcopy(event))

    def _create(self, fields: dict[str, Any], actor: str) -> str:
        self._last_number += 1
        record_id = f"{self.prefix}-{self._last_number:04d}"
        values = {f: fields.get(f, False if f == "opted_out" else "") for f in SYNC_FIELDS}
        stamp = self.now.isoformat()
        self._records[record_id] = {
            "id": record_id, **values, "updated_at": stamp,
            "field_updated_at": dict.fromkeys(SYNC_FIELDS, stamp),
        }
        self._announce("create", record_id, values, actor)
        return record_id

    def _update(self, record_id: str, fields: dict[str, Any], actor: str) -> None:
        record = self._records[record_id]
        record.update(fields)
        record["updated_at"] = self.now.isoformat()
        record["field_updated_at"].update(dict.fromkeys(fields, record["updated_at"]))
        self._announce("update", record_id, dict(fields), actor)

    def _delete(self, record_id: str, actor: str) -> None:
        del self._records[record_id]
        self._announce("delete", record_id, {}, actor)

    def _merge(self, keep_id: str, drop_id: str, actor: str) -> None:
        """Fill gaps from the dropped contact. Keeps the survivor's own opt-out setting,
        so it is up to the sync to carry an opt-out over."""
        keep, drop = self._records[keep_id], self._records[drop_id]
        gaps = {f: drop[f] for f in ("name", "phone", "company") if drop[f] and not keep[f]}
        self._merges.append(
            {"keep_id": keep_id, "drop_id": drop_id, "dropped_opted_out": drop["opted_out"]}
        )
        del self._records[drop_id]
        self._update(keep_id, gaps, actor)
        self._announce("merge", keep_id, gaps, actor, keep_id=keep_id, drop_id=drop_id)

    def user_create(self, fields: dict[str, Any]) -> str:
        return self._create(fields, "user")

    def user_update(self, record_id: str, fields: dict[str, Any]) -> None:
        self._update(record_id, fields, "user")

    def user_delete(self, record_id: str) -> None:
        self._delete(record_id, "user")

    def user_merge(self, keep_id: str, drop_id: str) -> None:
        self._merge(keep_id, drop_id, "user")

    # --- What a sync may call ---

    def _sync_write(self, write: Any, *args: Any) -> Any:
        if self._fails_now("rate_limit"):
            raise RateLimitError(f"{self.name}: too many requests")
        if self._fails_now("crash"):
            raise SimulatedCrash(f"sync died while writing to {self.name}")
        result = write(*args, "sync")
        self.sync_writes += 1
        if self._fails_now("timeout_after_save"):
            raise SyncTimeoutError(f"{self.name} saved the change but never answered")
        return result

    def sync_create(self, fields: dict[str, Any]) -> str:
        return self._sync_write(self._create, fields)

    def sync_update(self, record_id: str, fields: dict[str, Any]) -> None:
        self._sync_write(self._update, record_id, fields)

    def sync_delete(self, record_id: str) -> None:
        self._sync_write(self._delete, record_id)

    def sync_merge(self, keep_id: str, drop_id: str) -> None:
        self._sync_write(self._merge, keep_id, drop_id)

    def read_events(self) -> list[dict[str, Any]]:
        """Waiting change notices. They stay queued until clear_events()."""
        for event in self._queue:
            if "read_counter" in event:
                event["read_counter"]["count"] += 1
        return [
            {k: deepcopy(v) for k, v in e.items() if k != "read_counter"} for e in self._queue
        ]

    def clear_events(self) -> None:
        self._queue.clear()

    def list_page(self, cursor: int = 0) -> tuple[list[dict[str, Any]], int | None]:
        """One page of contacts, and where the next page starts (None at the end)."""
        if cursor == 0 and self._fails_now("empty_list"):
            return [], None
        rows = self.list_all()
        end = cursor + self.page_size
        return rows[cursor:end], end if end < len(rows) else None

    def list_merges(self) -> list[dict[str, Any]]:
        return deepcopy(self._merges)

    def get(self, record_id: str) -> dict[str, Any] | None:
        return deepcopy(self._records.get(record_id))

    def list_all(self) -> list[dict[str, Any]]:
        return deepcopy(list(self._records.values()))
