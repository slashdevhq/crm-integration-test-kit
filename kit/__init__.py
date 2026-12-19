"""Two-way CRM sync test kit.

Run 15 common failure scenarios against any two-way sync through a small adapter.
"""
from .adapter import (
    NotSupported,
    RateLimitError,
    SIDES,
    SimulatedCrash,
    SyncAdapter,
    SyncStats,
    SyncTimeoutError,
)
from .runner import (
    COULD_NOT_CHECK,
    FAIL,
    PASS,
    ScenarioResult,
    SuiteReport,
    format_comparison,
    format_report,
    run_suite,
)
from .scenarios import SCENARIOS, Scenario

__all__ = [
    "COULD_NOT_CHECK",
    "FAIL",
    "NotSupported",
    "PASS",
    "RateLimitError",
    "SCENARIOS",
    "SIDES",
    "Scenario",
    "ScenarioResult",
    "SimulatedCrash",
    "SuiteReport",
    "SyncAdapter",
    "SyncStats",
    "SyncTimeoutError",
    "format_comparison",
    "format_report",
    "run_suite",
]
