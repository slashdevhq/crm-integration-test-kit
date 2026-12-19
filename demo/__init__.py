"""Made-up in-memory CRM and billing systems plus three stand-in two-way syncs.

All data is invented for demonstration and testing. Nothing touches disk or network.
"""
from .adapters import (
    BasicCapabilitiesAdapter,
    InMemorySyncAdapter,
    make_demo_adapter,
    make_demo_adapters,
)
from .sync_batch import BatchSync
from .sync_careful import CarefulSync
from .sync_webhook import WebhookSync
from .systems import ContactSystem

__all__ = [
    "BasicCapabilitiesAdapter",
    "BatchSync",
    "CarefulSync",
    "ContactSystem",
    "InMemorySyncAdapter",
    "WebhookSync",
    "make_demo_adapter",
    "make_demo_adapters",
]
