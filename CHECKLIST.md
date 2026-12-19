# Checklist before you build a two-way CRM sync

Answer these in writing before anyone writes code. Many sync problems start because two teams assumed different answers. "CRM" and "billing" stand for whichever two tools you connect.

**Test every rule in empty test accounts, never on live customer data.**

## 1. Do you need two-way at all?

- [ ] **Which fields must move in both directions?** Keep a field one-way unless people really edit it in both tools.
- [ ] **Which tool owns each field?** Make a table with one owner per field.

## 2. Matching people

- [ ] **How does the sync know two records are the same person?** Store both tools' permanent IDs side by side. Matching only by email breaks when someone changes address.
- [ ] **How are emails compared?** Ignore capitals and extra spaces, so ` Alex@Example.com` and `alex@example.com` are one person.
- [ ] **What if there is no email, or two people share one?** Never match on a blank. Let a person decide when it is unclear.
- [ ] **Does either tool rewrite phone numbers or names when it saves them?** That can look like a new edit and start a loop.

## 3. Conflicts and clocks

- [ ] **Both sides changed the same field. Who wins?** Pick one: the newest edit, or a fixed owner.
- [ ] **Both sides changed different fields. Do both edits survive?** They only do if the sync copies single fields, not whole contacts.
- [ ] **What if the tools' clocks disagree?** Store times in one time zone (UTC, the world standard). Also remember the last value the sync saw, so a fast clock can't block a later edit.
- [ ] **Is "no phone sent" different from "phone removed"?** A field left out must stay as it is. A field emptied on purpose must be emptied on the other side.

## 4. Deletes, merges and opt-outs

- [ ] **One side deletes a contact while the other edits it. What happens?** Pick one: the delete wins, both are archived, or a person decides. If the delete wins, keep a note of it so the contact doesn't come back.
- [ ] **What stops the sync if it suddenly wants to delete many contacts?** Set a limit, for example "more than 3 in one run", and make it stop and ask a person. If one tool wrongly answers "no contacts", a sync without a limit can empty the other.
- [ ] **What happens when two contacts are merged?** The other tool must end with one contact too.
- [ ] **Does an opt-out always win?** Also for new contacts, existing contacts linked for the first time, and merges. Decide who may undo one, and how.

## 5. Repeats, retries and failures

- [ ] **How does the sync recognise its own changes?** Otherwise its own update comes back as news and it starts writing in circles.
- [ ] **What if the same message arrives twice, late or in the wrong order?** Each message should have an ID and a time, or the sync should look up the current contact instead of trusting the message.
- [ ] **What if a tool saves a contact but never answers?** Look for the contact before creating it again.
- [ ] **What happens on a big first import?** Tools hand out long lists in pages. The sync must read every page, on every run.
- [ ] **What if a tool says "too many requests"?** Wait, try again, and skip nobody.
- [ ] **What if the sync crashes half-way?** It must carry on without making copies.

## 6. Running it

- [ ] **Who is told when the sync stops or skips someone?** Name a person and say how they are told. This kit does not test alerts, so test that yourself.
- [ ] **How will you notice slow drift?** For example, compare the number of contacts in both tools every week.
- [ ] **How do you switch it off quickly?** Know who can, and what happens to changes made while it is off.
- [ ] **Where are the two empty test accounts?** Keep them, and run the tests again before every change.
