"""Three-way runner contracts with invented JSON and mocked stages; never run OCR."""
from contextlib import ExitStack
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from desktop import ocr_name_engine_vote_run as subject
from desktop.ocr_engine_compare import digest


NAME = "กิ่งแก้ว สมมติ" + "ทดสอบ" * 20
WRONG = NAME[:-1] + "ข"


def records():
    expected = {"name": NAME, "address": "99 ถนนสมมติ", "taxId": "0000000000000"}
    return [{"id": f"SYN-{i:02d}", "expected": deepcopy(expected),
             "baseline": {"fields": {**expected, "name": NAME if i < 60 else WRONG}, "review": ["name"]},
             "profileName": NAME if i < 64 else WRONG, "engineName": NAME if i < 66 else WRONG, "error": None}
            for i in range(72)]


class AggregateTests(unittest.TestCase):
    def test_positive_control_counts_all_three_paths_without_mutating_records(self):
        rows = records()
        before = deepcopy(rows)
        result = subject.aggregate(rows)
        self.assertEqual([result["names"][k]["exact"] for k in ("app", "profileVote", "engineVote")], [60, 64, 66])
        self.assertTrue(result["criteriaMet"])
        self.assertEqual(result["engineVoteAgainstProfileVote"]["gained"], 2)
        self.assertEqual(rows, before)

    def test_net_gain_does_not_excuse_losing_a_correct_app_name(self):
        rows = records()
        rows[0]["engineName"] = WRONG
        result = subject.aggregate(rows)
        self.assertTrue(result["criteria"]["exactNamesAboveProfileVote"])
        self.assertEqual(result["engineVoteAgainstApp"]["previouslyExactLost"], 1)
        self.assertFalse(result["criteriaMet"])

    def test_losing_a_profile_vote_name_is_rejected_even_when_the_app_had_it_wrong(self):
        rows = records()
        rows[61]["engineName"] = WRONG
        result = subject.aggregate(rows)
        self.assertEqual(result["engineVoteAgainstApp"]["previouslyExactLost"], 0)
        self.assertEqual(result["engineVoteAgainstProfileVote"]["previouslyExactLost"], 1)
        self.assertFalse(result["criteriaMet"])

    def test_equal_exact_count_is_not_an_improvement(self):
        rows = records()
        for row in rows:
            row["engineName"] = row["profileName"]
        self.assertFalse(subject.aggregate(rows)["criteriaMet"])

    def test_missing_extra_and_duplicate_records_are_rejected(self):
        rows = records()
        for broken in (rows[:-1], rows + rows[:1], rows[:-1] + rows[:1]):
            with self.subTest(length=len(broken)), self.assertRaises(ValueError):
                subject.aggregate(broken)

    def test_missing_expected_object_has_a_clear_validation_error(self):
        rows = records()
        del rows[0]["expected"]
        with self.assertRaises(ValueError):
            subject.aggregate(rows)

    def test_missing_review_flags_have_a_clear_validation_error(self):
        rows = records()
        del rows[0]["baseline"]["review"]
        with self.assertRaises(ValueError):
            subject.aggregate(rows)

    def test_similarity_gate_uses_unrounded_values(self):
        # All three report as 100.0%, but the proposed mean is below the app's mean.
        with patch("desktop.ocr_benchmark.similarity", side_effect=[.9999] * 72 + [.9998] * 72 + [.99985] * 72):
            result = subject.aggregate(records())
        self.assertEqual({v["similarity"] for v in result["names"].values()}, {100.0})
        self.assertFalse(result["criteria"]["similarityNotBelowBoth"])
        self.assertFalse(result["criteriaMet"])

    def test_paddle_failure_stays_in_the_denominator_and_preserves_other_fields(self):
        rows = records()
        rows[0]["error"] = "error"
        rows[0]["profileName"] = rows[0]["engineName"] = rows[0]["baseline"]["fields"]["name"]
        result = subject.aggregate(rows)
        self.assertEqual(result["images"], 72)
        self.assertEqual(result["fallbackReasons"], {"error": 1})
        self.assertEqual(result["names"]["engineVote"]["addressAndTaxIdUnchanged"], 72)
        self.assertEqual(result["names"]["engineVote"]["needsReview"], 72)


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="dataview-vote-run-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.dataset, self.parent, self.execution = [self.root / name for name in ("dataset", "parent", "execution")]
        self.dataset.mkdir()
        (self.parent / "work").mkdir(parents=True)
        self.ids = [r["id"] for r in records()]
        self.write(self.parent / "work/plan.json", {"entries": [{"id": key} for key in self.ids]})
        self.write(self.parent / "lock.json", {"dataset": {"folder": "dataset", "manifestSha256": {"cases.json": "invented"}},
                   "cohort": {"ids": self.ids, "planSha256": digest((self.parent / "work/plan.json").read_bytes())},
                   "paddle": {}, "versions": {"environment": "mock"}})
        for name in ("runner.py", "parent.py", "desktop/package-lock.json", "web/package-lock.json",
                     "desktop/ui-dist/ocr/worker.js", "desktop/node_modules/worker.js"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"invented fixture")
        self.runtime = {"edge": "1.2.3.4", "node": "v24.11.0", "pythonDesktop": "mock", "pythonPaddle": "mock"}
        stack = ExitStack()
        self.addCleanup(stack.close)
        for module, key, value in ((subject, "REPOSITORY", self.root), (subject.parent_lock, "REPOSITORY", self.root),
                                   (subject, "CODE", ("runner.py",)), (subject.parent_lock, "SOURCES", ("parent.py",)),
                                   (subject, "ASSET_SOURCES", {"worker.js": "worker.js"})):
            stack.enter_context(patch.object(module, key, value))
        stack.enter_context(patch.object(subject.parent_lock, "verify", return_value="mock-parent-sha"))
        stack.enter_context(patch.object(subject, "runtime", side_effect=lambda: deepcopy(self.runtime)))
        subject.prepare(self.dataset, self.parent, self.execution)

    def write(self, path, value):
        path.write_text(json.dumps(value), encoding="utf-8")

    def assert_blocked_before_stage(self):
        with patch.object(subject, "stage") as stage:
            with self.assertRaises(ValueError):
                subject.run(self.dataset, self.parent, self.execution)
            stage.assert_not_called()
        self.assertFalse((self.execution / "run-started.json").exists())

    def test_valid_execution_lock_verifies(self):
        self.assertEqual(subject.verify(self.dataset, self.parent, self.execution)["runtime"], self.runtime)

    def test_changed_code_is_rejected_before_stage_or_run_marker(self):
        (self.root / "runner.py").write_bytes(b"changed runner")
        self.assert_blocked_before_stage()

    def test_changed_edge_version_is_rejected_before_stage_or_run_marker(self):
        self.runtime["edge"] = "9.9.9.9"
        self.assert_blocked_before_stage()

    def test_changed_asset_is_rejected_before_stage_or_run_marker(self):
        (self.root / "desktop/ui-dist/ocr/worker.js").write_bytes(b"changed worker")
        self.assert_blocked_before_stage()

    def test_changed_plan_is_rejected_before_stage_or_run_marker(self):
        self.write(self.execution / "work/plan.json", {"entries": []})
        self.assert_blocked_before_stage()

    def test_foreign_answers_are_refused_before_loading_results_or_replaying(self):
        with patch.object(subject, "load_run") as load, patch.object(subject, "replay_check") as replay:
            with self.assertRaisesRegex(ValueError, "not the preregistered dataset"):
                subject.score(self.root / "foreign-folder-that-does-not-exist", self.parent, self.execution)
            load.assert_not_called()
            replay.assert_not_called()

    def test_existing_execution_cannot_be_prepared_again(self):
        before = (self.execution / "execution-lock.json").read_bytes()
        with self.assertRaises(ValueError):
            subject.prepare(self.dataset, self.parent, self.execution)
        self.assertEqual((self.execution / "execution-lock.json").read_bytes(), before)

    def test_started_execution_cannot_run_a_second_time(self):
        self.write(self.execution / "run-started.json", {"runs": 1})
        with patch.object(subject, "stage") as stage:
            with self.assertRaisesRegex(ValueError, "already started"):
                subject.run(self.dataset, self.parent, self.execution)
            stage.assert_not_called()

    def test_capture_version_mismatch_stops_before_paddle(self):
        labels = []
        def fake_stage(label, command, logs):
            labels.append(label)
            self.assertEqual(label, "capture")
            self.write(self.execution / "work/capture.json", {"edge": "different"})
        with patch.object(subject, "stage", side_effect=fake_stage):
            with self.assertRaisesRegex(ValueError, "not the locked Edge"):
                subject.run(self.dataset, self.parent, self.execution)
        self.assertEqual(labels, ["capture"])
        self.assertFalse((self.execution / "run.json").exists())

    def test_capture_failure_produces_no_completed_run_and_cannot_silently_restart(self):
        with patch.object(subject, "stage", side_effect=ValueError("The capture stage failed")):
            with self.assertRaises(ValueError):
                subject.run(self.dataset, self.parent, self.execution)
        self.assertFalse((self.execution / "run.json").exists())
        with patch.object(subject, "stage") as stage:
            with self.assertRaisesRegex(ValueError, "already started"):
                subject.run(self.dataset, self.parent, self.execution)
            stage.assert_not_called()

    def completed_fixture(self):
        capture = {"origin": "automatic", "edge": self.runtime["edge"], "rows": [
            {"id": row["id"], "scan": row["baseline"], "crop": None, "ms": 1} for row in records()]}
        self.write(self.execution / "work/capture.json", capture)
        self.write(self.execution / "work/crops.json", {"origin": "automatic", "files": {},
                   "planSha256": digest((self.execution / "work/plan.json").read_bytes()),
                   "captureSha256": digest((self.execution / "work/capture.json").read_bytes())})
        self.write(self.execution / "config.json", {})
        self.write(self.execution / "segments.json", {"configSha256": digest((self.execution / "config.json").read_bytes()),
                   "rows": [{"id": key, "error": "MockFailure", "ms": 0} for key in self.ids]})
        self.write(self.execution / "decisions.json", {"segmentsSha256": digest((self.execution / "segments.json").read_bytes()),
                   "decisions": [{"id": key} for key in self.ids]})
        self.write(self.execution / "votes.json", {"decisionsSha256": digest((self.execution / "decisions.json").read_bytes()),
                   "rows": [{"id": key} for key in self.ids]})
        self.seal()

    def seal(self):
        self.write(self.execution / "run.json", {name: digest((self.execution / name).read_bytes()) for name in subject.ARTIFACTS})

    def test_complete_artifact_chain_loads_all_records(self):
        self.completed_fixture()
        capture, segments, votes = subject.load_run(self.parent, self.execution)
        self.assertEqual([len(x["rows"]) for x in (capture, segments, votes)], [72, 72, 72])

    def test_changed_result_bytes_are_rejected(self):
        self.completed_fixture()
        with (self.execution / "votes.json").open("a", encoding="utf-8") as out:
            out.write(" ")
        with self.assertRaises(ValueError):
            subject.load_run(self.parent, self.execution)

    def test_duplicate_stage_ids_are_rejected_even_with_updated_file_hashes(self):
        self.completed_fixture()
        votes = json.loads((self.execution / "votes.json").read_text())
        votes["rows"][-1]["id"] = self.ids[0]
        self.write(self.execution / "votes.json", votes)
        self.seal()
        with self.assertRaises(ValueError):
            subject.load_run(self.parent, self.execution)

    def test_missing_stage_record_is_rejected_even_with_updated_file_hashes(self):
        self.completed_fixture()
        votes = json.loads((self.execution / "votes.json").read_text())
        votes["rows"].pop()
        self.write(self.execution / "votes.json", votes)
        self.seal()
        with self.assertRaises(ValueError):
            subject.load_run(self.parent, self.execution)

    def test_inner_hash_chain_is_checked_as_well_as_the_outer_file_hashes(self):
        self.completed_fixture()
        votes = json.loads((self.execution / "votes.json").read_text())
        votes["decisionsSha256"] = "0" * 64
        self.write(self.execution / "votes.json", votes)
        self.seal()
        with self.assertRaises(ValueError):
            subject.load_run(self.parent, self.execution)

    def test_replay_must_pass_before_answer_file_is_opened(self):
        self.completed_fixture()
        self.assertFalse((self.dataset / "cases.json").exists())
        with patch.object(subject, "replay_check", side_effect=ValueError("synthetic replay mismatch")):
            with self.assertRaisesRegex(ValueError, "synthetic replay mismatch"):
                subject.score(self.dataset, self.parent, self.execution)


if __name__ == "__main__":
    unittest.main()
