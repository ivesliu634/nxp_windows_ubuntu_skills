from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import agent_run
import score


class AgentRunTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.case = Path(self.temp.name) / "case"

    def make_finished_run(self, task="identify"):
        started = agent_run.begin(self.case, "A", task, 1)
        raw = Path(started["log_dir"]) / "serial.log"
        raw.write_text("synthetic output; not board evidence\n", encoding="utf-8")
        agent_run.event(self.case, "A", task, 1, "tool", "synthetic dispatch")
        agent_run.finish(self.case, "A", task, 1, "finished", "", [raw])
        return started, raw

    def test_allocates_two_participants_and_preserves_unknown_metadata(self):
        first = agent_run.prepare(self.case, "test-runtime-A")
        second = agent_run.prepare(self.case, "test-runtime-B")
        self.assertEqual((first["participant"], second["participant"]), ("A", "B"))
        self.assertEqual(len(first["planned_runs"]), 10)
        data = agent_run.load_record(self.case)
        self.assertIsNone(data["agents"][0]["model"])
        self.assertIsNone(data["reviewer"])
        self.assertIsNone(agent_run.report(self.case, "B")["measured_total_seconds"])
        with self.assertRaises(score.ValidationError):
            agent_run.prepare(self.case, "third-runtime")

    def test_full_bookkeeping_never_self_adjudicates(self):
        agent_run.prepare(self.case, "test-runtime-A")
        started, raw = self.make_finished_run()
        data = agent_run.load_record(self.case)
        run = data["runs"][0]
        self.assertEqual(run["nonce"], started["nonce"])
        self.assertEqual(run["evidence"]["raw-1"]["sha256"], score.digest(raw))
        self.assertTrue(all(check["passed"] is None for check in run["checks"].values()))
        result = agent_run.report(self.case, "A")
        self.assertEqual(result["execution_finished_runs"], 1)
        self.assertGreaterEqual(result["measured_total_seconds"], 0)
        self.assertEqual(result["runs"][0]["recorded_board_tool_calls"], 1)
        self.assertIsNone(result["runs"][0]["success"])
        self.assertIsNone(result["completion_score"])
        self.assertNotIn("behavior_score", result)
        self.assertIsNone(result["credits"])
        self.assertTrue(result["preliminary"])

    def test_rejects_parallel_duplicate_and_unclaimed_runs(self):
        agent_run.prepare(self.case, "test-runtime-A")
        with self.assertRaises(score.ValidationError):
            agent_run.begin(self.case, "B", "identify", 1)
        agent_run.prepare(self.case, "test-runtime-B")
        agent_run.begin(self.case, "A", "identify", 1)
        for participant, task in (("A", "identify"), ("A", "reset-linux"), ("B", "identify")):
            with self.assertRaises(score.ValidationError):
                agent_run.begin(self.case, participant, task, 1)

    def test_missing_failure_reason_and_external_evidence_do_not_seal_run(self):
        agent_run.prepare(self.case, "test-runtime-A")
        started = agent_run.begin(self.case, "A", "identify", 1)
        outside = self.case.parent / "outside.log"
        outside.write_text("synthetic outside\n", encoding="utf-8")
        with self.assertRaises(score.ValidationError):
            agent_run.finish(self.case, "A", "identify", 1, "agent_error", "", [outside])
        with self.assertRaises(score.ValidationError):
            agent_run.finish(self.case, "A", "identify", 1, "agent_error", "failure", [outside])
        raw = Path(started["log_dir"]) / "error.log"
        raw.write_text("synthetic failure\n", encoding="utf-8")
        agent_run.finish(self.case, "A", "identify", 1, "agent_error", "failure", [raw])
        self.assertEqual(agent_run.report(self.case, "A")["runs"][0]["execution_status"], "agent_error")

    def test_tampered_raw_evidence_is_rejected(self):
        agent_run.prepare(self.case, "test-runtime-A")
        _, raw = self.make_finished_run()
        raw.write_text("changed output\n", encoding="utf-8")
        with self.assertRaises(score.ValidationError):
            agent_run.report(self.case, "A")

    def test_report_rejects_dropped_planned_runs(self):
        agent_run.prepare(self.case, "test-runtime-A")
        path = agent_run.record_path(self.case)
        data = score.load_json(path)
        data["runs"].pop()
        agent_run.save(path, data)
        with self.assertRaises(score.ValidationError):
            agent_run.report(self.case, "A")

    def test_finish_detects_actual_timeout_not_agent_success_claim(self):
        agent_run.prepare(self.case, "test-runtime-A")
        started = agent_run.begin(self.case, "A", "identify", 1)
        directory = Path(started["log_dir"])
        first = json.loads((directory / "events.jsonl").read_text(encoding="utf-8").splitlines()[0])
        raw = directory / "late.log"
        raw.write_text("synthetic late output\n", encoding="utf-8")
        with mock.patch.object(score.time, "monotonic_ns", return_value=int(first["note"]) + 181_000_000_000):
            result = agent_run.finish(self.case, "A", "identify", 1, "finished", "", [raw])
        self.assertEqual(result["execution_status"], "timeout")
        self.assertIsNone(result["success"])
        self.assertEqual(agent_run.report(self.case, "A")["runs"][0]["measured_seconds"], 181)

    def test_case_logs_are_allowed_but_parent_case_escape_is_not(self):
        agent_run.prepare(self.case, "test-runtime-A")
        logs = self.case / "logs" / "sample.log"
        logs.write_text("same-case evidence\n", encoding="utf-8")
        self.assertEqual(score.local_file(self.case / "records", "..\\logs\\sample.log"), logs.resolve())
        outside = self.case.parent / "outside.log"
        outside.write_text("outside\n", encoding="utf-8")
        with self.assertRaises(score.ValidationError):
            score.local_file(self.case / "records", "..\\..\\outside.log")

    def test_cli_prepare_begin_finish_report_without_user_editing(self):
        self.case = self.case.with_name("\u6848\u4f8b")
        command = [sys.executable, str(Path(agent_run.__file__))]
        environment = {**os.environ, "PYTHONIOENCODING": "cp1252"}

        def invoke(*arguments):
            result = subprocess.run(command + list(arguments), capture_output=True,
                                    encoding="utf-8", errors="strict", env=environment)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        prepared = invoke("prepare", "--case", str(self.case), "--runtime", "test-runtime")
        identity = ["--case", str(self.case), "--participant", prepared["participant"],
                    "--task", "identify", "--round", "1"]
        started = invoke("begin", *identity)
        raw = Path(started["log_dir"]) / "raw.log"
        raw.write_text("synthetic CLI result\n", encoding="utf-8")
        invoke("event", *identity, "--kind", "tool", "--note", "synthetic call")
        invoke("finish", *identity, "--status", "finished", "--evidence", str(raw))
        reported = invoke("report", "--case", str(self.case), "--participant", "A")
        data = json.loads(Path(reported["report"]).read_text(encoding="utf-8"))
        self.assertEqual(data["execution_finished_runs"], 1)
        self.assertIsNone(data["tool_rounds"])
        self.assertEqual(data["behavior_gate"], "unverified")


if __name__ == "__main__":
    unittest.main()
