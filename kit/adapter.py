"""Tiny adapter contract between the test scenarios and any two-way CRM sync.

WARNING: Run this test kit against dedicated test accounts only, never live
customer data. Scenarios create, edit, merge and delete contacts.
"""
from dataclasses import dataclass
from typing import Any

SIDES = ("crm", "billing")


class NotSupported(Exception):
    """Raised when an adapter cannot perform a test control.

    The runner turns this into COULDN'T CHECK rather than PASS or FAIL.
    """


class SyncTimeoutError(Exception):
    """Raised when a remote write saved the record but timed out before replying."""


class RateLimitError(Exception):
    """Raised when a remote system rejects a write with a rate limit error."""


class SimulatedCrash(Exception):
    """Raised to simulate the sync process crashing mid-batch."""


@dataclass
class SyncStats:
    """Counts reported by one sync run.

    Leave counts as None if your adapter cannot observe write counts on each side.
    """

    writes_to_crm: int | None = None
    writes_to_billing: int | None = None


def validate_side(side: str) -> str:
    """Confirm side is 'crm' or 'billing'."""
    if side not in SIDES:
        raise ValueError(f"Unknown side {side!r}. Expected 'crm' or 'billing'.")
    return side


class SyncAdapter:
    """Base class for connecting a two-way sync to the test kit.

    Subclass this and implement the six core methods (reset, create, update,
    delete, list_records, run_sync). Implement the optional control methods
    (set_time, advance_time, merge, replay_events, inject_failure) when your
    test environment supports them. Any control left unimplemented raises
    NotSupported so the kit marks those scenarios COULDN'T CHECK.
    """

    name: str = "custom"

    # --- Core methods (required) ---

    def reset(self) -> None:
        """Clear test records and sync state before a scenario starts."""
        raise NotImplementedError("Subclasses must implement reset()")

    def create(self, side: str, fields: dict[str, Any]) -> str:
        """Create a contact on 'crm' or 'billing' and return its record ID."""
        raise NotImplementedError("Subclasses must implement create()")

    def update(self, side: str, record_id: str, fields: dict[str, Any]) -> None:
        """Update only the keys present in fields on record_id.

        An omitted key means untouched. A key set to "" means explicitly emptied.
        """
        raise NotImplementedError("Subclasses must implement update()")

    def delete(self, side: str, record_id: str) -> None:
        """Delete record_id on 'crm' or 'billing'."""
        raise NotImplementedError("Subclasses must implement delete()")

    def list_records(self, side: str) -> list[dict[str, Any]]:
        """Return all active contacts on 'crm' or 'billing'."""
        raise NotImplementedError("Subclasses must implement list_records()")

    def run_sync(self) -> SyncStats:
        """Run one sync cycle (or wait for webhooks to settle) and return SyncStats."""
        raise NotImplementedError("Subclasses must implement run_sync()")

    # --- Optional test controls (raise NotSupported when unavailable) ---

    def set_time(self, side: str, iso_timestamp: str) -> None:
        """Set the clock and time zone offset for one side."""
        raise NotSupported(f"adapter cannot set the clock on {side}")

    def advance_time(self, seconds: int) -> None:
        """Move both sides' clocks forward by the given number of seconds."""
        raise NotSupported("adapter cannot control clocks between edits")

    def merge(self, side: str, keep_id: str, drop_id: str) -> None:
        """Merge drop_id into keep_id on one side."""
        raise NotSupported(f"adapter cannot merge two contacts on {side}")

    def replay_events(self, side: str, mode: str) -> None:
        """Control event delivery from one side: 'duplicate', 'reverse' or 'echo'."""
        raise NotSupported(f"adapter cannot control event delivery ({mode}) on {side}")

    def inject_failure(
        self, side: str, kind: str, after: int = 0, count: int = 1
    ) -> None:
        """Inject a write failure on one side: 'timeout_after_save', 'rate_limit' or 'crash'."""
        raise NotSupported(f"adapter cannot force failure ({kind}) on {side}")
