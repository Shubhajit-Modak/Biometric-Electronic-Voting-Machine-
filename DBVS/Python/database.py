"""
Shared JSON database layer for DBVS.

Canonical data formats:
- voters.json:     {"voter_id": {"name": str,
                                 "fingerprint_ids": [int, int],
                                 "fingerprint_id": int}}
                   One voter owns up to two fingerprint templates.
                   "fingerprint_ids" is the full list; "fingerprint_id" is kept
                   (always equal to the first id) so older code and older
                   single-fingerprint records keep working.
- candidates.json: [{"id": int, "name": str, ...}, ...]
- votes.json:      {"candidate1": int, "candidate2": int, ...}
- voted.json:      {"voter_id": {"name": str, "fingerprint_id": int}}
                   Keyed by VOTER, never by fingerprint: this is the one shared
                   voting status, so a vote cast with either fingerprint blocks
                   the other one too. "fingerprint_id" records which finger was
                   used.
The module accepts the legacy list/dict variants when reading, but writes
the canonical formats above. A vote is recorded only after checking that the
voter exists, has not voted, and the candidate exists.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parent
VOTERS_FILE = BASE_DIR / "voters.json"
CANDIDATES_FILE = BASE_DIR / "candidates.json"
VOTES_FILE = BASE_DIR / "votes.json"
VOTED_FILE = BASE_DIR / "voted.json"

_LOCK = threading.RLock()


class DatabaseError(RuntimeError):
    """Raised when a database file cannot safely be read or written."""


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as file:
            return json.load(file)
    except (OSError, json.JSONDecodeError) as exc:
        # Do not silently replace corrupt data with an empty database.
        raise DatabaseError(f"Cannot read {path.name}: {exc}") from exc


def _atomic_write_json(path: Path, data: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=path.parent,
            prefix=path.name + ".",
            suffix=".tmp",
            delete=False,
        ) as file:
            temp_name = file.name
            json.dump(data, file, indent=4, ensure_ascii=False)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp_name, path)
    except (OSError, TypeError, ValueError) as exc:
        if temp_name and os.path.exists(temp_name):
            try:
                os.remove(temp_name)
            except OSError:
                pass
        raise DatabaseError(f"Cannot save {path.name}: {exc}") from exc


def load_json(filename: str | os.PathLike, default: Any = None) -> Any:
    """Compatibility helper for reading a JSON file."""
    return _read_json(Path(filename), default)


def save_json(filename: str | os.PathLike, data: Any) -> bool:
    """Compatibility helper; returns False rather than hiding a save failure."""
    try:
        _atomic_write_json(Path(filename), data)
        return True
    except DatabaseError:
        return False


def voter_fingerprint_ids(voter: Any) -> list[int]:
    """All fingerprint template IDs owned by ``voter`` (new list + legacy id)."""
    if not isinstance(voter, dict):
        return []
    sources: list[Any] = []
    raw = voter.get("fingerprint_ids")
    if isinstance(raw, (list, tuple)):
        sources.extend(raw)
    sources.append(voter.get("fingerprint_id"))

    ids: list[int] = []
    for item in sources:
        if isinstance(item, bool):
            continue
        try:
            value = int(item)
        except (TypeError, ValueError):
            continue
        if value >= 1 and value not in ids:
            ids.append(value)
    return ids


def _normalise_voters(data: Any) -> dict[str, dict]:
    result: dict[str, dict] = {}
    if isinstance(data, dict):
        entries = data.items()
    elif isinstance(data, list):
        entries = ((str(v.get("voter_id", v.get("id", ""))), v) for v in data if isinstance(v, dict))
    else:
        raise DatabaseError("voters.json must contain an object or array")

    for voter_id, raw in entries:
        if not isinstance(raw, dict):
            continue
        voter = dict(raw)
        voter.pop("has_voted", None)
        voter.pop("voted", None)
        voter.setdefault("name", "")
        # Legacy records have only "fingerprint_id"; new ones have a list.
        # Both forms are normalised so every voter has "fingerprint_ids".
        ids = voter_fingerprint_ids(voter)
        voter["fingerprint_ids"] = ids
        voter["fingerprint_id"] = ids[0] if ids else None
        # voter["has_voted"] = bool(voter.get("has_voted", voter.get("voted", False)))
        # voter["voted"] = voter["has_voted"]
        result[str(voter_id)] = voter
    return result


def _normalise_candidates(data: Any) -> list[dict]:
    if isinstance(data, list):
        candidates = data
    elif isinstance(data, dict):
        candidates = []
        for key, raw in data.items():
            if isinstance(raw, dict):
                candidate = dict(raw)
                candidate.setdefault("id", key)
                candidates.append(candidate)
    else:
        raise DatabaseError("candidates.json must contain an array or object")
    return [dict(c) for c in candidates if isinstance(c, dict)]


def _normalise_votes(data: Any) -> dict[str, int]:
    if not isinstance(data, dict):
        raise DatabaseError("votes.json must contain an object")
    result = {}
    for key, value in data.items():
        try:
            result[str(key)] = max(0, int(value))
        except (TypeError, ValueError):
            raise DatabaseError(f"Invalid vote count for {key!r}")
    return result


def _normalise_voted(data: Any) -> dict[str, dict]:
    if isinstance(data, dict):
        source = data.items()
    elif isinstance(data, list):
        source = (
            (str(v.get("voter_id", v.get("id", ""))), v)
            for v in data if isinstance(v, dict)
        )
    else:
        raise DatabaseError("voted.json must contain an object or array")
    result = {}
    for voter_id, raw in source:
        if isinstance(raw, dict):
            result[str(voter_id)] = dict(raw)
    return result


def get_voters() -> dict[str, dict]:
    with _LOCK:
        return _normalise_voters(_read_json(VOTERS_FILE, {}))


def save_voters(voters: dict) -> None:
    if not isinstance(voters, dict):
        raise DatabaseError("Voters must be supplied as a dictionary keyed by voter ID")
    with _LOCK:
        normalised = _normalise_voters(voters)
        owners: dict[int, str] = {}
        for voter_id, voter in normalised.items():
            for fp_id in voter["fingerprint_ids"]:
                if fp_id in owners and owners[fp_id] != voter_id:
                    raise DatabaseError(
                        f"Fingerprint ID {fp_id} is already assigned to voter "
                        f"{owners[fp_id]!r} and cannot also belong to {voter_id!r}."
                    )
                owners[fp_id] = voter_id
        _atomic_write_json(VOTERS_FILE, normalised)


def _find_voter_entry(voters: dict, fingerprint_id: Any) -> tuple[str | None, dict | None]:
    """Return (voter_id, voter) owning ``fingerprint_id`` - first OR second finger."""
    try:
        target = int(fingerprint_id)
    except (TypeError, ValueError):
        return None, None
    for voter_id, voter in voters.items():
        if target in voter_fingerprint_ids(voter):
            return voter_id, voter
    return None, None


def find_voter(fingerprint_id: int) -> dict | None:
    """The voter who owns this fingerprint ID (either of their two fingers)."""
    voter_id, voter = _find_voter_entry(get_voters(), fingerprint_id)
    if voter_id is None:
        return None
    return {"voter_id": voter_id, **voter}


def get_used_fingerprint_ids() -> set[int]:
    """Every fingerprint template ID currently owned by any registered voter."""
    used: set[int] = set()
    for voter in get_voters().values():
        used.update(voter_fingerprint_ids(voter))
    return used


def has_voted(voter_id: str) -> bool:
    """Shared voting status of a voter (independent of which finger was used)."""
    return str(voter_id) in get_voted()


# def mark_voter_as_voted(fingerprint_id: int) -> bool:
#     """Mark an existing voter as voted; does not increment candidate totals."""
#     voter = find_voter(fingerprint_id)
#     if voter is None or voter.get("has_voted"):
#         return False
#     voters = get_voters()
#     voter_id = voter["voter_id"]
#     voters[voter_id]["has_voted"] = True
#     voters[voter_id]["voted"] = True
#     save_voters(voters)
#     return True


def get_candidates() -> list[dict]:
    with _LOCK:
        return _normalise_candidates(_read_json(CANDIDATES_FILE, []))


def save_candidates(candidates: list[dict]) -> None:
    if not isinstance(candidates, list):
        raise DatabaseError("Candidates must be supplied as a list")
    with _LOCK:
        _atomic_write_json(CANDIDATES_FILE, _normalise_candidates(candidates))


def find_candidate(candidate_id: int | str) -> dict | None:
    target = str(candidate_id)
    for candidate in get_candidates():
        if str(candidate.get("id")) == target:
            return candidate
    return None


def get_votes() -> dict[str, int]:
    with _LOCK:
        return _normalise_votes(_read_json(VOTES_FILE, {}))


def save_votes(votes: dict) -> None:
    with _LOCK:
        _atomic_write_json(VOTES_FILE, _normalise_votes(votes))


def get_voted() -> dict[str, dict]:
    with _LOCK:
        return _normalise_voted(_read_json(VOTED_FILE, {}))


def save_voted(voted: dict) -> None:
    with _LOCK:
        _atomic_write_json(VOTED_FILE, _normalise_voted(voted))


# def record_vote(fingerprint_id: int, candidate_id: int | str) -> bool:
#     """
#     Record one vote for an eligible voter.

#     Updates votes.json, voted.json and voters.json. Returns False for an
#     unknown voter/candidate or an already-voted voter. Raises DatabaseError
#     for file/data failures. For a desktop prototype this uses staged writes
#     and rollback on ordinary write failures; it is not a crash-proof,
#     multi-file database transaction.
#     """
#     try:
#         fp_id = int(fingerprint_id)
#     except (TypeError, ValueError):
#         return False

#     with _LOCK:
#         voters = get_voters()
#         voter_id = None
#         voter_data = None
#         for key, voter in voters.items():
#             try:
#                 if int(voter.get("fingerprint_id")) == fp_id:
#                     voter_id, voter_data = key, voter
#                     break
#             except (TypeError, ValueError):
#                 continue

#         if voter_id is None or voter_data.get("has_voted") or voter_data.get("voted"):
#             return False

#         candidate = find_candidate(candidate_id)
#         if candidate is None:
#             return False

#         candidate_key = f"candidate{candidate.get('id')}"
#         votes = get_votes()
#         if candidate_key not in votes:
#             votes[candidate_key] = 0
#         votes[candidate_key] = int(votes[candidate_key]) + 1

#         voted = get_voted()
#         if voter_id in voted:
#             return False

#         old_contents = {}
#         paths = (VOTES_FILE, VOTED_FILE, VOTERS_FILE)
#         for path in paths:
#             old_contents[path] = _read_json(path, {})

#         voter_data["has_voted"] = True
#         voter_data["voted"] = True
#         voted[voter_id] = {
#             "name": voter_data.get("name", ""),
#             "fingerprint_id": fp_id,
#         }

#         try:
#             _atomic_write_json(VOTES_FILE, votes)
#             _atomic_write_json(VOTED_FILE, voted)
#             _atomic_write_json(VOTERS_FILE, voters)
#         except DatabaseError:
#             # Best-effort rollback if a write fails during this operation.
#             for path, old_data in old_contents.items():
#                 try:
#                     _atomic_write_json(path, old_data)
#                 except DatabaseError:
#                     pass
#             raise

#         return True
def record_vote(fingerprint_id: int, candidate_id: int | str) -> bool:
    """
    Record one vote for an eligible registered voter.

    Checks:
    1. Fingerprint ID (either of the voter's two fingers) belongs to a
       registered voter.
    2. Voter ID does not already exist in voted.json (one vote per VOTER).
    3. Candidate ID exists.

    Updates only votes.json and voted.json.
    Returns False for invalid or duplicate voting.
    Raises DatabaseError for file/data failures.
    """

    try:
        fp_id = int(fingerprint_id)
    except (TypeError, ValueError):
        return False

    with _LOCK:
        voters = get_voters()

        # Find the registered voter who owns this fingerprint. Either of the
        # voter's two fingerprints resolves to the SAME voter record.
        voter_id, voter_data = _find_voter_entry(voters, fp_id)

        if voter_id is None:
            return False

        # The voting status belongs to the voter, not to a fingerprint: if this
        # voter has already voted (with either finger) the vote is refused.
        voted = get_voted()

        if voter_id in voted:
            return False

        # Check candidate existence.
        candidate = find_candidate(candidate_id)

        if candidate is None:
            return False

        # Prepare updated vote count.
        candidate_key = f"candidate{candidate.get('id')}"

        votes = get_votes()
        votes[candidate_key] = votes.get(candidate_key, 0) + 1

        # Prepare voter record for voted.json.
        voted[voter_id] = {
            "name": voter_data.get("name", ""),
            "fingerprint_id": fp_id
        }

        # Preserve old contents for rollback.
        old_votes = _read_json(VOTES_FILE, {})
        old_voted = _read_json(VOTED_FILE, {})

        try:
            _atomic_write_json(VOTES_FILE, votes)
            _atomic_write_json(VOTED_FILE, voted)

        except DatabaseError:
            # Best-effort rollback.
            try:
                _atomic_write_json(VOTES_FILE, old_votes)
                _atomic_write_json(VOTED_FILE, old_voted)
            except DatabaseError:
                pass

            raise

        return True

# def reset_election() -> None:
#     """Clear voted records and reset all candidate totals and voter flags."""
#     with _LOCK:
#         voters = get_voters()
#         votes = get_votes()
#         for voter in voters.values():
#             voter["has_voted"] = False
#             voter["voted"] = False
#         for key in votes:
#             votes[key] = 0

#         old_contents = {
#             VOTERS_FILE: _read_json(VOTERS_FILE, {}),
#             VOTES_FILE: _read_json(VOTES_FILE, {}),
#             VOTED_FILE: _read_json(VOTED_FILE, {}),
#         }
#         try:
#             _atomic_write_json(VOTERS_FILE, voters)
#             _atomic_write_json(VOTES_FILE, votes)
#             _atomic_write_json(VOTED_FILE, {})
#         except DatabaseError:
#             for path, old_data in old_contents.items():
#                 try:
#                     _atomic_write_json(path, old_data)
#                 except DatabaseError:
#                     pass
#             raise

def reset_election() -> None:
    """
    Reset election data.

    Clears voted.json and resets candidate vote counts.
    Does not modify voters.json.
    """

    with _LOCK:
        votes = get_votes()

        for key in votes:
            votes[key] = 0

        old_votes = _read_json(VOTES_FILE, {})
        old_voted = _read_json(VOTED_FILE, {})

        try:
            _atomic_write_json(VOTES_FILE, votes)
            _atomic_write_json(VOTED_FILE, {})

        except DatabaseError:
            try:
                _atomic_write_json(VOTES_FILE, old_votes)
                _atomic_write_json(VOTED_FILE, old_voted)
            except DatabaseError:
                pass

            raise