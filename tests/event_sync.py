"""A sync that trusts change notices, used to test the scenarios themselves.

The careful demo sync compares full lists, so repeated or late notices cannot hurt it and
it needs no guard against them. A notice-driven sync does. Each guard here can be left
out, and then a scenario must fail. It does not handle merges, crashes or old contacts.
"""
from demo.systems import parse_utc

GUARDS = ("skip repeats", "skip own writes", "skip older edits", "remember deletes", "keep opt-outs")


class EventSync:
    without = ""

    def __init__(self, crm, billing):
        self.systems = {"crm": crm, "billing": billing}
        self.reset()

    def reset(self):
        self.seen = set()
        self.contacts = {}  # (side, id) -> one shared entry per person

    def has(self, guard):
        assert guard in GUARDS
        return guard != self.without

    def run_sync(self):
        for side, system in self.systems.items():
            for event in system.read_events():
                self.handle(side, event)
            system.clear_events()

    def handle(self, side, event):
        if self.has("skip repeats") and event["event_id"] in self.seen:
            return
        self.seen.add(event["event_id"])
        if self.has("skip own writes") and event["actor"] == "sync":
            return
        person = self.contacts.get((side, event["record_id"]))
        if event["kind"] == "create":
            person = {"ids": {side: event["record_id"]}, "values": dict(event["fields"]),
                      "times": {}, "deleted": False}
            self.copy(side, person)
        elif event["kind"] == "delete":
            person["deleted"] = True
            other = "billing" if side == "crm" else "crm"
            if self.systems[other].get(person["ids"][other]):
                self.systems[other].sync_delete(person["ids"][other])
        else:
            self.update(side, person, event)

    def copy(self, side, person):
        other = "billing" if side == "crm" else "crm"
        person["ids"][other] = self.systems[other].sync_create(person["values"])
        for where, record_id in person["ids"].items():
            self.contacts[where, record_id] = person

    def update(self, side, person, event):
        other = "billing" if side == "crm" else "crm"
        changes, at = {}, parse_utc(event["at"])
        for field, value in event["fields"].items():
            if self.has("keep opt-outs") and field == "opted_out":
                value = value or person["values"][field]
                if value and not self.systems[side].get(event["record_id"])["opted_out"]:
                    self.systems[side].sync_update(event["record_id"], {"opted_out": True})
            elif self.has("skip older edits") and at < person["times"].get(field, at):
                continue
            person["times"][field] = at
            changes[field] = value
        person["values"].update(changes)
        if person["deleted"] or not self.systems[other].get(person["ids"][other]):
            if not self.has("remember deletes"):
                self.copy(side, person)
        elif changes:
            self.systems[other].sync_update(person["ids"][other], changes)
