# Suggest a change

Bug reports, new sync scenarios and clearer wording are welcome.

## What we need

Open an issue with:

1. The scenario, checklist item or file that needs a change
2. What happened vs. what you expected
3. A short made-up example (use `example.com` emails and `555-01xx` phone numbers)

**Never post real customer records, API keys, webhook secrets, account IDs or log dumps in an issue.**

## Changing the code

1. Keep it free of third-party dependencies: Python 3.10+ standard library only.
2. Keep the built-in demo offline and in memory. Never add code that modifies local user files or calls live accounts.
3. Never let a scenario report `PASS` when something was not really tested. Raise `NotSupported` so the runner reports `COULDN'T CHECK`.
4. For a new check, add a sync that is broken in that way to `tests/test_broken_syncs.py` and show that it fails.
5. Run the demo and the full test suite before opening a pull request:

```bash
python3 run.py
python3 -m unittest discover -s tests
```
