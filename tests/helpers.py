"""Shared by the tests."""
import contextlib
import inspect
import io

import demo.sync_careful as careful
from demo.adapters import InMemorySyncAdapter
from kit.runner import run_suite
from kit.scenarios import SCENARIOS

BY_ID = {s.id: s for s in SCENARIOS}


def quiet(call, *args):
    """Run something and return (result, what it printed)."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = call(*args)
    return result, out.getvalue()


def run_one(adapter, scenario_id):
    report, _ = quiet(run_suite, adapter, [BY_ID[scenario_id]])
    return report.results[0]


def run_sync_class(sync_cls, scenario_id):
    return run_one(InMemorySyncAdapter("broken", sync_cls), scenario_id)


def break_careful(*replacements):
    """The careful sync with lines of its source replaced."""
    source = inspect.getsource(careful.CarefulSync)
    for old, new in replacements:
        assert source.count(old) == 1, f"found {source.count(old)} times: {old!r}"
        source = source.replace(old, new)
    names = dict(vars(careful))
    exec(source, names)
    return names["CarefulSync"]
