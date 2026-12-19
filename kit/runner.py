"""Scenario runner and plain-text report formatters.

Rule: overall status is never PASS if any scenario could not be checked, or if
no scenarios ran.
"""
from dataclasses import dataclass
from typing import Iterable

from .adapter import NotSupported, SyncAdapter
from .scenarios import SCENARIOS, Scenario

PASS = "PASS"
FAIL = "FAIL"
COULD_NOT_CHECK = "COULDN'T CHECK"


@dataclass(frozen=True)
class ScenarioResult:
    """Outcome of running one scenario against an adapter."""

    id: str
    title: str
    status: str
    expected: str
    found: str


@dataclass(frozen=True)
class SuiteReport:
    """Full report for one adapter across a list of scenarios."""

    adapter_name: str
    results: tuple[ScenarioResult, ...]

    @property
    def passed(self) -> int:
        return sum(1 for r in self.results if r.status == PASS)

    @property
    def failed(self) -> int:
        return sum(1 for r in self.results if r.status == FAIL)

    @property
    def could_not_check(self) -> int:
        return sum(1 for r in self.results if r.status == COULD_NOT_CHECK)

    @property
    def overall(self) -> str:
        """Overall verdict: FAIL if any failed, COULDN'T CHECK if any skipped or empty, else PASS."""
        if not self.results:
            return COULD_NOT_CHECK
        if self.failed > 0:
            return FAIL
        if self.could_not_check > 0:
            return COULD_NOT_CHECK
        return PASS


def run_scenario(adapter: SyncAdapter, scenario: Scenario) -> ScenarioResult:
    """Reset the adapter and run one scenario, capturing NotSupported or crashes."""
    try:
        adapter.reset()
        outcome = scenario.fn(adapter)
    except NotSupported as exc:
        return ScenarioResult(
            id=scenario.id,
            title=scenario.title,
            status=COULD_NOT_CHECK,
            expected=scenario.expected,
            found=f"Could not check: {exc}",
        )
    except Exception as exc:
        return ScenarioResult(
            id=scenario.id,
            title=scenario.title,
            status=FAIL,
            expected=scenario.expected,
            found=f"Sync raised {type(exc).__name__}: {exc}",
        )
    return ScenarioResult(
        id=scenario.id,
        title=scenario.title,
        status=PASS if outcome.passed else FAIL,
        expected=scenario.expected,
        found=outcome.found,
    )


def run_suite(
    adapter: SyncAdapter,
    scenarios: Iterable[Scenario] = SCENARIOS,
) -> SuiteReport:
    """Run all selected scenarios against one adapter."""
    results = tuple(run_scenario(adapter, s) for s in scenarios)
    return SuiteReport(adapter_name=adapter.name, results=results)


def format_report(report: SuiteReport, verbose: bool = True) -> str:
    """Render a detailed report for one adapter."""
    lines = [
        f"Sync: {report.adapter_name}",
        f"Overall: {report.overall} "
        f"({report.passed} passed, {report.failed} failed, "
        f"{report.could_not_check} couldn't check)",
        "",
    ]
    for idx, res in enumerate(report.results, 1):
        lines.append(f"{idx:>2}. [{res.status:<14}] {res.title} ({res.id})")
        if verbose or res.status != PASS:
            lines.append(f"      Expected: {res.expected}")
            lines.append(f"      Found:    {res.found}")
    skipped = [r for r in report.results if r.status == COULD_NOT_CHECK]
    if skipped:
        lines.append("")
        lines.append("Could not check (overall cannot be PASS):")
        for res in skipped:
            lines.append(f"  - {res.id}: {res.found}")
    return "\n".join(lines)


def format_comparison(reports: list[SuiteReport]) -> str:
    """Render a side-by-side comparison table for multiple adapters."""
    if not reports:
        return "No reports to display."
    scenario_rows = [(r.id, r.title) for r in reports[0].results]
    by_adapter = [{r.id: r.status for r in rep.results} for rep in reports]

    headers = ["Scenario"] + [rep.adapter_name for rep in reports]
    rows: list[list[str]] = []
    for sid, title in scenario_rows:
        rows.append([title] + [lookup.get(sid, COULD_NOT_CHECK) for lookup in by_adapter])

    rows.append(["OVERALL"] + [rep.overall for rep in reports])
    rows.append(
        ["Score (P/F/?)"]
        + [f"{rep.passed}/{rep.failed}/{rep.could_not_check}" for rep in reports]
    )

    all_lines = [headers] + rows
    widths = [max(len(row[i]) for row in all_lines) for i in range(len(headers))]
    sep = ["-" * w for w in widths]

    def _fmt(row: list[str]) -> str:
        return "  ".join(val.ljust(w) for val, w in zip(row, widths)).rstrip()

    output = [_fmt(headers), _fmt(sep)]
    for row in rows[:-2]:
        output.append(_fmt(row))
    output.append(_fmt(sep))
    output.append(_fmt(rows[-2]))
    output.append(_fmt(rows[-1]))
    return "\n".join(output)
