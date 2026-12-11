"""Fingerprint enrollment, deletion and two-finger registration logic for DBVS.

This module holds the *protocol and rules* used by the Admin panel.  It speaks
the existing Arduino serial protocol (ENROLL:<id>, DELETE:<id>, and the replies
the sketch already sends) and never talks to Tkinter, so it can be tested
without a window.  The real hardware does the real work:

* The R307S sensor itself decides whether a finger is already enrolled (the
  sketch runs ``fingerFastSearch`` after the first scan and answers
  ``DUPLICATE:<id>``).  Nothing here simulates enrollment or identification.
* Each voter ends up with TWO template IDs.  A registration is only complete
  when both were stored; if the second one fails the first one is removed again
  (or the administrator retries the second finger) so no orphan templates are
  left behind and no half-registered voter is ever saved.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Optional

import database

ENROLL_TIMEOUT = 90
DELETE_TIMEOUT = 20
MIN_FINGERPRINT_ID = 1
MAX_FINGERPRINT_ID = 127          # limit enforced by the Arduino sketch
FINGER_SWAP_SECONDS = 3.0         # time given to lift finger 1 before finger 2

# Arduino replies that report an enrollment/deletion problem.
HARDWARE_ERRORS = (
    "COMMUNICATION_ERROR",
    "IMAGE_ERROR",
    "IMAGE_CONVERSION_ERROR",
    "MODEL_ERROR",
    "STORE_ERROR",
    "FLASH_ERROR",
    "BAD_LOCATION",
    "INVALID_ID",
    "UNKNOWN_COMMAND",
    "BUSY",
)

# Arduino progress lines -> neutral event names shown by the UI.
PROGRESS_EVENTS = {
    "PLACE_FINGER": "place",
    "IMAGE_TAKEN": "image",
    "REMOVE_FINGER": "remove",
    "PLACE_SAME_FINGER": "place_same",
    "CREATING_MODEL": "model",
    "CHECKING_DUPLICATE": "checking",
    "FINGERPRINT_NEW": "new",
}


@dataclass
class SerialIO:
    """The few serial operations needed.  admin.py wires these to its port."""

    ensure: Callable[[], bool]              # open the port if needed
    clear: Callable[[], None]               # drop stale input
    send: Callable[[str], bool]             # write one command line
    readline: Callable[[float], Optional[str]]
    reset: Callable[[], None]               # close port (Arduino reboots on reopen)


@dataclass
class EnrollOutcome:
    ok: bool
    code: str                               # SUCCESS / DUPLICATE / MISMATCH / TIMEOUT /
    fp_id: int                              # NOT_CONNECTED / SEND_FAILED / HARDWARE
    reason: str = ""
    duplicate_id: Optional[int] = None


@dataclass
class DualHooks:
    status: Callable[[int, str], None]                   # (stage 1|2, event)
    ask_retry_second: Callable[[str], bool]              # True = retry 2nd finger
    owner_of: Callable[[int], Optional[tuple]]           # fp id -> (voter_id, name) | None
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.time


@dataclass
class DualOutcome:
    ok: bool
    ids: tuple = ()
    reason: str = ""
    notes: list = field(default_factory=list)


# ---------------------------------------------------------------------------
# ID ALLOCATION
# ---------------------------------------------------------------------------

def next_free_ids(used, count: int = 2) -> list[int]:
    """The ``count`` lowest sensor slots not owned by any registered voter."""
    used = set(used)
    free = [
        fp_id
        for fp_id in range(MIN_FINGERPRINT_ID, MAX_FINGERPRINT_ID + 1)
        if fp_id not in used
    ]
    return free[:count] if len(free) >= count else []


# ---------------------------------------------------------------------------
# SINGLE TEMPLATE OPERATIONS (real Arduino protocol)
# ---------------------------------------------------------------------------

def enroll_template(
    io: SerialIO,
    fp_id: int,
    on_event: Callable[[str], None],
    timeout: float = ENROLL_TIMEOUT,
    clock: Callable[[], float] = time.time,
) -> EnrollOutcome:
    """Enroll one finger into sensor slot ``fp_id`` using ENROLL:<id>."""
    if not io.ensure():
        return EnrollOutcome(False, "NOT_CONNECTED", fp_id, "Arduino is not connected.")

    io.clear()
    if not io.send(f"ENROLL:{fp_id}"):
        io.reset()
        return EnrollOutcome(
            False, "SEND_FAILED", fp_id,
            "Unable to send the enrollment command to the Arduino.",
        )

    deadline = clock() + timeout
    while clock() < deadline:
        line = io.readline(1)
        if not line:
            continue

        if line in PROGRESS_EVENTS:
            on_event(PROGRESS_EVENTS[line])
        elif line.startswith("ENROLL_SUCCESS:"):
            try:
                stored_id = int(line.split(":", 1)[1])
            except ValueError:
                stored_id = -1
            if stored_id != fp_id:
                return EnrollOutcome(
                    False, "HARDWARE", fp_id,
                    f"Sensor reported an unexpected storage slot: {line}",
                )
            return EnrollOutcome(True, "SUCCESS", fp_id)
        elif line.startswith("DUPLICATE:"):
            try:
                duplicate_id = int(line.split(":", 1)[1])
            except ValueError:
                duplicate_id = None
            return EnrollOutcome(
                False, "DUPLICATE", fp_id,
                "This fingerprint is already enrolled on the sensor.",
                duplicate_id,
            )
        elif line == "FINGER_MISMATCH":
            return EnrollOutcome(
                False, "MISMATCH", fp_id,
                "The two scans of the finger did not match. Please try again.",
            )
        elif line in HARDWARE_ERRORS:
            if line == "COMMUNICATION_ERROR":
                io.reset()
            return EnrollOutcome(
                False, "HARDWARE", fp_id, f"Hardware/Communication error: {line}"
            )

    # The Arduino stays inside its enrollment loop until it is rebooted, so
    # close the port; reopening it resets the board.
    io.reset()
    return EnrollOutcome(False, "TIMEOUT", fp_id, "Fingerprint enrollment timed out.")


def delete_template(
    io: SerialIO,
    fp_id: int,
    timeout: float = DELETE_TIMEOUT,
    clock: Callable[[], float] = time.time,
) -> tuple[bool, str]:
    """Delete one template from the sensor using DELETE:<id>."""
    if not io.ensure():
        return False, "Arduino is not connected."

    io.clear()
    if not io.send(f"DELETE:{fp_id}"):
        io.reset()
        return False, "Unable to send the deletion command."

    deadline = clock() + timeout
    while clock() < deadline:
        line = io.readline(1)
        if not line:
            continue
        if line == f"DELETE_SUCCESS:{fp_id}":
            return True, ""
        if line in ("DELETE_ERROR", "BAD_LOCATION", "COMMUNICATION_ERROR",
                    "UNKNOWN_COMMAND", "INVALID_ID", "BUSY"):
            return False, f"Hardware error: {line}"

    io.reset()
    return False, "Deletion timed out."


def _delete_with_retry(io: SerialIO, fp_id: int, attempts: int = 2) -> tuple[bool, str]:
    reason = ""
    for _ in range(attempts):
        ok, reason = delete_template(io, fp_id)
        if ok:
            return True, ""
    return False, reason


# ---------------------------------------------------------------------------
# TWO-FINGER REGISTRATION
# ---------------------------------------------------------------------------

def _explain_failure(
    io: SerialIO,
    hooks: DualHooks,
    stage: int,
    outcome: EnrollOutcome,
    first_id: Optional[int],
) -> str:
    """Turn a failed enrollment into a message; clean up stale templates."""
    if outcome.code != "DUPLICATE":
        return outcome.reason

    duplicate_id = outcome.duplicate_id
    if stage == 2 and duplicate_id is not None and duplicate_id == first_id:
        return (
            "This is the same finger that was used for the first fingerprint. "
            "Please use a DIFFERENT finger."
        )

    owner = hooks.owner_of(duplicate_id) if duplicate_id is not None else None
    if owner is not None:
        voter_id, name = owner
        return (
            "This fingerprint is already registered to another voter "
            f"({name}, Voter ID {voter_id}, Fingerprint ID {duplicate_id}). "
            "The same fingerprint cannot be registered twice."
        )

    # The sensor knows this finger but no voter owns it: a leftover template
    # from an unfinished registration.  Remove it so the finger can be enrolled.
    if duplicate_id is None:
        return outcome.reason
    ok, why = _delete_with_retry(io, duplicate_id)
    if ok:
        return (
            f"A leftover fingerprint template (ID {duplicate_id}) from an earlier "
            "unfinished registration was found and removed. Please enroll this finger again."
        )
    return (
        f"A leftover fingerprint template (ID {duplicate_id}) from an earlier unfinished "
        f"registration blocks this finger and could not be removed ({why})."
    )


def run_dual_enrollment(
    io: SerialIO,
    first_id: int,
    second_id: int,
    hooks: DualHooks,
) -> DualOutcome:
    """Enroll two DIFFERENT fingers into slots ``first_id`` and ``second_id``.

    Returns ``DualOutcome(ok=True, ids=(first_id, second_id))`` only when both
    templates were stored on the sensor.  On any failure that leaves the first
    template behind, it is deleted again and ``notes`` says whether that worked.
    The caller saves the voter record afterwards (and must call
    ``delete_templates`` if saving fails).
    """
    first = enroll_template(
        io, first_id, lambda event: hooks.status(1, event), clock=hooks.clock
    )
    if not first.ok:
        return DualOutcome(False, reason=_explain_failure(io, hooks, 1, first, None))

    hooks.status(1, "done")
    hooks.sleep(FINGER_SWAP_SECONDS)
    hooks.status(2, "begin")

    while True:
        second = enroll_template(
            io, second_id, lambda event: hooks.status(2, event), clock=hooks.clock
        )
        if second.ok:
            hooks.status(2, "done")
            return DualOutcome(True, ids=(first_id, second_id))

        reason = _explain_failure(io, hooks, 2, second, first_id)
        if hooks.ask_retry_second(reason):
            hooks.status(2, "retry")
            hooks.sleep(1.0)
            continue

        # Administrator gave up: do not leave the first template orphaned.
        notes = []
        ok, why = _delete_with_retry(io, first_id)
        if ok:
            notes.append(f"The first fingerprint (ID {first_id}) was removed from the sensor.")
        else:
            notes.append(
                f"The first fingerprint (ID {first_id}) could NOT be removed from the sensor "
                f"({why}). It is not linked to any voter and will be cleaned up automatically "
                "the next time that finger is enrolled."
            )
        return DualOutcome(False, reason=reason, notes=notes)


def delete_templates(io: SerialIO, fp_ids) -> list[str]:
    """Delete several templates; returns one message per template that failed."""
    problems = []
    for fp_id in fp_ids:
        ok, why = _delete_with_retry(io, fp_id)
        if not ok:
            problems.append(f"Fingerprint ID {fp_id}: {why}")
    return problems


# ---------------------------------------------------------------------------
# DEREGISTRATION (BOTH FINGERPRINTS)
# ---------------------------------------------------------------------------

def deregister_voter(
    io: SerialIO,
    voter_id: str,
    load_voters: Callable[[], dict],
    save_voters: Callable[[dict], bool],
) -> tuple[bool, str]:
    """Delete all of a voter's fingerprint templates, then the voter record.

    Only the templates that belong to THIS voter are ever sent to the sensor.
    The voter record is shrunk after every successful template deletion, so if
    something fails half-way the record never claims a template that is gone.
    """
    voters = load_voters()
    voter = voters.get(voter_id)
    if voter is None:
        return False, "Voter not found."

    for fp_id in list(database.voter_fingerprint_ids(voter)):
        ok, why = delete_template(io, fp_id)
        if not ok:
            return False, (
                f"Fingerprint ID {fp_id} could not be deleted from the sensor: {why}\n\n"
                "The voter record was kept. Please try again."
            )

        voters = load_voters()
        current = voters.get(voter_id)
        if current is None:
            return True, ""
        remaining = [x for x in database.voter_fingerprint_ids(current) if x != fp_id]
        if remaining:
            current["fingerprint_ids"] = remaining
            current["fingerprint_id"] = remaining[0]
        else:
            voters.pop(voter_id, None)
        if not save_voters(voters):
            return False, "voters.json could not be updated."
        if not remaining:
            return True, ""

    # No template to delete (voter had no valid fingerprint ID): remove record.
    voters = load_voters()
    voters.pop(voter_id, None)
    if not save_voters(voters):
        return False, "voters.json could not be updated."
    return True, ""
