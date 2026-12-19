"""Starter adapter for testing your own two-way CRM sync.

USE TWO EMPTY TEST ACCOUNTS. NEVER LIVE CUSTOMER DATA. The scenarios create, edit,
merge and delete contacts, and your sync runs for real on both accounts.

1. Copy this file into the top folder of this repo (next to run.py), for example as
   my_sync_adapter.py. It needs the kit/ folder beside it. Read API keys from
   environment variables, never write them in the file.
2. Fill in the seven methods below.
3. Optional: add set_time, advance_time, merge, replay_events and inject_failure.
   Their rules are in kit/adapter.py. Anything you leave out is reported as
   COULDN'T CHECK, never as a pass.
4. Set the confirmation below to True, then run: python3 my_sync_adapter.py

A full run creates about 570 contacts and starts your sync about 260 times, so check your
plan's limits first.

Before the first write the kit shows both accounts and refuses to start if either one
holds a contact the kit did not make. You never write code that clears an account: the
kit deletes its own contacts, one ID at a time.
"""
import sys
from typing import Any

from kit.adapter import SyncAdapter, SyncStats
from kit.runner import PASS, format_report, run_suite
from kit.safety import SafetyStop


class MySyncAdapter(SyncAdapter):
    name = "my-test-sync"

    # Set to True only after you have looked at both accounts yourself.
    I_CONFIRMED_BOTH_ACCOUNTS_ARE_EMPTY_TEST_ACCOUNTS = False

    def describe_account(self, side: str) -> str:
        """Ask the API who you are connected to. Don't type a name in by hand."""
        raise NotImplementedError

    def reset_sync_state(self) -> None:
        """Make the sync forget its links and queues. Don't delete any contacts here."""
        raise NotImplementedError

    def create(self, side: str, fields: dict[str, Any]) -> str:
        """Create one contact on "crm" or "billing" and return its ID."""
        raise NotImplementedError

    def update(self, side: str, record_id: str, fields: dict[str, Any]) -> None:
        """Send only the keys in fields. A key set to "" must empty that field."""
        raise NotImplementedError

    def delete(self, side: str, record_id: str) -> None:
        """Delete this one contact."""
        raise NotImplementedError

    def list_records(self, side: str) -> list[dict[str, Any]]:
        """Return every contact from every page, duplicates too, with no filter.

        Each one needs: id, email, name, phone, company, opted_out (True or False).
        The kit relies on this list to notice that an account is not empty.
        """
        raise NotImplementedError

    def run_sync(self) -> SyncStats:
        """Run your sync once and wait for it to finish.

        Catch your own tools' errors and raise the kit's types from kit/adapter.py
        instead: SyncTimeoutError, RateLimitError, SimulatedCrash or SyncStopped.
        """
        raise NotImplementedError


if __name__ == "__main__":
    try:
        report = run_suite(MySyncAdapter())
    except SafetyStop as stop:
        sys.exit(f"REFUSED TO START: {stop}")
    print(format_report(report))
    sys.exit(0 if report.overall == PASS else 1)
