"""Run the two-way CRM sync test kit against the built-in stand-in syncs.

    python3 run.py                                  compare all 3 stand-in syncs
    python3 run.py --sync careful                   detailed report for one sync
    python3 run.py --sync webhook                   see every mistake a naive webhook sync makes
    python3 run.py --sync batch                     see every mistake a naive polling sync makes
    python3 run.py --sync careful --basic-adapter   show COULDN'T CHECK without fault controls
    python3 run.py --scenario opt_out_wins          run a single scenario by ID

Runs offline in memory using made-up data (example.com and 555-01xx).
Nothing is saved to disk or sent over the network.
"""
import argparse
import sys

from demo.adapters import DEMO_SYNCS, make_demo_adapter, make_demo_adapters
from kit.runner import PASS, format_comparison, format_report, run_suite
from kit.scenarios import SCENARIOS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Test a two-way CRM sync against 15 common failure scenarios."
    )
    parser.add_argument(
        "--sync",
        choices=list(DEMO_SYNCS),
        help="run one stand-in sync with detailed expected vs. found output",
    )
    parser.add_argument(
        "--basic-adapter",
        action="store_true",
        help="disable time, merge, event and fault controls to demonstrate COULDN'T CHECK",
    )
    parser.add_argument(
        "--scenario",
        help="run only one scenario ID (for example: opt_out_wins)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="exit with code 1 if any tested sync does not reach overall PASS",
    )
    args = parser.parse_args(argv)

    scenarios = SCENARIOS
    if args.scenario:
        scenarios = tuple(s for s in SCENARIOS if s.id == args.scenario)
        if not scenarios:
            valid = ", ".join(s.id for s in SCENARIOS)
            sys.exit(f"Unknown scenario {args.scenario!r}. Choose from: {valid}")

    print("Made-up demo data (example.com, 555-01xx). Runs offline in memory.\n")

    if args.sync:
        adapter = make_demo_adapter(args.sync, basic=args.basic_adapter)
        report = run_suite(adapter, scenarios=scenarios)
        print(format_report(report, verbose=True))
        if args.strict and report.overall != PASS:
            return 1
        return 0

    adapters = make_demo_adapters(basic=args.basic_adapter)
    reports = [run_suite(adapter, scenarios=scenarios) for adapter in adapters]
    print(format_comparison(reports))
    print("\nRun with --sync careful, --sync webhook or --sync batch for expected vs. found details.")
    if args.strict and any(r.overall != PASS for r in reports):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
