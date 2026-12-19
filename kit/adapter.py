"""The small class you fill in to connect the test kit to your own two-way sync.

WARNING: empty test accounts only, never live customer data. The scenarios
create, edit, merge and delete contacts, and your sync runs on both accounts.
"""
from dataclasses import dataclass
from typing import Any, Callable

SIDES = ("crm", "billing")
FIELDS = ("email", "name", "phone", "company", "opted_out")

# Called after the sync has run. Says how often something really happened.
Counter = Callable[[], int]


class NotSupported(Exception):
    """This adapter cannot do that. The runner reports COULDN'T CHECK."""


# run_sync() must turn your own tools' errors into these four types. The kit cannot
# know that, say, a ReadTimeout from your web library means "timed out".
class SyncTimeoutError(Exception):
    """A write timed out, so the sync does not know whether it was saved."""


class RateLimitError(Exception):
    """One side said "too many requests" and the sync gave up for now."""


class SimulatedCrash(Exception):
    """The sync process died part-way, because the test made it."""


class SyncStopped(Exception):
    """The sync refused to go on because something looked wrong.

    If a person has to release your sync afterwards, do that in the next run_sync().
    """


@dataclass
class SyncStats:
    """Writes made by one sync run. Leave as None if you cannot count them."""

    writes_to_crm: int | None = None
    writes_to_billing: int | None = None


class SyncAdapter:
    """Fill in the required methods. Add optional ones only if they really work."""

    name: str = "custom"

    # The runner reads this itself, then still checks both accounts are empty.
    I_CONFIRMED_BOTH_ACCOUNTS_ARE_EMPTY_TEST_ACCOUNTS: bool = False

    # --- Required ---

    def describe_account(self, side: str) -> str:
        """Say which account this is, read from the live connection if you can.

        Shown before the first write, so a person can spot the wrong account.
        """
        raise NotImplementedError

    def reset_sync_state(self) -> None:
        """Make the sync forget everything: links, queues, forced failures, test clocks.

        Do NOT delete contacts here. The kit removes its own.
        """
        raise NotImplementedError

    def create(self, side: str, fields: dict[str, Any]) -> str:
        """Create one contact and return its ID."""
        raise NotImplementedError

    def update(self, side: str, record_id: str, fields: dict[str, Any]) -> None:
        """Change only the keys in fields. A missing key is untouched; "" empties it."""
        raise NotImplementedError

    def delete(self, side: str, record_id: str) -> None:
        """Delete one contact. The kit only passes IDs of contacts it made."""
        raise NotImplementedError

    def list_records(self, side: str) -> list[dict[str, Any]]:
        """Return EVERY contact, from every page, with "id" and all five FIELDS.

        Never filter or remove duplicates: this list is how the kit notices that an
        account is not empty, and how it finds duplicates.
        """
        raise NotImplementedError

    def run_sync(self) -> SyncStats:
        """Run the sync once, wait until it has finished, and return SyncStats."""
        raise NotImplementedError

    # --- Optional. Each must return proof that it worked, or it doesn't count. ---

    def set_time(self, side: str, iso_timestamp: str) -> str:
        """Set one side's clock. Return the time that side now reports."""
        raise NotSupported("adapter cannot set the clocks")

    def advance_time(self, seconds: int) -> int:
        """Move both clocks forward (or wait). Return the seconds moved."""
        raise NotSupported("adapter cannot move the clocks between edits")

    def merge(self, side: str, keep_id: str, drop_id: str) -> None:
        """Merge one contact into another. The kit checks that drop_id is gone."""
        raise NotSupported("adapter cannot merge two contacts")

    def replay_events(self, side: str, mode: str) -> Counter:
        """Change how change notices from one side reach the sync in its next run.

        "duplicate": send the latest notice again. "original": send the first notice
        again. "reverse": send waiting notices newest first. "echo": send the notice
        caused by the sync's own last write. Return a function that counts how many of
        these notices the sync has received.
        """
        raise NotSupported(f"adapter cannot control change notices ({mode})")

    def inject_failure(self, side: str, kind: str, after: int = 0, count: int = 1) -> Counter:
        """Make the sync's calls to one side fail, `count` times, after `after` good ones.

        "timeout_after_save": save, then time out. "rate_limit": refuse the write.
        "crash": kill the sync at that write. "empty_list": answer "no contacts" when
        the sync lists them. Return a function that counts how often it fired.
        """
        raise NotSupported(f"adapter cannot force a failure ({kind})")
