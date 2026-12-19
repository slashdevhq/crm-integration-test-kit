"""Run the two-way CRM sync test kit against the built-in stand-in syncs.

    python3 run.py                                  compare all three stand-in syncs
    python3 run.py --sync careful                   expected against found, for one sync
    python3 run.py --sync careful --basic-adapter   see what COULDN'T CHECK looks like
    python3 run.py --scenario opt_out_wins          run one scenario (no overall result)

Runs in memory with made-up data. Nothing is sent over the network.
"""
import argparse

from demo.adapters import DEMO_SYNCS, make_demo_adapter
from kit.runner import PASS, format_comparison, format_report, run_suite
from kit.scenarios import SCENARIOS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=f"Test a two-way CRM sync against {len(SCENARIOS)} failure scenarios."
    )
    parser.add_argument("--sync", choices=list(DEMO_SYNCS), help="show one stand-in in detail")
    parser.add_argument("--basic-adapter", action="store_true",
                        help="pretend the test accounts allow no clocks, merges or forced failures")
    parser.add_argument("--scenario", choices=[s.id for s in SCENARIOS], metavar="ID",
                        help="run one scenario, for example opt_out_wins")
    parser.add_argument("--strict", action="store_true",
                        help="exit with code 1 unless every sync has a full run with overall PASS")
    args = parser.parse_args(argv)

    print("Made-up demo data (example.com, 555-01xx). Runs offline in memory.\n")
    chosen = [s for s in SCENARIOS if args.scenario in (None, s.id)]
    names = [args.sync] if args.sync else list(DEMO_SYNCS)
    reports = [run_suite(make_demo_adapter(n, args.basic_adapter), chosen) for n in names]
    print()
    print(format_report(reports[0]) if args.sync else format_comparison(reports))
    return 1 if args.strict and any(r.overall != PASS for r in reports) else 0


if __name__ == "__main__":
    raise SystemExit(main())
