# Pre-build checklist for a two-way CRM sync

Settle these questions in writing before anyone writes sync code. Most sync bugs happen because two teams assumed different answers.

**Warning: test every rule below in dedicated test accounts only, never against live customer data.**

---

## 1. Do you really need two-way sync?

- [ ] **Which fields truly need to move in both directions?** Keep every field one-way unless people genuinely edit it in both tools (for example, billing owns invoice status; CRM owns sales stage).
- [ ] **What is the system of record for each shared field?** Write down one owner per field in a table before coding.

## 2. Matching records and formatting

- [ ] **What links a contact across both tools?** Prefer storing each system's permanent ID on a mapping table or external-ID field, not matching only by email forever.
- [ ] **How are emails cleaned before matching?** Agree to trim spaces and compare in lower case so `Alex@Example.com ` and `alex@example.com` link to one person.
- [ ] **How are phone numbers, names and dates formatted?** Decide whether one side reformats values on save (which can look like a fresh edit and trigger a loop).

## 3. Conflicts, clocks and blank fields

- [ ] **When both sides edit the same field between syncs, who wins?** Pick one clear rule: newest UTC timestamp, or a fixed owner (such as CRM wins for name, billing wins for address).
- [ ] **When both sides edit different fields, do both changes survive?** Confirm the sync merges field by field instead of overwriting the entire record.
- [ ] **How are time zones and clock differences handled?** Store and compare timestamps in UTC, and track the last-synced value of each field so a fast clock on one server cannot block a later edit on the other.
- [ ] **What is the difference between a missing field and an emptied field?** Agree that omitting a field from a payload leaves the old value intact, while explicitly sending an empty value clears it.

## 4. Deletes, merges and opt-outs

- [ ] **What happens if one side deletes a contact while the other edits it?** Pick one rule: delete wins (record a tombstone so the contact is not recreated), archive both sides, or unlink and alert a human. Never let a stale edit silently recreate a deleted contact or crash the sync.
- [ ] **What happens when someone merges two duplicate contacts?** Confirm the sync detects the merge, updates its ID link and removes or merges the duplicate on the other side.
- [ ] **Does marketing opt-out always win?** Decide whether an opt-out on either side locks both sides to opted out, and who is allowed to turn it back on.

## 5. Loops, retries and failures

- [ ] **How does the sync recognize its own writes?** Use a dedicated sync user, origin tag or field-value diff so an echoed webhook stops at zero extra writes.
- [ ] **What happens if the same webhook arrives twice or out of order?** Deduplicate by event ID and reject older updates using event timestamps.
- [ ] **What happens when a write times out after the other side already saved?** Use an idempotency key or check for the contact before retrying a create, so retries link the record instead of creating a duplicate.
- [ ] **How does the sync handle big first imports, rate limits and crashes?** Read every API page, back off and retry on rate limits without skipping records, and save progress per record so restarting after a crash creates zero duplicates.

## 6. Operations and monitoring

- [ ] **Who gets alerted when the sync stops or drops records?** Name a specific person or inbox, and decide how you will compare contact counts between both systems each week.
- [ ] **Where are the test accounts?** Confirm you have isolated test accounts with made-up data (`example.com`, `555-01xx`) for testing every change before release.
