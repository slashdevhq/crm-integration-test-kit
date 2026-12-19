"""Runs the scenarios and prints the report.

Two rules: a check that could not be made never counts as a pass, and only a full run
with every scenario passed may say PASS.
"""
from dataclasses import dataclass
from typing import Iterable

from .adapter import SIDES, NotSupported, SyncAdapter
from .safety import AdapterProblem, Broken, SafeAdapter, SafetyStop
from .scenarios import SCENARIOS, Scenario, other

PASS = "PASS"
FAIL = "FAIL"
COULD_NOT_CHECK = "COULDN'T CHECK"


@dataclass(frozen=True)
class ScenarioResult:
    id: str
    title: str
    status: str
    expected: str
    found: str


@dataclass(frozen=True)
class SuiteReport:
    adapter_name: str
    results: tuple[ScenarioResult, ...]

    def _count(self, status: str) -> int:
        return sum(r.status == status for r in self.results)

    @property
    def passed(self) -> int:
        return self._count(PASS)

    @property
    def failed(self) -> int:
        return self._count(FAIL)

    @property
    def could_not_check(self) -> int:
        return self._count(COULD_NOT_CHECK)

    @property
    def complete(self) -> bool:
        return {r.id for r in self.results} >= {s.id for s in SCENARIOS}

    @property
    def overall(self) -> str:
        if not self.complete:
            return f"{len(self.results)} of {len(SCENARIOS)} run"
        if self.failed:
            return FAIL
        return COULD_NOT_CHECK if self.could_not_check else PASS


def _run_one_way(t: SafeAdapter, scenario: Scenario, home: str, a: str) -> tuple[str, str]:
    try:
        t.prepare()
        found = scenario.fn(t, home, a, other(a))
        t.finish()
        return PASS, found
    except Broken as exc:
        return FAIL, str(exc)
    except AdapterProblem as exc:
        return COULD_NOT_CHECK, f"Adapter problem, so no verdict on your sync: {exc}"
    except SafetyStop as exc:
        return COULD_NOT_CHECK, f"Stopped for safety: {exc}"
    except NotSupported as exc:
        return COULD_NOT_CHECK, str(exc)


def _run_scenario(t: SafeAdapter, scenario: Scenario) -> ScenarioResult:
    """Run every combination of sides and report the worst."""
    ways = {}
    for home in SIDES:
        ways[f"Starting in {home}"] = _run_one_way(t, scenario, home, home)
        if scenario.change_on_copied_side:
            label = f"Created in {home}, changed in {other(home)}"
            ways[label] = _run_one_way(t, scenario, home, other(home))
    statuses = {status for status, _ in ways.values()}
    worst = next(s for s in (FAIL, COULD_NOT_CHECK, PASS) if s in statuses)
    texts = [f"{way}: {text}" for way, (status, text) in ways.items() if status == worst]
    if len(texts) == len(ways) and len({text for _, text in ways.values()}) == 1:
        texts = [next(iter(ways.values()))[1]]
    return ScenarioResult(
        scenario.id, scenario.title, worst, scenario.expected, "\n                ".join(texts)
    )


def run_suite(adapter: SyncAdapter, scenarios: Iterable[Scenario] = SCENARIOS) -> SuiteReport:
    """Check both accounts are safe to use, run the scenarios, then clean up.

    Raises SafetyStop before anything is written if the accounts are not safe to use.
    """
    t = SafeAdapter(adapter)
    t.open()
    try:
        results = tuple(_run_scenario(t, s) for s in scenarios)
    finally:
        t.clean_up()
    return SuiteReport(adapter.name, results)


def format_report(report: SuiteReport) -> str:
    """One sync in detail: expected against found for every scenario."""
    lines = [
        f"Sync: {report.adapter_name}",
        f"{'Overall' if report.complete else 'No overall result'}: {report.overall} "
        f"({report.passed} passed, {report.failed} failed, "
        f"{report.could_not_check} couldn't check)",
        "",
    ]
    for number, r in enumerate(report.results, 1):
        lines += [
            f"{number:>2}. [{r.status}] {r.title} ({r.id})",
            f"      Expected: {r.expected}",
            f"      Found:    {r.found}",
        ]
    skipped = [r.id for r in report.results if r.status == COULD_NOT_CHECK]
    if skipped:
        lines += ["", f"Not checked, so not passed: {', '.join(skipped)}"]
    return "\n".join(lines)


def format_comparison(reports: list[SuiteReport]) -> str:
    """Several syncs side by side."""
    rule = object()
    rows: list = [["Scenario"] + [r.adapter_name for r in reports], rule]
    rows += [
        [same[0].title] + [r.status for r in same] for same in zip(*(r.results for r in reports))
    ]
    rows.append(rule)
    rows.append([
        "OVERALL" if reports[0].complete else "NO OVERALL RESULT", *(r.overall for r in reports)
    ])
    rows.append(
        ["Passed / failed / not checked"]
        + [f"{r.passed} / {r.failed} / {r.could_not_check}" for r in reports]
    )
    widths = [max(len(row[i]) for row in rows if row is not rule) for i in range(len(reports) + 1)]
    return "\n".join(
        "  ".join(
            "-" * w if row is rule else row[i].ljust(w) for i, w in enumerate(widths)
        ).rstrip()
        for row in rows
    )
