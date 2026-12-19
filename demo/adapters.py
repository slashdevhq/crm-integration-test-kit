"""Adapters wiring the in-memory CRM, billing tool and stand-in syncs to the kit."""
from typing import Any

from kit.adapter import SyncAdapter, SyncStats, validate_side

from .sync_batch import BatchSync
from .sync_careful import CarefulSync
from .sync_webhook import WebhookSync
from .systems import ContactSystem


class InMemorySyncAdapter(SyncAdapter):
    """Full-control adapter for testing any stand-in sync against MockCRM and MockBilling."""

    def __init__(self, name: str, sync_cls: type[Any]) -> None:
        self.name = name
        self.crm = ContactSystem("crm", prefix="DEMO-CRM")
        self.billing = ContactSystem("billing", prefix="DEMO-BILL")
        self.sync = sync_cls(self.crm, self.billing)

    def _side(self, side: str) -> ContactSystem:
        validate_side(side)
        return self.crm if side == "crm" else self.billing

    def reset(self) -> None:
        self.crm.reset()
        self.billing.reset()
        self.sync.reset()

    def create(self, side: str, fields: dict[str, Any]) -> str:
        return self._side(side).user_create(fields)

    def update(self, side: str, record_id: str, fields: dict[str, Any]) -> None:
        self._side(side).user_update(record_id, fields)

    def delete(self, side: str, record_id: str) -> None:
        self._side(side).user_delete(record_id)

    def list_records(self, side: str) -> list[dict[str, Any]]:
        return self._side(side).list_all()

    def run_sync(self) -> SyncStats:
        self.crm.reset_write_counter()
        self.billing.reset_write_counter()
        self.sync.run_sync()
        return SyncStats(
            writes_to_crm=self.crm.sync_writes,
            writes_to_billing=self.billing.sync_writes,
        )

    def set_time(self, side: str, iso_timestamp: str) -> None:
        self._side(side).set_time(iso_timestamp)

    def advance_time(self, seconds: int) -> None:
        self.crm.advance_time(seconds)
        self.billing.advance_time(seconds)

    def merge(self, side: str, keep_id: str, drop_id: str) -> None:
        self._side(side).user_merge(keep_id, drop_id)

    def replay_events(self, side: str, mode: str) -> None:
        self._side(side).replay_events(mode)

    def inject_failure(
        self, side: str, kind: str, after: int = 0, count: int = 1
    ) -> None:
        self._side(side).inject_failure(kind, after=after, count=count)


class BasicCapabilitiesAdapter(SyncAdapter):
    """Wraps any adapter, exposing only basic CRUD + run_sync (no time/event/fault controls).

    Demonstrates how the kit reports COULDN'T CHECK when a real test sandbox
    cannot simulate timeouts, crashes, rate limits, merges or clock skew.
    """

    def __init__(self, inner: SyncAdapter, name: str | None = None) -> None:
        self._inner = inner
        self.name = name or f"{inner.name} (basic adapter)"

    def reset(self) -> None:
        self._inner.reset()

    def create(self, side: str, fields: dict[str, Any]) -> str:
        return self._inner.create(side, fields)

    def update(self, side: str, record_id: str, fields: dict[str, Any]) -> None:
        self._inner.update(side, record_id, fields)

    def delete(self, side: str, record_id: str) -> None:
        self._inner.delete(side, record_id)

    def list_records(self, side: str) -> list[dict[str, Any]]:
        return self._inner.list_records(side)

    def run_sync(self) -> SyncStats:
        self._inner.run_sync()
        return SyncStats(writes_to_crm=None, writes_to_billing=None)


DEMO_SYNCS: dict[str, type[Any]] = {
    "careful": CarefulSync,
    "webhook": WebhookSync,
    "batch": BatchSync,
}


def make_demo_adapter(name: str, basic: bool = False) -> SyncAdapter:
    if name not in DEMO_SYNCS:
        valid = ", ".join(DEMO_SYNCS)
        raise ValueError(f"Unknown sync {name!r}. Choose from: {valid}")
    adapter: SyncAdapter = InMemorySyncAdapter(name, DEMO_SYNCS[name])
    if basic:
        return BasicCapabilitiesAdapter(adapter)
    return adapter


def make_demo_adapters(basic: bool = False) -> list[SyncAdapter]:
    return [make_demo_adapter(name, basic=basic) for name in DEMO_SYNCS]
