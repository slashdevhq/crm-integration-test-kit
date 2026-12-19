"""The wrapper between the scenarios and your adapter. You do not write or change it.

It refuses to start unless both accounts are empty, deletes only contacts it can show
the kit made, checks that your adapter did what it was asked, and collects proof that
forced failures and repeated notices really happened.
"""
import re
from datetime import datetime
from typing import Any

from .adapter import (
    FIELDS,
    SIDES,
    Counter,
    NotSupported,
    RateLimitError,
    SimulatedCrash,
    SyncAdapter,
    SyncStats,
    SyncStopped,
    SyncTimeoutError,
)

SWITCH = "I_CONFIRMED_BOTH_ACCOUNTS_ARE_EMPTY_TEST_ACCOUNTS"
MAX_CLEANING_ROUNDS = 30  # more than one, in case list_records() only shows one page
KIT_EMAIL = re.compile(r"crm-sync-kit\.[a-z0-9-]+@example\.com")


class SafetyStop(Exception):
    """The kit will not write to these accounts."""


class AdapterProblem(Exception):
    """The adapter is unfinished or wrong, so there is no verdict on the sync."""


class Broken(Exception):
    """The sync did the wrong thing."""


def kit_email(label: str) -> str:
    """A test address nobody can own: example.com is reserved for examples."""
    return f"crm-sync-kit.{label}@example.com"


def clean_email(value: Any) -> str:
    return str(value or "").strip().lower()


class SafeAdapter:
    def __init__(self, adapter: SyncAdapter) -> None:
        self._adapter = adapter
        self._made: dict[str, set[str]] = {side: set() for side in SIDES}
        self._forget_scenario()

    def _forget_scenario(self) -> None:
        self._unconfirmed: dict[tuple[str, str], dict[str, Any] | None] = {}
        self._proofs: list[tuple[str, int, Counter]] = []
        self._failure_forced = False

    # --- Protecting the accounts ---

    def open(self) -> None:
        """Show both accounts and refuse unless they hold nothing but kit contacts."""
        if getattr(self._adapter, SWITCH, None) is not True:
            raise SafetyStop(
                f"Nothing was changed. Connect two empty test accounts, never live "
                f"customer data, then set {SWITCH} = True in your adapter."
            )
        try:
            for side in SIDES:
                name = str(self._call("describe_account", side) or "").strip()
                if not name:
                    raise SafetyStop(f"describe_account({side!r}) did not name an account.")
                count = len(self._rows(side))
                print(f"{self._adapter.name}: {side} = {name} ({count} contacts)")
            self._refuse_strangers()
        except (AdapterProblem, NotSupported) as exc:
            raise SafetyStop(f"Could not check that both accounts are empty: {exc}") from exc

    def prepare(self) -> None:
        """Before each scenario: check the accounts again, then start clean."""
        self._refuse_strangers()
        self.delete_own()
        self._call("reset_sync_state")
        self._forget_scenario()

    def delete_own(self) -> None:
        """Delete the kit's contacts and nothing else. Already gone is fine."""
        for side in SIDES:
            error = "something keeps adding them back, perhaps a sync that is still running"
            for _ in range(MAX_CLEANING_ROUNDS):
                before = {row["id"] for row in self.list_records(side)}
                if not before:
                    break
                for record_id in before:
                    try:
                        self._call("delete", side, record_id)
                    except AdapterProblem as exc:
                        error = str(exc)  # Perhaps already gone. The next list decides.
                if before & {row["id"] for row in self.list_records(side)}:
                    raise AdapterProblem(f"a test contact could not be deleted from {side}: {error}")
            else:
                raise AdapterProblem(f"{side} could not be emptied of test contacts: {error}")

    def _is_ours(self, side: str, row: dict[str, Any]) -> bool:
        email = clean_email(row["email"])
        return bool(KIT_EMAIL.fullmatch(email)) or (not email and row["id"] in self._made[side])

    def _strangers(self) -> dict[str, int]:
        counts = {
            side: sum(not self._is_ours(side, row) for row in self._rows(side)) for side in SIDES
        }
        return {side: n for side, n in counts.items() if n}

    def _refuse_strangers(self) -> None:
        for side, n in self._strangers().items():
            raise SafetyStop(
                f"{side} holds {n} contact(s) this kit did not make. It only runs on empty "
                f"test accounts and never deletes contacts that are not its own."
            )

    # --- Calling the adapter ---

    def _call(self, method: str, *args: Any) -> Any:
        try:
            return getattr(self._adapter, method)(*args)
        except NotSupported:
            raise
        except NotImplementedError:
            raise AdapterProblem(f"{method}() is not finished yet") from None
        except Exception as exc:
            raise AdapterProblem(f"{method}() raised {type(exc).__name__}: {exc}") from exc

    def _rows(self, side: str) -> list[dict[str, Any]]:
        rows = self._call("list_records", side)
        if not isinstance(rows, list):
            raise AdapterProblem("list_records() must return a list")
        clean = []
        for row in rows:
            missing = [f for f in ("id", *FIELDS) if not isinstance(row, dict) or f not in row]
            if missing:
                raise AdapterProblem(f"list_records() left out {', '.join(missing)}")
            if not isinstance(row["opted_out"], bool):
                raise AdapterProblem("list_records() must give opted_out as True or False")
            text = {f: str(row[f] or "") for f in FIELDS if f != "opted_out"}
            clean.append({"id": str(row["id"]), **text, "opted_out": row["opted_out"]})
        return clean

    def list_records(self, side: str) -> list[dict[str, Any]]:
        """The kit's own contacts on one side."""
        return [row for row in self._rows(side) if self._is_ours(side, row)]

    def create(self, side: str, fields: dict[str, Any]) -> str:
        if not KIT_EMAIL.fullmatch(clean_email(fields["email"])):
            raise ValueError("scenarios must use kit_email() addresses")
        record_id = self._call("create", side, dict(fields))
        if record_id is None:
            raise AdapterProblem("create() did not return the new contact's ID")
        self._made[side].add(str(record_id))
        self._unconfirmed[side, str(record_id)] = dict(fields)
        return str(record_id)

    def update(self, side: str, record_id: str, fields: dict[str, Any]) -> None:
        self._call("update", side, record_id, dict(fields))
        earlier = self._unconfirmed.get((side, record_id)) or {}
        self._unconfirmed[side, record_id] = {**earlier, **fields}

    def delete(self, side: str, record_id: str) -> None:
        self._call("delete", side, record_id)
        self._unconfirmed[side, record_id] = None

    def merge(self, side: str, keep_id: str, drop_id: str) -> None:
        self._confirm_changes()
        self._call("merge", side, keep_id, drop_id)
        self._unconfirmed[side, drop_id] = None

    def _confirm_changes(self) -> None:
        """Check the adapter really made the test's changes, before judging the sync."""
        rows = {(side, row["id"]): row for side in SIDES for row in self._rows(side)}
        for (side, record_id), fields in self._unconfirmed.items():
            row = rows.get((side, record_id))
            if fields is None:
                if row is not None:
                    raise AdapterProblem(f"a deleted or merged contact is still listed on {side}")
                continue
            if row is None:
                raise AdapterProblem(
                    f"list_records() does not show a contact just created on {side}. Read every "
                    f"page, and check the ID that create() returns"
                )
            for field, value in fields.items():
                same = clean_email(row[field]) == clean_email(value) if field == "email" else (
                    row[field] == value)
                if not same:
                    raise AdapterProblem(
                        f"{field} was set to {value!r} on {side} but reads back {row[field]!r}"
                    )
        self._unconfirmed.clear()

    def run_sync(self, allow: tuple[type[Exception], ...] = ()) -> SyncStats | None:
        """Run the sync once. Returns None if it stopped with an error in `allow`."""
        self._confirm_changes()
        try:
            stats = self._adapter.run_sync()
        except NotSupported:
            raise
        except NotImplementedError:
            raise AdapterProblem("run_sync() is not finished yet") from None
        except allow:
            return None
        except (SyncTimeoutError, RateLimitError) as exc:
            if not self._failure_forced:
                raise AdapterProblem(
                    f"a real {type(exc).__name__} interrupted this test. Run it again: {exc}"
                ) from exc
            raise Broken(f"The sync still stops with {type(exc).__name__}: {exc}") from exc
        except (SimulatedCrash, SyncStopped) as exc:
            raise Broken(f"The sync stopped with {type(exc).__name__}: {exc}") from exc
        except Exception as exc:
            text = f"run_sync() raised {type(exc).__name__}: {exc}"
            if self._failure_forced:
                raise AdapterProblem(
                    f"{text}. After a forced failure, run_sync() must raise the kit's own "
                    f"error types (SyncTimeoutError, RateLimitError, SimulatedCrash, SyncStopped)"
                ) from exc
            raise Broken(f"{text}. The sync crashed, or run_sync() itself has a bug") from exc
        if not isinstance(stats, SyncStats):
            raise AdapterProblem("run_sync() must return SyncStats")
        return stats

    # --- Optional controls, with proof ---

    def set_time(self, side: str, iso_timestamp: str) -> None:
        now = self._call("set_time", side, iso_timestamp)
        try:
            worked = datetime.fromisoformat(now) == datetime.fromisoformat(iso_timestamp)
        except (TypeError, ValueError):
            worked = False
        if not worked:
            raise NotSupported(f"no proof the clock moved: set_time() returned {now!r}")

    def advance_time(self, seconds: int) -> None:
        moved = self._call("advance_time", seconds)
        if not isinstance(moved, (int, float)) or moved < seconds:
            raise NotSupported(f"no proof the clocks moved: advance_time() returned {moved!r}")

    def replay_events(self, side: str, mode: str) -> None:
        counter = self._call("replay_events", side, mode)
        needed = 2 if mode == "reverse" else 1
        self._proofs.append((f"notices delivered ({mode})", needed, counter))

    def inject_failure(self, side: str, kind: str, after: int = 0, count: int = 1) -> None:
        counter = self._call("inject_failure", side, kind, after, count)
        self._failure_forced = True
        self._proofs.append((f"failures forced ({kind})", 1, counter))

    def finish(self) -> None:
        """Last checks before a scenario may pass."""
        for side, n in self._strangers().items():
            raise Broken(
                f"{side} now holds {n} contact(s) without a kit test email. The sync probably "
                f"lost or changed the address. The kit will not delete them"
            )
        for what, needed, counter in self._proofs:
            seen = counter() if callable(counter) else None
            if not isinstance(seen, int) or seen < needed:
                raise NotSupported(f"no proof this was tested: {what}: {seen}")
