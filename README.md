<a href="https://slashdev.io/enterprise-ai/production-ai-agents-crm-erp-write-access"><img src="assets/banner.jpg" alt="Will your CRM sync break? 15 tests for duplicates, loops and overwrites in a two-way sync, with results of pass, fail or could not check. By slashdev.io" width="100%"></a>

# How to test a two-way CRM sync before it duplicates or overwrites data

**Run your two-way sync against 15 failure scenarios in test accounts before turning it on for live customers, and never treat a skipped scenario as a pass.** Most two-way syncs look fine when you edit one contact by hand, then break the first time a notice repeats, a network call times out after saving, or two people edit the same contact between runs.

This repo gives you a small Python test kit with zero dependencies, two made-up in-memory systems (a CRM and a billing tool), three stand-in syncs (one careful, two with common mistakes), a starter adapter for your own test accounts, and a one-page checklist of rules to settle before writing sync code. If you are planning software or agents that write back into a CRM or ERP, our [playbook on safe CRM and ERP write access](https://slashdev.io/playbooks/giving-ai-agents-write-access-crm-erp) covers the guardrails behind these tests.

> **Warning: run this kit against dedicated test accounts only, never live customer data.** The scenarios create, edit, merge and delete contacts on both sides.

**On this page:** [Run the demo](#run-the-demo) · [How the kit works](#how-the-kit-works) · [The 15 scenarios](#the-15-scenarios) · [Reading the results](#reading-the-results) · [Test your own sync](#test-your-own-sync) · [Before you build](#before-you-build-a-sync) · [Questions](#common-questions)

---

## Run the demo

You need Python 3.10 or newer. Nothing needs to be installed, nothing is written to disk, and nothing leaves your computer. All demo contacts, emails and phone numbers are made up (`example.com`, `555-01xx`, `DEMO-CRM` and `DEMO-BILL` IDs).

```bash
git clone https://github.com/slashdevhq/crm-integration-test-kit.git
cd crm-integration-test-kit
python3 run.py
```

Running `python3 run.py` tests three stand-in syncs side by side against the same two in-memory systems:

```text
Made-up demo data (example.com, 555-01xx). Runs offline in memory.

Scenario                                  careful  webhook  batch
----------------------------------------  -------  -------  ------
Same event delivered twice                PASS     FAIL     PASS
Events out of order                       PASS     FAIL     PASS
Both sides changed the same field         PASS     FAIL     PASS
Both changed different fields             PASS     PASS     FAIL
Sync's own update coming back (loop)      PASS     FAIL     PASS
Timeout after the other side saved        PASS     FAIL     FAIL
Delete on one side while the other edits  PASS     FAIL     FAIL
Merge of two contacts                     PASS     FAIL     FAIL
Field missing against field emptied       PASS     FAIL     FAIL
Time zones and clock differences          PASS     FAIL     FAIL
Opt-out must always win                   PASS     FAIL     FAIL
Big first import                          PASS     PASS     FAIL
Rate limit in the middle of a batch       PASS     FAIL     FAIL
Retry after a crash                       PASS     FAIL     FAIL
Emails differing in capitals or spaces    PASS     FAIL     FAIL
----------------------------------------  -------  -------  ------
OVERALL                                   PASS     FAIL     FAIL
Score (P/F/?)                             15/0/0   2/13/0   4/11/0

Run with --sync careful, --sync webhook or --sync batch for expected vs. found details.
```

The three stand-in syncs show why different architectures fail in different ways:

- **`careful`** uses event deduplication, origin tags, three-way field comparison, UTC timestamps, normalized email matching, pagination, per-record checkpoints, delete tombstones, merge handling, opt-out locking and rate-limit retries.
- **`webhook`** acts like a typical event-driven sync that reacts to incoming notices immediately, without deduplication, timestamp checks, echo guards, merge handling, empty-field handling or safe retries.
- **`batch`** acts like a typical scheduled polling job that checks for updated records on a timer, without pagination past page one, field-level merging, delete tombstones, merge handling, clock-skew protection or safe crash recovery.

To inspect what was expected and what was actually found for every scenario on one sync:

```bash
python3 run.py --sync webhook
python3 run.py --sync batch
python3 run.py --sync careful
```

To run just one scenario by name:

```bash
python3 run.py --scenario opt_out_wins
```

---

## How the kit works

<img src="assets/how-the-kit-works.jpg" alt="How it works in four steps: 15 scenarios, a small adapter you fill in, your sync running between two test accounts, and an honest report where a skipped check never counts as a pass" width="100%">

Every scenario talks to your sync through one small Python class called an **adapter** (in [`kit/adapter.py`](kit/adapter.py)). An adapter is a thin wrapper that translates plain actions like "create a contact in the CRM" or "run one sync pass" into calls against whichever systems you are testing.

A few technical terms show up in the scenarios and the code:

- **Webhook:** an automatic notice one system sends to another the moment a contact is created or edited.
- **Polling:** checking a system on a schedule (for example, every five minutes) to ask what changed since the last check.
- **Idempotency:** handling the same message or retry twice without creating a second copy or undoing later work.
- **Tombstone:** a small note the sync keeps when a contact is deleted, so a stale edit on the other side does not recreate the person.
- **Pagination:** splitting a large list of contacts into smaller pages (such as 50 at a time) so a sync must keep asking for the next page until none are left.

The adapter has six core methods every test environment needs, plus five optional controls for simulating trickier real-world conditions:

| Method | Required? | What it does |
|---|---|---|
| `reset()` | Yes | Clears test contacts and sync state before a scenario starts |
| `create(side, fields)` | Yes | Creates a contact on `"crm"` or `"billing"` and returns its ID |
| `update(side, record_id, fields)` | Yes | Updates only the keys in `fields` (omitted means untouched; `""` means cleared) |
| `delete(side, record_id)` | Yes | Deletes one contact on `"crm"` or `"billing"` |
| `list_records(side)` | Yes | Lists all active contacts on `"crm"` or `"billing"` |
| `run_sync()` | Yes | Runs one sync cycle and returns write counts if available |
| `set_time(side, iso_timestamp)` | Optional | Sets the clock and time zone offset for one side |
| `advance_time(seconds)` | Optional | Moves both clocks forward between edits |
| `merge(side, keep_id, drop_id)` | Optional | Merges a duplicate contact into a surviving contact |
| `replay_events(side, mode)` | Optional | Replays events as `"duplicate"`, `"reverse"` or `"echo"` |
| `inject_failure(side, kind, after, count)` | Optional | Forces `"timeout_after_save"`, `"rate_limit"` or `"crash"` |

Any optional method you do not implement raises `NotSupported` by default. The runner catches that and marks the affected scenario `COULDN'T CHECK` instead of guessing.

---

## The 15 scenarios

<img src="assets/sync-failure-modes.jpg" alt="Four ways a sync quietly breaks: a retry creates a second copy, a change bounces back and forth, one whole record overwrites another, and an opt-out is switched back" width="100%">

Each scenario resets both sides, creates made-up test contacts, triggers one specific failure mode, and checks both systems afterward. All 15 live in [`kit/scenarios.py`](kit/scenarios.py).

| # | Scenario | ID | What it checks |
|---:|---|---|---|
| 1 | **Same event delivered twice** | `duplicate_event` | A webhook or queue delivers the same create or update notice twice, and the sync must not create a second contact or undo later edits. |
| 2 | **Events out of order** | `out_of_order_events` | An older edit arrives after a newer edit, and the older edit must not overwrite the newer value. |
| 3 | **Both sides changed the same field** | `same_field_conflict` | Both systems edit the same phone number between syncs, and both sides must end up agreeing on the newer edit in either direction. |
| 4 | **Both changed different fields** | `different_field_merge` | The CRM changes the company name while billing changes the phone number, and both edits must survive. |
| 5 | **Sync's own update coming back (loop)** | `sync_loop` | A write the sync just made to billing fires back as an incoming event, and the sync must recognize its own write and trigger zero extra writes. |
| 6 | **Timeout after the other side saved** | `timeout_after_save` | Billing saves a new contact but times out before replying, and retrying must link the saved contact instead of creating a duplicate. |
| 7 | **Delete on one side while the other edits** | `delete_vs_edit` | The CRM deletes a contact while billing edits it, and the sync must neither crash on a missing ID nor silently recreate the deleted contact. |
| 8 | **Merge of two contacts** | `contact_merge` | Two duplicate contacts are merged into one in the CRM, and billing must not be left with an orphan copy or miss later edits. |
| 9 | **Field missing against field emptied** | `missing_vs_cleared` | Leaving a field out of an update must keep the existing value, while explicitly clearing a field to blank must clear it on the other side too. |
| 10 | **Time zones and clock differences** | `timezone_and_clock_skew` | Two systems in different time zones or with one clock running ten minutes fast must still let the truly newer edit win. |
| 11 | **Opt-out must always win** | `opt_out_wins` | Once a contact opts out of marketing on either side, a newer edit from the other side must never switch opt-out back off. |
| 12 | **A big first import** | `large_initial_import` | An initial sync with hundreds of contacts across multiple API pages must copy every contact without dropping the tail or duplicating on the next run. |
| 13 | **Rate limit in the middle of a batch** | `rate_limit_mid_batch` | Billing rejects requests with a rate-limit error halfway through a batch, and the sync must retry or resume without dropping the remaining contacts. |
| 14 | **Retry after a crash** | `crash_and_retry` | The sync crashes midway through a batch, and restarting it must finish the rest without duplicating the contacts already saved. |
| 15 | **Emails differing in capitals or spaces** | `email_normalization` | An email with extra spaces or capital letters on one side must match the lower-case version on the other side instead of creating two contacts. |

### Default policy choices in these scenarios

Three of the 15 scenarios reflect deliberate safety defaults:

- **Same-field conflict (`same_field_conflict`):** the newer edit wins. If your business prefers "CRM always owns phone" regardless of time, adjust that scenario to test your rule instead.
- **Delete vs. edit (`delete_vs_edit`):** delete wins so a deleted contact is never silently resurrected by a stale edit. If your policy is to unlink and flag for review instead, adjust that assertion to match.
- **Opt-out (`opt_out_wins`):** once `opted_out` is `True` on either side, it stays `True` while other fields (such as name or company) still sync normally.

---

## Reading the results

Every scenario returns one of three statuses, along with what was expected and what was actually found:

- **`PASS`:** both systems ended in the expected state, and all required controls ran.
- **`FAIL`:** the systems disagreed, duplicates or missing records appeared, an unwanted write fired, or the sync crashed unexpectedly.
- **`COULDN'T CHECK`:** the adapter did not support a control needed to run that scenario honestly (such as forcing a timeout, simulating a crash, replaying an echoed event or shifting clocks).

**The overall result is never `PASS` if anything could not be checked.** When you test against a real sandbox that only exposes basic create, update, delete and list endpoints, you can still run the kit, and the report tells you plainly what passed and what still needs another kind of test.

You can see that behavior right now by running the careful stand-in sync through a basic CRUD-only adapter:

```bash
python3 run.py --sync careful --basic-adapter
```

The end of that report:

```text
Could not check (overall cannot be PASS):
  - duplicate_event: Could not check: adapter cannot control event delivery (duplicate) on crm
  - out_of_order_events: Could not check: adapter cannot control clocks between edits
  - same_field_conflict: Could not check: adapter cannot control clocks between edits
  - sync_loop: Could not check: adapter cannot control event delivery (echo) on billing
  - timeout_after_save: Could not check: adapter cannot force failure (timeout_after_save) on billing
  - contact_merge: Could not check: adapter cannot merge two contacts on crm
  - timezone_and_clock_skew: Could not check: adapter cannot set the clock on crm
  - rate_limit_mid_batch: Could not check: adapter cannot force failure (rate_limit) on billing
  - crash_and_retry: Could not check: adapter cannot force failure (crash) on billing
```

Look at the bottom of that output: even when none of the checked scenarios fail, the overall verdict stays `COULDN'T CHECK` and lists every skipped scenario by name. That prevents a partial check from reading like a clean bill of health.

---

## Test your own sync

> **Warning: never connect this kit to a live CRM or live billing account.** Create two empty test accounts (or sandbox environments) first.

A ready-to-edit starter file is in [`templates/my_adapter.py`](templates/my_adapter.py). It refuses to run until you confirm you are pointing it at test accounts.

1. **Copy the starter file** (for example, to `my_sync_adapter.py`) and keep your test API keys in environment variables, never in code or git.
2. **Implement the six core methods** (`reset`, `create`, `update`, `delete`, `list_records`, `run_sync`) against your test CRM and test billing APIs. Make sure `reset()` only deletes contacts created during the test run, and make sure `update()` distinguishes between an omitted key and a key explicitly set to `""`.
3. **Add optional controls where you can.** For example, if your sync runs locally against a test webhook handler or a mock HTTP proxy, you can wire up `replay_events` and `inject_failure` to test loops, duplicates, timeouts and rate limits before touching real sandboxes. Leave any control you cannot genuinely simulate unimplemented so the runner reports `COULDN'T CHECK`.
4. **Flip the safety switch** (`USE_TEST_ACCOUNTS_ONLY = True`) only after confirming both URLs point to test accounts, then run your script:

```bash
python3 my_sync_adapter.py
```

If you wire the demo or your own runner into an automated build check, pass `--strict` to `run.py` so any `FAIL` or `COULDN'T CHECK` returns a non-zero exit code.

---

## Before you build a sync

Code cannot guess your business rules. Before you build or buy a two-way sync, sit down with the owners of both systems and settle the questions in our one-page [`CHECKLIST.md`](CHECKLIST.md).

Here are the decisions that cause the most trouble when left unstated:

| Decision | What goes wrong if you skip it |
|---|---|
| **One-way vs. two-way per field** | Making every field two-way multiplies conflicts and loops on fields only one team edits |
| **How contacts are linked** | Matching only by email breaks the first time a customer changes email address |
| **Same-field conflict rule** | One team's updates quietly vanish depending on which system ran last |
| **Delete and merge behavior** | Deleted or merged contacts come back from the dead after the next sync |
| **Missing vs. cleared fields** | Clearing an old phone number never propagates, or partial updates wipe valid fields |
| **Opt-out handling** | A routine billing update re-subscribes someone who asked not to be emailed |
| **Failure ownership** | Rate limits and crashes silently drop contacts until a customer complains weeks later |

Print or copy [`CHECKLIST.md`](CHECKLIST.md) and attach the answers to your integration spec before development starts.

---

## Common questions

**Do I need a two-way sync, or is one-way enough?**
Start with one-way per field whenever you can. Most businesses only need a few fields (such as contact name, email and phone) to move both ways, while billing owns invoices and the CRM owns sales stages.

**Why isn't editing a few test contacts by hand enough?**
Manual testing almost always tests the calm case where one person edits one field and waits. It misses duplicate webhooks, out-of-order delivery, timeouts after save, mid-batch crashes, pagination limits and two edits happening at the same time.

**What if my test accounts won't let me simulate timeouts, rate limits or clock skew?**
The kit runs the scenarios your test accounts can support and marks the rest `COULDN'T CHECK`, naming each missing control. To test timeouts, rate limits and crashes too, run your sync code against a local mock server or test proxy where you control the responses.

**Can I run this against my live CRM during quiet hours?**
No. Never run this kit against live customer data. The scenarios create hundreds of made-up contacts, merge records and delete contacts on purpose.

**What if my business wants an edit to win over a delete?**
Adjust `_scenario_delete_vs_edit` in [`kit/scenarios.py`](kit/scenarios.py) to match your written policy from [`CHECKLIST.md`](CHECKLIST.md). The important thing is that both teams agree on the rule and verify that the sync never crashes or duplicates on it.

**Why are there two flawed stand-in syncs in the demo?**
Because webhook syncs and scheduled polling syncs fail in different places. Polling avoids duplicate webhook delivery and out-of-order events, yet still breaks on whole-record overwrites, pagination cutoffs, clock skew, deletes, merges, rate limits and crashes.

**Does this kit work with my specific CRM and billing tool?**
Yes, as long as both tools have APIs you can wrap in the small Python adapter in [`templates/my_adapter.py`](templates/my_adapter.py). The kit itself contains no vendor-specific code.

---

## How we tested this

- **Automated tests (37):** verify the verdict rules, every scenario, the in-memory CRM and billing systems, all three stand-in syncs, the CLI exit codes and the safety guards.
- **Every check is proven to catch a real bug.** For each of the 15 scenarios, the test suite deliberately breaks the matching guard on the careful sync and confirms that exact scenario switches from `PASS` to `FAIL`.
- **Expected counts are checked by hand** in the test comments rather than copied from program output.
- **What this repo did not test:** the built-in demo uses two made-up in-memory systems, not live vendor APIs. Real CRMs and billing tools add vendor-specific quirks such as required fields, validation rules, delayed indexing and asynchronous webhooks. The kit also focuses on contacts with five core fields (`email`, `name`, `phone`, `company`, `opted_out`) rather than deals, invoices or custom objects.
- **Offline and read-only on your machine:** `kit/` and `demo/` contain no network imports (verified by a test) and never modify local files.

Run all tests in one command:

```bash
python3 -m unittest discover -s tests
```

**Found a mistake or want to suggest a scenario?** See [CONTRIBUTING.md](CONTRIBUTING.md).

---

## Who makes this

**[Slashdev](https://slashdev.io) is an AI-first software development company.**

| If you need | Start here |
|---|---|
| Software or AI agents that safely change CRM and ERP records | [Production CRM and ERP write access](https://slashdev.io/enterprise-ai/production-ai-agents-crm-erp-write-access) |
| A playbook on guarding writes into CRM and ERP systems | [Giving agents safe write access to CRM and ERP](https://slashdev.io/playbooks/giving-ai-agents-write-access-crm-erp) |
| Two systems running side by side while replacing an older ERP | [Modernizing an older ERP side by side](https://slashdev.io/playbooks/side-by-side-modernizing-legacy-industry-erps) |
| A cost comparison between a custom CRM and Salesforce | [Custom CRM vs. Salesforce over three years](https://slashdev.io/playbooks/custom-crm-vs-salesforce-3-year-tco) |

Want help testing or building your integration? **[Book a call](https://slashdev.io/book)**.

---

## License

The guide and checklist (`README.md` and `CHECKLIST.md`) are under [CC BY 4.0](LICENSE): use them anywhere, with credit and a link to Slashdev. The code in `kit/`, `demo/`, `templates/`, `tests/` and `run.py` is under the [MIT License](LICENSE-CODE).

Salesforce is a trademark of its owner. Slashdev is not endorsed by it.
