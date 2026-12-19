<a href="https://slashdev.io/enterprise-ai/production-ai-agents-crm-erp-write-access"><img src="assets/banner.jpg" alt="Will your CRM sync break? 18 tests for duplicates, loops, overwrites and lost opt-outs in a two-way sync. Each ends in pass, fail or couldn't check. By slashdev.io" width="100%"></a>

# How to test a two-way CRM sync before it duplicates or overwrites data

**Run your two-way sync through 18 failure scenarios in two empty test accounts before real customers depend on it, and never count a skipped scenario as a pass.** A two-way sync keeps the same contacts in two tools, such as a CRM (the customer list your sales team uses) and a billing tool. Most look fine when you edit one contact by hand. They break when a message arrives twice, a save times out, or two people edit the same contact.

Inside: a small Python test kit with nothing to install, a made-up CRM and billing tool to try it on, three example syncs (one careful, two flawed), a starter file for your own test accounts, and a [checklist](CHECKLIST.md) of rules to settle first. If software or AI agents will also write to your CRM, our [playbook on giving them write access](https://slashdev.io/playbooks/giving-ai-agents-write-access-crm-erp) covers the limits to set.

> **Warning: use two empty test accounts, never live customer data.** The scenarios create, edit, merge and delete contacts, and your sync runs for real on both accounts.

**On this page:** [Run the demo](#run-the-demo) · [The 18 scenarios](#the-18-scenarios) · [Reading the results](#reading-the-results) · [Test your own sync](#test-your-own-sync) · [Before you build](#before-you-build-a-sync) · [Questions](#common-questions) · [How we tested this](#how-we-tested-this)

---

## Run the demo

You need Python 3.10 or newer. The demo runs in memory with made-up contacts and sends nothing over the network. The only files it can leave behind are Python's own `__pycache__` folders.

```bash
git clone https://github.com/slashdevhq/crm-integration-test-kit.git
cd crm-integration-test-kit
python3 run.py
```

It tests three example syncs against the same made-up CRM and billing tool:

```text
Made-up demo data (example.com, 555-01xx). Runs offline in memory.

careful: crm = made-up CRM in memory (0 contacts)
careful: billing = made-up billing tool in memory (0 contacts)
webhook: crm = made-up CRM in memory (0 contacts)
webhook: billing = made-up billing tool in memory (0 contacts)
batch: crm = made-up CRM in memory (0 contacts)
batch: billing = made-up billing tool in memory (0 contacts)

Scenario                                  careful     webhook         batch
----------------------------------------  ----------  --------------  --------------
Same notice delivered twice               PASS        FAIL            COULDN'T CHECK
Notices out of order                      PASS        FAIL            COULDN'T CHECK
Both sides changed the same field         PASS        FAIL            PASS
Both changed different fields             PASS        PASS            FAIL
Sync's own update coming back (loop)      PASS        FAIL            COULDN'T CHECK
Timeout after the other side saved        PASS        FAIL            FAIL
Delete on one side while the other edits  PASS        FAIL            FAIL
Merge of two contacts                     PASS        FAIL            FAIL
Field missing against field emptied       PASS        FAIL            FAIL
Time zones and clock differences          PASS        FAIL            FAIL
Opt-out must always win                   PASS        FAIL            FAIL
Opted out before the first sync           PASS        FAIL            FAIL
Merging away an opted-out contact         PASS        FAIL            FAIL
Big first import                          PASS        PASS            FAIL
Rate limit in the middle of a batch       PASS        FAIL            FAIL
Retry after a crash                       PASS        FAIL            FAIL
Emails differing in capitals or spaces    PASS        FAIL            FAIL
One side suddenly looks empty             PASS        COULDN'T CHECK  PASS
----------------------------------------  ----------  --------------  --------------
OVERALL                                   PASS        FAIL            FAIL
Passed / failed / not checked             18 / 0 / 0  2 / 15 / 1      2 / 13 / 3
```

- **`careful`** treats a message (the report says "notice") as "go and look". It then reads both complete lists and compares every contact with what it saw last time. It is a demo, not production code.
- **`webhook`** trusts each message as it arrives. A webhook is an automatic message one tool sends another when something changes.
- **`batch`** checks both lists on a schedule, but only reads the first page and copies whole contacts.

The mistakes in `webhook` and `batch` are there on purpose. They don't measure real products.

To see what was expected and what was found for one sync, or to run one scenario:

```bash
python3 run.py --sync webhook
python3 run.py --scenario opt_out_wins
```

A run of one scenario says `1 of 18 run` and gives no overall result.

---

## The 18 scenarios

<img src="assets/sync-failure-modes.jpg" alt="Four ways a sync quietly breaks: a retry saves a contact twice, a change bounces back and forth, an old record replaces newer details, and a person who opted out is switched back on" width="100%">

Every scenario runs twice: once starting in the CRM and once starting in billing. Afterwards the kit compares the complete contents of both sides: the number of contacts, and the email, name, phone, company and opt-out of each one.

| # | Scenario | ID | What must be true |
|---:|---|---|---|
| 1 | **Same notice delivered twice** | `duplicate_event` | A repeated message makes no second copy. Neither does the very first message arriving again after a later edit, and that edit survives. |
| 2 | **Notices out of order** | `out_of_order_events` | An older edit that arrives late does not replace a newer one. |
| 3 | **Both sides changed the same field** | `same_field_conflict` | Both sides end up with the newer edit, whichever side made it. |
| 4 | **Both changed different fields** | `different_field_merge` | One side changes the company, the other the phone. Both edits survive. |
| 5 | **Sync's own update coming back** | `sync_loop` | When the sync's own change comes back as a message, it writes nothing more. |
| 6 | **Timeout after the other side saved** | `timeout_after_save` | The other tool saved the contact but never answered. Trying again makes no second copy, and later edits still arrive. |
| 7 | **Delete on one side while the other edits** | `delete_vs_edit` | The deleted contact stays deleted, and nobody else is touched. |
| 8 | **Merge of two contacts** | `contact_merge` | Two contacts become one on both sides, with the same details, and later edits still arrive. |
| 9 | **Field missing against field emptied** | `missing_vs_cleared` | A field left out of an edit keeps its value. A field emptied on purpose is emptied on both sides. |
| 10 | **Time zones and clock differences** | `timezone_and_clock_skew` | The truly newer edit wins across time zones, and when one tool's clock runs ten minutes fast. |
| 11 | **Opt-out must always win** | `opt_out_wins` | Once someone opts out on one side, a "not opted out" from the other side never undoes it, at the same time or later. |
| 12 | **Opted out before the first sync** | `opt_out_first_copy` | Someone who already opted out is opted out on both sides after one sync, also when both tools already had the contact. |
| 13 | **Merging away an opted-out contact** | `opt_out_merge` | If a contact that opted out is merged into one that did not, the remaining contact is opted out. |
| 14 | **Big first import** | `large_initial_import` | All 175 contacts match on every field, with no copies on the next run, and edits near both ends of the list arrive. |
| 15 | **Rate limit in the middle of a batch** | `rate_limit_mid_batch` | When a tool says "too many requests" part-way, everyone still arrives once. |
| 16 | **Retry after a crash** | `crash_and_retry` | After the sync dies part-way and restarts, everyone has arrived once. |
| 17 | **Emails differing in capitals or spaces** | `email_normalization` | The same address typed two ways is one person, with the details from both sides. |
| 18 | **One side suddenly looks empty** | `empty_list` | If a tool wrongly answers "no contacts" once, nobody is deleted or copied twice. |

### Three rules we chose for you

Change the scenario in [`kit/scenarios.py`](kit/scenarios.py) if your written rule is different:

- **Same field:** the newer edit wins. You may prefer "billing always owns the phone number".
- **Delete against edit:** the delete wins. You may prefer to stop and ask a person.
- **Opt-out:** it wins over everything. Scenarios 11 to 13 test that. This is a cautious default, not legal advice.

---

## Reading the results

- **`PASS`:** both sides ended exactly as expected. If a failure had to be forced, there is proof it happened.
- **`FAIL`:** something was lost, copied twice, overwritten or written without need, or the sync crashed. The report says what and where.
- **`COULDN'T CHECK`:** there is no verdict. Your test setup can't do what the scenario needs, there was no proof it did it, or your adapter has a mistake. The report says which.

**The overall result is `PASS` only when all 18 scenarios ran and passed.** Most test accounts can't fake a crash or a timeout. This shows the careful sync with only the basic actions available:

```bash
python3 run.py --sync careful --basic-adapter
```

It passes 7, fails none, and still gets no overall pass. The report ends with:

```text
Not checked, so not passed: duplicate_event, out_of_order_events, same_field_conflict, sync_loop, timeout_after_save, contact_merge, timezone_and_clock_skew, opt_out_merge, rate_limit_mid_batch, crash_and_retry, empty_list
```

Some gaps are normal. A sync that only checks lists on a schedule never receives messages, so scenarios 1, 2 and 5 stay `COULDN'T CHECK`. Go through each gap by hand.

---

## Test your own sync

<img src="assets/how-the-kit-works.jpg" alt="How it works in four steps: the kit checks that both accounts are empty, runs 18 scenarios through an adapter you fill in, compares both sides in full, and deletes only its own contacts" width="100%">

This part needs a developer. The kit talks to your tools through an **adapter**: one short file that turns plain actions such as "create a contact" into calls to your two test accounts.

1. **Make two empty test accounts.** Remove any sample contacts they came with. A full run creates about 440 contacts, and your sync copies each one, so check your plan's limits.
2. **Copy [`templates/my_adapter.py`](templates/my_adapter.py) into the top folder of this repo**, next to `run.py`, for example as `my_sync_adapter.py`. It needs the `kit` folder beside it. Read API keys from environment variables and never write them in the file.
3. **Fill in the seven required methods** below.
4. **Look at both accounts yourself**, then set `I_CONFIRMED_BOTH_ACCOUNTS_ARE_EMPTY_TEST_ACCOUNTS = True` and run `python3 my_sync_adapter.py`.

| Method | Needed? | What it does |
|---|---|---|
| `describe_account(side)` | Yes | Says which account this is. Ask the live connection; don't type a name in. |
| `reset_sync_state()` | Yes | Makes the sync forget its links and waiting work. It must not delete contacts. |
| `create(side, fields)` | Yes | Creates a contact and returns its ID |
| `update(side, record_id, fields)` | Yes | Changes only the fields given. `""` empties a field. |
| `delete(side, record_id)` | Yes | Deletes one contact |
| `list_records(side)` | Yes | Returns every contact from every page, with no filter |
| `run_sync()` | Yes | Runs the sync once, waits until it is done, and returns the number of writes if known |
| `set_time`, `advance_time` | Optional | Control the clocks |
| `merge` | Optional | Merges two contacts |
| `replay_events` | Optional | Repeats, reverses or echoes messages |
| `inject_failure` | Optional | Forces a timeout, rate limit, crash or empty list |

The exact rules are in [`kit/adapter.py`](kit/adapter.py). Two matter most:

- **Optional methods must return proof,** such as how many times the failure happened. No proof means `COULDN'T CHECK`. To force failures, it is often easiest to run your sync against a small fake server you control.
- **`run_sync()` must translate errors.** If your web library raises its own timeout error, catch it and raise the kit's `SyncTimeoutError`. The same goes for rate limits, crashes and deliberate stops.

### What the kit does to protect your accounts

- The runner, not your adapter, shows both account names before the first write.
- It refuses to start if either account holds even one contact the kit did not make, and it checks again before every scenario.
- It deletes contacts one at a time, and only its own. Its contacts have addresses like `crm-sync-kit.repeat@example.com`, on a domain [reserved for examples](https://www.iana.org/help/example-domains).
- It cleans up at the end, also after Ctrl+C, and says so if something is left.

**These checks depend on two things you write.** If `list_records()` hides contacts, the kit can't see that an account is in use. And the kit can't limit what your own sync does. The only real protection is an account with no customers in it.

---

## Before you build a sync

Settle the rules before anyone writes code. [`CHECKLIST.md`](CHECKLIST.md) has the full list. These cause the most trouble when nobody decides:

| Decision | What goes wrong without it |
|---|---|
| **Which fields move both ways** | More fields moving both ways means more conflicts and loops |
| **How contacts are linked** | Matching only by email breaks when a customer changes address |
| **Who wins a conflict** | One team's updates quietly vanish |
| **What a delete or merge does** | Deleted contacts come back |
| **Who can undo an opt-out** | A routine update starts emailing someone who said no |
| **What stops a mass delete** | One faulty answer from one tool empties the other |
| **Who is told when it stops** | Contacts go missing until a customer complains |

---

## Common questions

**Do I need a two-way sync, or is one-way enough?**
Start with one-way for every field you can. For example, billing can own invoices while the CRM owns sales stages, and only contact details move both ways.

**Why isn't editing a few contacts by hand enough?**
Because a hand test covers the calm case. It rarely includes repeated messages, a timeout after saving, a crash part-way, long lists or two edits at once.

**Can I run this on my live CRM at a quiet hour?**
No. The kit refuses to start on an account that holds contacts, and you should not try to get around that.

**My test accounts can't fake timeouts or crashes. Is the kit still useful?**
Yes. In our demo, 7 of the 18 scenarios need only the basic actions, including the big import and two about opt-outs. The rest stay `COULDN'T CHECK` until you can force those failures.

**Can I copy the careful sync into my product?**
No. It forgets everything when it stops, has no logging or alerts, and has never talked to a real CRM.

**Does it work with my CRM and billing tool?**
It can, if both let a program create, edit, delete and list contacts, and if you can run your sync on demand. We have not tried it with any real product.

**Does a full pass mean my sync is safe?**
No. It means these 18 situations ended well in your test accounts. The next section lists what the kit doesn't look at.

---

## How we tested this

- **64 automated tests** cover the verdicts, the account protection, the demo tools and the command line. We ran them on Python 3.10, 3.12 and 3.14.
- **We broke syncs on purpose.** 34 broken versions of the careful sync each fail the scenario meant for that bug, and the tests check the stated reason. A sync that does nothing fails all 18.
- **The careful sync needs no guard against repeated or late messages,** because it never trusts their content. So we wrote a second, message-driven sync for the tests, with five guards. Leaving out any one makes a scenario fail.
- **Some protections in the careful sync are tested outside the 18 scenarios,** because no scenario depends on them: waiting longer after each rate limit, stopping at more than three deletes in one run, and never matching people on a blank or shared email.
- **We acted as careless users too:** unfinished methods, lists cut off after page one, failures that never fire, and real contacts in the account.

**What the kit does not test:**

- **Alerts.** A sync that hides its errors can still pass, as long as its next run repairs the damage.
- How long your sync waits after a rate limit, or whether it would annoy a real tool.
- A contact whose email address changes, people who share an address, or contacts with no email.
- Lists that are cut short instead of empty, or tools that show more than about 170 contacts per page.
- Two copies of the sync running at the same time, and timeouts on edits or deletes.
- Deals, invoices, custom fields, required fields, speed or security.
- Whether your adapter tells the truth. The kit checks edits, deletes and IDs, but has to believe the counts you return.

Run the tests yourself:

```bash
python3 -m unittest discover -s tests
```

Found a mistake? See [CONTRIBUTING.md](CONTRIBUTING.md).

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
