"""Software tests for DBVS dual-fingerprint registration and one-vote-per-voter.

Run from the DBVS folder:   python -m unittest discover -s Tests -v

These tests exercise the REAL database.py and fingerprint_ops.py code. The
Arduino/R307S is replaced by FakeSensor, which only imitates the serial replies
of Arduino.ino (ENROLL / DELETE / DUPLICATE / MATCH).  They prove the software
rules; they do NOT replace testing on the physical sensor.
"""

import os
import sys
import tempfile
import threading
import unittest
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "Python"))

import database  # noqa: E402
import fingerprint_ops as fo  # noqa: E402


class FakeSensor:
    """Imitates the DBVS Arduino sketch + R307S for ENROLL, DELETE and search."""

    def __init__(self):
        self.templates = {}          # slot -> finger name
        self.script = deque()        # what the "person" does on each ENROLL call
        self.out = deque()
        self.connected = True
        self.now = 0.0
        self.resets = 0
        self.fail_delete_slots = set()
        self.sent = []

    # ---- SerialIO surface -------------------------------------------------
    def io(self):
        return fo.SerialIO(self.ensure, self.clear, self.send, self.readline, self.reset)

    def ensure(self):
        return self.connected

    def clear(self):
        self.out.clear()

    def reset(self):
        self.resets += 1

    def clock(self):
        return self.now

    def readline(self, timeout):
        if self.out:
            return self.out.popleft()
        self.now += timeout
        return None

    def send(self, command):
        self.sent.append(command)
        name, _, arg = command.partition(":")
        if name == "ENROLL":
            self._enroll(int(arg))
        elif name == "DELETE":
            slot = int(arg)
            if slot in self.fail_delete_slots:
                self.out.append("DELETE_ERROR")
            else:
                self.templates.pop(slot, None)
                self.out.append(f"DELETE_SUCCESS:{slot}")
        return True

    # ---- sensor behaviour -------------------------------------------------
    def _enroll(self, slot):
        emit = self.out.append
        if slot < 1 or slot > 127:
            emit("INVALID_ID")
            return
        action = self.script.popleft()
        emit(f"ENROLL_START:{slot}")
        emit("PLACE_FINGER")
        if action == "TIMEOUT":
            return                                   # board stuck waiting for a finger
        emit("IMAGE_TAKEN")
        emit("CHECKING_DUPLICATE")
        for existing_slot, finger in self.templates.items():
            if finger == action:
                emit(f"DUPLICATE:{existing_slot}")
                return
        emit("FINGERPRINT_NEW")
        emit("REMOVE_FINGER")
        emit("PLACE_SAME_FINGER")
        emit("IMAGE_TAKEN")
        if action.startswith("MISMATCH"):
            emit("FINGER_MISMATCH")
            return
        emit("CREATING_MODEL")
        emit(f"STORING:{slot}")
        self.templates[slot] = action
        emit(f"ENROLL_SUCCESS:{slot}")

    def identify(self, finger):
        """What VERIFY would answer: the slot id (MATCH:<id>) or None (NO_MATCH)."""
        for slot, stored in self.templates.items():
            if stored == finger:
                return slot
        return None


class DatabaseCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self._old = (database.VOTERS_FILE, database.CANDIDATES_FILE,
                     database.VOTES_FILE, database.VOTED_FILE)
        database.VOTERS_FILE = base / "voters.json"
        database.CANDIDATES_FILE = base / "candidates.json"
        database.VOTES_FILE = base / "votes.json"
        database.VOTED_FILE = base / "voted.json"
        database.save_candidates([
            {"id": 1, "name": "Candidate 1", "party": "P1", "photo": "", "symbol": "a"},
            {"id": 2, "name": "Candidate 2", "party": "P2", "photo": "", "symbol": "b"},
        ])
        database.save_votes({"candidate1": 0, "candidate2": 0})
        database.save_voted({})
        database.save_voters({})

    def tearDown(self):
        (database.VOTERS_FILE, database.CANDIDATES_FILE,
         database.VOTES_FILE, database.VOTED_FILE) = self._old
        self.tmp.cleanup()

    # helpers
    def add_voter(self, voter_id, name, ids):
        voters = database.get_voters()
        voters[voter_id] = {"name": name, "fingerprint_ids": list(ids), "fingerprint_id": ids[0]}
        database.save_voters(voters)

    def total_votes(self):
        return sum(database.get_votes().values())


class OneVotePerVoterTests(DatabaseCase):
    """Spec Part 12-D, tests 1-8, against the real database layer."""

    def setUp(self):
        super().setUp()
        self.add_voter("A", "Voter A", (10, 11))
        self.add_voter("B", "Voter B", (20, 21))

    def test_1_first_fingerprint_votes(self):
        self.assertTrue(database.record_vote(10, 1))
        self.assertIn("A", database.get_voted())
        self.assertEqual(database.get_votes()["candidate1"], 1)

    def test_2_second_fingerprint_cannot_vote_again(self):
        self.assertTrue(database.record_vote(10, 1))
        self.assertFalse(database.record_vote(11, 2))
        self.assertEqual(self.total_votes(), 1)
        self.assertEqual(database.get_votes()["candidate2"], 0)

    def test_3_reverse_order(self):
        self.assertTrue(database.record_vote(21, 1))
        self.assertFalse(database.record_vote(20, 1))
        self.assertEqual(self.total_votes(), 1)

    def test_4_same_fingerprint_cannot_vote_twice(self):
        self.assertTrue(database.record_vote(21, 1))
        self.assertFalse(database.record_vote(21, 1))
        self.assertEqual(self.total_votes(), 1)

    def test_5_unregistered_fingerprint_rejected(self):
        self.assertIsNone(database.find_voter(99))
        self.assertFalse(database.record_vote(99, 1))
        self.assertEqual(self.total_votes(), 0)
        self.assertEqual(database.get_voted(), {})

    def test_6_other_voter_is_independent(self):
        self.assertTrue(database.record_vote(10, 1))
        self.assertTrue(database.record_vote(20, 2))
        self.assertEqual(set(database.get_voted()), {"A", "B"})
        self.assertEqual(self.total_votes(), 2)

    def test_7_cancel_before_submission_keeps_voter_eligible(self):
        # Cancellation happens in the UI before record_vote() is ever called.
        self.assertEqual(self.total_votes(), 0)
        self.assertEqual(database.get_voted(), {})
        self.assertTrue(database.record_vote(11, 1))      # still eligible afterwards

    def test_8_vote_and_status_stay_consistent(self):
        attempts = [10, 11, 10, 11, 21, 20, 21, 99, 11]
        for fp in attempts:
            database.record_vote(fp, 1)
        self.assertEqual(self.total_votes(), 2)
        self.assertEqual(len(database.get_voted()), 2)
        self.assertEqual(set(database.get_voted()), {"A", "B"})

    def test_both_fingerprints_resolve_to_same_voter(self):
        self.assertEqual(database.find_voter(10)["voter_id"], "A")
        self.assertEqual(database.find_voter(11)["voter_id"], "A")
        self.assertEqual(database.find_voter(20)["voter_id"], "B")

    def test_status_is_stored_per_voter_not_per_fingerprint(self):
        database.record_vote(10, 1)
        self.assertTrue(database.has_voted("A"))
        self.assertEqual(list(database.get_voted()), ["A"])       # one entry, not two

    def test_parallel_attempts_with_both_fingers_give_exactly_one_vote(self):
        results = []

        def attempt(fp):
            results.append(database.record_vote(fp, 1))

        threads = [threading.Thread(target=attempt, args=(10 if i % 2 else 11,)) for i in range(30)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results.count(True), 1)
        self.assertEqual(self.total_votes(), 1)

    def test_monitoring_counts_are_per_voter(self):
        # ECI uses len(voters) / len(voted): one voter with two fingers == 1.
        database.record_vote(10, 1)
        registered = len(database.get_voters())
        cast = len(database.get_voted())
        self.assertEqual(registered, 2)
        self.assertEqual(cast, 1)
        self.assertEqual(len(database.get_used_fingerprint_ids()), 4)   # templates != voters
        self.assertAlmostEqual(cast / registered * 100, 50.0)


class VoterRecordTests(DatabaseCase):
    def test_legacy_single_fingerprint_record_still_works(self):
        database.VOTERS_FILE.write_text(
            '{"L1": {"name": "Legacy", "fingerprint_id": 5}}', encoding="utf-8")
        voter = database.get_voters()["L1"]
        self.assertEqual(voter["fingerprint_ids"], [5])
        self.assertEqual(voter["fingerprint_id"], 5)
        self.assertTrue(database.record_vote(5, 1))
        self.assertFalse(database.record_vote(5, 1))

    def test_one_fingerprint_cannot_belong_to_two_voters(self):
        self.add_voter("A", "Voter A", (10, 11))
        voters = database.get_voters()
        voters["X"] = {"name": "Intruder", "fingerprint_ids": [11, 12], "fingerprint_id": 11}
        with self.assertRaises(database.DatabaseError):
            database.save_voters(voters)
        self.assertNotIn("X", database.get_voters())

    def test_two_fingerprints_of_a_voter_are_distinct(self):
        voters = {"A": {"name": "A", "fingerprint_ids": [7, 7], "fingerprint_id": 7}}
        database.save_voters(voters)
        self.assertEqual(database.get_voters()["A"]["fingerprint_ids"], [7])

    def test_existing_voter_data_is_preserved(self):
        self.add_voter("A", "Voter A", (10, 11))
        voter = database.get_voters()["A"]
        self.assertEqual(voter["name"], "Voter A")
        self.assertEqual(voter["fingerprint_id"], 10)
        self.assertEqual(voter["fingerprint_ids"], [10, 11])


class DualRegistrationTests(DatabaseCase):
    def setUp(self):
        super().setUp()
        self.sensor = FakeSensor()
        self.events = []
        self.retry_answers = deque()
        self.prompts = []

    def hooks(self):
        def ask_retry(reason):
            self.prompts.append(reason)
            return self.retry_answers.popleft() if self.retry_answers else False

        def owner_of(fp_id):
            voter = database.find_voter(fp_id)
            return (voter["voter_id"], voter["name"]) if voter else None

        return fo.DualHooks(
            status=lambda stage, event: self.events.append((stage, event)),
            ask_retry_second=ask_retry,
            owner_of=owner_of,
            sleep=lambda seconds: None,
            clock=self.sensor.clock,
        )

    def register(self, voter_id, name, fingers):
        """Full flow like admin.py: allocate -> enroll two -> save voter."""
        self.sensor.script.extend(fingers)
        ids = fo.next_free_ids(database.get_used_fingerprint_ids(), 2)
        outcome = fo.run_dual_enrollment(self.sensor.io(), ids[0], ids[1], self.hooks())
        if outcome.ok:
            voters = database.get_voters()
            voters[voter_id] = {
                "name": name,
                "fingerprint_id": outcome.ids[0],
                "fingerprint_ids": list(outcome.ids),
            }
            database.save_voters(voters)
        return outcome

    def test_registers_two_fingerprints_under_one_voter(self):
        outcome = self.register("A", "Voter A", ["A-left", "A-right"])
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.ids, (1, 2))
        voters = database.get_voters()
        self.assertEqual(len(voters), 1)
        self.assertEqual(voters["A"]["fingerprint_ids"], [1, 2])
        self.assertEqual(self.sensor.templates, {1: "A-left", 2: "A-right"})
        stages = [e for e in self.events if e[1] in ("done", "begin")]
        self.assertEqual(stages, [(1, "done"), (2, "begin"), (2, "done")])

    def test_second_voter_gets_two_new_slots(self):
        self.register("A", "Voter A", ["A-left", "A-right"])
        outcome = self.register("B", "Voter B", ["B-left", "B-right"])
        self.assertEqual(outcome.ids, (3, 4))

    def test_end_to_end_either_finger_votes_once(self):
        self.register("A", "Voter A", ["A-left", "A-right"])
        self.register("B", "Voter B", ["B-left", "B-right"])
        left = self.sensor.identify("A-left")
        right = self.sensor.identify("A-right")
        self.assertNotEqual(left, right)
        self.assertTrue(database.record_vote(left, 1))
        self.assertFalse(database.record_vote(right, 1))
        self.assertTrue(database.record_vote(self.sensor.identify("B-right"), 2))
        self.assertFalse(database.record_vote(self.sensor.identify("B-left"), 2))
        self.assertEqual(self.total_votes(), 2)
        self.assertIsNone(self.sensor.identify("Stranger"))

    def test_finger_already_registered_to_another_voter_is_rejected(self):
        self.register("A", "Voter A", ["A-left", "A-right"])
        before = dict(self.sensor.templates)
        outcome = self.register("B", "Voter B", ["A-left"])       # A's finger again as B's first
        self.assertFalse(outcome.ok)
        self.assertIn("already registered to another voter", outcome.reason)
        self.assertIn("Voter A", outcome.reason)
        self.assertEqual(self.sensor.templates, before)
        self.assertNotIn("B", database.get_voters())

    def test_second_finger_registered_to_another_voter_is_rejected_and_first_removed(self):
        self.register("A", "Voter A", ["A-left", "A-right"])
        outcome = self.register("B", "Voter B", ["B-left", "A-right"])
        self.assertFalse(outcome.ok)
        self.assertIn("already registered to another voter", outcome.reason)
        self.assertNotIn("B-left", self.sensor.templates.values())    # no orphan
        self.assertEqual(len(self.sensor.templates), 2)
        self.assertNotIn("B", database.get_voters())

    def test_same_finger_twice_for_one_voter_is_rejected(self):
        outcome = self.register("A", "Voter A", ["A-left", "A-left"])
        self.assertFalse(outcome.ok)
        self.assertIn("same finger", outcome.reason)
        self.assertEqual(self.sensor.templates, {})                   # first one cleaned up
        self.assertEqual(database.get_voters(), {})

    def test_first_finger_failure_stores_nothing(self):
        outcome = self.register("A", "Voter A", ["MISMATCH"])
        self.assertFalse(outcome.ok)
        self.assertEqual(self.sensor.templates, {})
        self.assertEqual(database.get_voters(), {})

    def test_second_finger_failure_then_retry_with_different_finger(self):
        self.retry_answers.append(True)
        outcome = self.register("A", "Voter A", ["A-left", "MISMATCH", "A-right"])
        self.assertTrue(outcome.ok)
        self.assertEqual(len(self.prompts), 1)
        self.assertEqual(self.sensor.templates, {1: "A-left", 2: "A-right"})
        self.assertIn((2, "retry"), self.events)

    def test_second_finger_failure_cancel_removes_first_template(self):
        outcome = self.register("A", "Voter A", ["A-left", "MISMATCH"])
        self.assertFalse(outcome.ok)
        self.assertEqual(self.sensor.templates, {})
        self.assertIn("removed from the sensor", " ".join(outcome.notes))
        self.assertEqual(database.get_voters(), {})

    def test_cleanup_failure_is_reported_not_hidden(self):
        self.sensor.fail_delete_slots.add(1)
        outcome = self.register("A", "Voter A", ["A-left", "MISMATCH"])
        self.assertFalse(outcome.ok)
        self.assertIn("could NOT be removed", " ".join(outcome.notes))
        self.assertEqual(database.get_voters(), {})                   # still no partial voter

    def test_leftover_template_from_unfinished_registration_is_cleaned(self):
        self.sensor.templates[9] = "A-left"                           # orphan, owned by nobody
        outcome = self.register("A", "Voter A", ["A-left"])
        self.assertFalse(outcome.ok)
        self.assertIn("leftover", outcome.reason)
        self.assertNotIn(9, self.sensor.templates)
        again = self.register("A", "Voter A", ["A-left", "A-right"])  # now it works
        self.assertTrue(again.ok)

    def test_timeout_resets_board_and_stores_nothing(self):
        outcome = self.register("A", "Voter A", ["TIMEOUT"])
        self.assertFalse(outcome.ok)
        self.assertIn("timed out", outcome.reason)
        self.assertGreaterEqual(self.sensor.resets, 1)
        self.assertEqual(self.sensor.templates, {})

    def test_arduino_not_connected(self):
        self.sensor.connected = False
        outcome = self.register("A", "Voter A", [])
        self.assertFalse(outcome.ok)
        self.assertIn("not connected", outcome.reason)

    def test_no_free_slots_for_two_fingerprints(self):
        self.assertEqual(fo.next_free_ids(set(range(1, 127)), 2), [])
        self.assertEqual(fo.next_free_ids(set(range(1, 126)), 2), [126, 127])


class DeregistrationTests(DatabaseCase):
    def setUp(self):
        super().setUp()
        self.sensor = FakeSensor()
        self.sensor.templates = {10: "A-left", 11: "A-right", 20: "B-left", 21: "B-right"}
        self.add_voter("A", "Voter A", (10, 11))
        self.add_voter("B", "Voter B", (20, 21))

    def run_deregister(self, voter_id):
        return fo.deregister_voter(
            self.sensor.io(), voter_id, database.get_voters,
            lambda data: database.save_voters(data) is not False)

    def test_deregistering_deletes_both_templates_only_for_that_voter(self):
        ok, reason = self.run_deregister("A")
        self.assertTrue(ok, reason)
        self.assertEqual(self.sensor.templates, {20: "B-left", 21: "B-right"})
        self.assertEqual(list(database.get_voters()), ["B"])
        self.assertEqual(sorted(c for c in self.sensor.sent if c.startswith("DELETE")),
                         ["DELETE:10", "DELETE:11"])

    def test_partial_failure_keeps_record_consistent(self):
        self.sensor.fail_delete_slots.add(11)
        ok, reason = self.run_deregister("A")
        self.assertFalse(ok)
        self.assertIn("11", reason)
        voter = database.get_voters()["A"]
        self.assertEqual(voter["fingerprint_ids"], [11])              # 10 is gone, 11 remains
        self.assertEqual(self.sensor.templates.get(11), "A-right")
        self.sensor.fail_delete_slots.clear()
        ok, _ = self.run_deregister("A")                              # retry finishes the job
        self.assertTrue(ok)
        self.assertNotIn("A", database.get_voters())

    def test_legacy_single_fingerprint_voter_can_be_deregistered(self):
        database.VOTERS_FILE.write_text(
            '{"L": {"name": "Legacy", "fingerprint_id": 5}}', encoding="utf-8")
        self.sensor.templates[5] = "L-finger"
        ok, reason = self.run_deregister("L")
        self.assertTrue(ok, reason)
        self.assertNotIn(5, self.sensor.templates)

    def test_voted_status_survives_deregistration_attempt(self):
        database.record_vote(10, 1)
        self.run_deregister("B")
        self.assertIn("A", database.get_voted())


if __name__ == "__main__":
    unittest.main(verbosity=2)
