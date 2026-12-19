"""Starter adapter for testing your own two-way CRM sync.

WARNING: RUN AGAINST DEDICATED TEST ACCOUNTS ONLY. NEVER POINT THIS AT LIVE
CUSTOMER DATA. The test scenarios create, edit, merge and delete contacts.

How to use:
1. Copy this file (for example, to my_sync_adapter.py) and keep credentials in
   environment variables, never hardcoded in this file.
2. Fill in the six core methods (reset, create, update, delete, list_records,
   run_sync) using your test CRM and test billing APIs.
3. Optional: implement set_time, advance_time, merge, replay_events and
   inject_failure if your test environment supports them. Leave unsupported
   methods unimplemented so the kit reports COULDN'T CHECK instead of PASS.
4. Set USE_TEST_ACCOUNTS_ONLY = True once you have confirmed both endpoints
   point to empty sandbox or test accounts.
5. Run: python3 my_sync_adapter.py
"""
from typing import Any

from kit.adapter import SyncAdapter, SyncStats, validate_side
from kit.runner import format_report, run_suite

# Safety switch: keep False until both CRM and billing URLs point to test accounts.
USE_TEST_ACCOUNTS_ONLY = False


class MySyncAdapter(SyncAdapter):
    """Connect your own test CRM, test billing tool and two-way sync here."""

    name = "my-test-sync"

    def __init__(self) -> None:
        if not USE_TEST_ACCOUNTS_ONLY:
            raise RuntimeError(
                "Refusing to run. Point this adapter at dedicated test accounts, "
                "never live customer data, then set USE_TEST_ACCOUNTS_ONLY = True."
            )
        # Keep track of IDs created by this test run so reset() only removes test records.
        self._created_ids: dict[str, list[str]] = {"crm": [], "billing": []}

    def reset(self) -> None:
        """Delete only the test contacts created by previous scenarios."""
        for side in ("crm", "billing"):
            for record_id in list(self._created_ids[side]):
                self.delete(side, record_id)
            self._created_ids[side].clear()

    def create(self, side: str, fields: dict[str, Any]) -> str:
        """Create a contact in your test CRM or test billing account and return its ID."""
        validate_side(side)
        raise NotImplementedError(f"Implement create() for your test {side} API")

    def update(self, side: str, record_id: str, fields: dict[str, Any]) -> None:
        """Update only the keys present in fields on record_id.

        Important:
        - Omit keys that are not in fields (do not send blank defaults for missing keys).
        - When a key is present with value "", explicitly clear that field in the API.
        """
        validate_side(side)
        raise NotImplementedError(f"Implement update() for your test {side} API")

    def delete(self, side: str, record_id: str) -> None:
        """Delete record_id from your test CRM or test billing account."""
        validate_side(side)
        raise NotImplementedError(f"Implement delete() for your test {side} API")

    def list_records(self, side: str) -> list[dict[str, Any]]:
        """Return all active test contacts as dicts with id, email, name, phone, company, opted_out."""
        validate_side(side)
        raise NotImplementedError(f"Implement list_records() for your test {side} API")

    def run_sync(self) -> SyncStats:
        """Trigger one sync pass (or wait for webhooks to finish) and return SyncStats.

        Leave writes_to_crm and writes_to_billing as None if your sync does not
        report write counts.
        """
        raise NotImplementedError("Implement run_sync() to trigger your two-way sync")

    # Optional controls (set_time, advance_time, merge, replay_events, inject_failure)
    # are inherited from SyncAdapter and raise NotSupported by default.
    # Leave them unimplemented unless your test harness truly supports them.


if __name__ == "__main__":
    adapter = MySyncAdapter()
    report = run_suite(adapter)
    print(format_report(report, verbose=True))
