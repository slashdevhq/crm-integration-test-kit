"""Connects the in-memory CRM, billing tool and stand-in syncs to the test kit."""
from typing import Any

from kit.adapter import Counter, SyncAdapter, SyncStats

from .sync_batch import BatchSync
from .sync_careful import CarefulSync
from .sync_webhook import WebhookSync
from .systems import ContactSystem


class InMemorySyncAdapter(SyncAdapter):
    """An adapter with every optional control, as a local test setup could have."""

    I_CONFIRMED_BOTH_ACCOUNTS_ARE_EMPTY_TEST_ACCOUNTS = True

    def __init__(self, name: str, sync_cls: type[Any]) -> None:
        self.name = name
        self.systems = {
            "crm": ContactSystem("crm", prefix="DEMO-CRM"),
            "billing": ContactSystem("billing", prefix="DEMO-BILL"),
        }
        self.sync = sync_cls(self.systems["crm"], self.systems["billing"])
        self.waits: list[int] = []
        self.sync.sleep = self.waits.append  # Note down waits instead of sitting through them.

    def describe_account(self, side: str) -> str:
        return f"made-up {'CRM' if side == 'crm' else 'billing tool'} in memory"

    def reset_sync_state(self) -> None:
        for system in self.systems.values():
            system.reset_test_controls()
        self.sync.reset()

    def create(self, side: str, fields: dict[str, Any]) -> str:
        return self.systems[side].user_create(fields)

    def update(self, side: str, record_id: str, fields: dict[str, Any]) -> None:
        self.systems[side].user_update(record_id, fields)

    def delete(self, side: str, record_id: str) -> None:
        self.systems[side].user_delete(record_id)

    def list_records(self, side: str) -> list[dict[str, Any]]:
        return self.systems[side].list_all()

    def run_sync(self) -> SyncStats:
        before = {side: system.sync_writes for side, system in self.systems.items()}
        self.sync.run_sync()
        return SyncStats(
            writes_to_crm=self.systems["crm"].sync_writes - before["crm"],
            writes_to_billing=self.systems["billing"].sync_writes - before["billing"],
        )

    def set_time(self, side: str, iso_timestamp: str) -> str:
        self.systems[side].set_time(iso_timestamp)
        return self.systems[side].now.isoformat()

    def advance_time(self, seconds: int) -> int:
        for system in self.systems.values():
            system.advance_time(seconds)
        return seconds

    def merge(self, side: str, keep_id: str, drop_id: str) -> None:
        self.systems[side].user_merge(keep_id, drop_id)

    def replay_events(self, side: str, mode: str) -> Counter:
        return self.systems[side].replay_events(mode)

    def inject_failure(self, side: str, kind: str, after: int = 0, count: int = 1) -> Counter:
        return self.systems[side].inject_failure(kind, after=after, count=count)


class BasicAdapter(SyncAdapter):
    """The same adapter with only the required methods, like a plain sandbox account."""

    I_CONFIRMED_BOTH_ACCOUNTS_ARE_EMPTY_TEST_ACCOUNTS = True

    def __init__(self, inner: InMemorySyncAdapter) -> None:
        self.name = f"{inner.name} (basic adapter)"
        self.describe_account = inner.describe_account
        self.reset_sync_state = inner.reset_sync_state
        self.create = inner.create
        self.update = inner.update
        self.delete = inner.delete
        self.list_records = inner.list_records
        self._inner = inner

    def run_sync(self) -> SyncStats:
        self._inner.run_sync()
        return SyncStats()


DEMO_SYNCS: dict[str, type[Any]] = {
    "careful": CarefulSync,
    "webhook": WebhookSync,
    "batch": BatchSync,
}


def make_demo_adapter(name: str, basic: bool = False) -> SyncAdapter:
    adapter = InMemorySyncAdapter(name, DEMO_SYNCS[name])
    return BasicAdapter(adapter) if basic else adapter
