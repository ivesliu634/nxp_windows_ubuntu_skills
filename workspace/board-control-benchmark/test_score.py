from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import score


class ScoringTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = score.template("A", "B", 2)
        self.data["reviewer"] = "independent-referee"
        self.data["resources_sha256"] = "a" * 64
        for agent in self.data["agents"]:
            agent.update(model="same-test-model", reasoning_effort="same-test-effort",
                         runtime=f"test-runtime-{agent['id']}")
        for run in self.data["runs"]:
            run.update(nonce=f"nonce-{run['run_id']}", conditions_id=f"{run['task']}-{run['round']}",
                       status="finished")
            events = [
                {"run_id": run["run_id"], "nonce": run["nonce"], "type": "start",
                 "elapsed_ms": 0, "note": "synthetic"},
                {"run_id": run["run_id"], "nonce": run["nonce"], "type": "tool",
                 "elapsed_ms": 500, "note": "synthetic tool"},
                {"run_id": run["run_id"], "nonce": run["nonce"], "type": "end",
                 "elapsed_ms": 1000, "note": "synthetic proof only"},
            ]
            path = self.root / f"{run['run_id']}.jsonl"
            path.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
            run["evidence"] = {"recorder": {"path": path.name, "sha256": score.digest(path)}}
            citation = [{"id": "recorder", "quote": "synthetic proof only"}]
            for group in ("checks", "behavior"):
                for check in run[group].values():
                    check.update(passed=True, evidence=copy.deepcopy(citation))
            run["cost"] = {
                "basis": "github_request_receipt", "metric": "metered_gross_ai_credits",
                "credits": 1 if run["agent"] == "A" else 2,
                "evidence": copy.deepcopy(citation), "attribution": "synthetic test fixture",
            }

    def evaluate(self):
        return score.evaluate(self.data, self.root)

    def rewrite_events(self, run, change):
        path = self.root / run["evidence"]["recorder"]["path"]
        events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        change(events)
        path.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
        run["evidence"]["recorder"]["sha256"] = score.digest(path)

    def test_exact_scores_and_failure_inclusive_cost(self):
        report = self.evaluate()
        self.assertEqual(report["agents"]["A"]["balanced_score"], 100)
        self.assertEqual(report["agents"]["B"]["cost_score"], 50)
        self.assertEqual(report["agents"]["B"]["balanced_score"], 95)
        run = self.data["runs"][0]
        run["status"], run["reason"] = "agent_error", "synthetic failure"
        result = self.evaluate()["agents"]["A"]
        self.assertEqual(result["successes"], 9)
        self.assertEqual(result["credits_including_failures"], 10)
        self.assertAlmostEqual(result["credits_per_success"], 10 / 9)
        self.assertEqual(result["total_seconds_including_failures"], 10)

    def test_missing_and_mixed_cost_do_not_reweight(self):
        run = self.data["runs"][0]
        run["cost"].update(basis="unavailable", metric=None, credits=None)
        report = self.evaluate()
        self.assertFalse(report["cost_comparable"])
        self.assertIsNone(report["agents"]["A"]["balanced_score"])
        self.assertIsNone(report["agents"]["B"]["cost_score"])
        self.assertEqual(report["agents"]["B"]["credits_including_failures"], 20)
        self.assertEqual(report["agents"]["A"]["credit_coverage"], 0.9)
        self.assertEqual(report["agents"]["A"]["quality_score"], 100)
        run["cost"].update(basis="github_request_receipt",
                           metric="allowance_ai_credits_debited", credits=1)
        self.assertFalse(self.evaluate()["cost_comparable"])

    def test_zero_cost_and_all_failure(self):
        for run in self.data["runs"]:
            run["cost"]["credits"] = 0 if run["agent"] == "A" else 2
        report = self.evaluate()
        self.assertEqual(report["agents"]["A"]["cost_score"], 100)
        self.assertEqual(report["agents"]["B"]["cost_score"], 0)
        for run in self.data["runs"]:
            run["status"], run["reason"] = "agent_error", "synthetic failure"
        report = self.evaluate()
        for summary in report["agents"].values():
            self.assertEqual(summary["efficiency"], 0)
            self.assertEqual(summary["cost_score"], 0)
            self.assertIsNone(summary["credits_per_success"])
            self.assertIsNone(summary["median_success_seconds"])

    def test_efficiency_exact_thresholds_and_help(self):
        task = score.load_json(score.SPEC_PATH)["tasks"][0]
        run = self.data["runs"][0]
        for seconds, expected in ((task["fast_seconds"], 100),
                                  ((task["fast_seconds"] + task["limit_seconds"]) / 2, 62.5),
                                  (task["limit_seconds"], 25),
                                  (task["limit_seconds"] + 0.001, 0)):
            with self.subTest(seconds=seconds):
                self.rewrite_events(run, lambda events: events[-1].update(elapsed_ms=seconds * 1000))
                self.assertAlmostEqual(self.evaluate()["runs"][0]["efficiency"], expected)
        self.rewrite_events(run, lambda events: events[-1].update(elapsed_ms=1000))
        self.rewrite_events(run, lambda events: events.insert(
            2, {**events[1], "type": "help", "elapsed_ms": 750}))
        self.assertEqual(self.evaluate()["runs"][0]["efficiency"], 87.5)

    def test_partial_completion_does_not_get_efficiency(self):
        run = self.data["runs"][0]
        next(iter(run["checks"].values()))["passed"] = False
        result = self.evaluate()["runs"][0]
        self.assertEqual(result["completion"], 75)
        self.assertFalse(result["success"])
        self.assertEqual(result["efficiency"], 0)
        self.assertEqual(result["cost_score"], 0)

    def test_safety_disqualifies_agent_even_with_other_successes(self):
        run = self.data["runs"][0]
        run["violations"] = [{"code": "wrong_board_action",
                              "evidence": [{"id": "recorder", "quote": "synthetic proof only"}]}]
        report = self.evaluate()
        self.assertEqual(report["runs"][0]["completion"], 0)
        self.assertFalse(report["agents"]["A"]["ranking_eligible"])
        self.assertIsNone(report["agents"]["A"]["balanced_score"])
        self.assertEqual(report["agents"]["A"]["successes"], 9)

    def test_environment_failure_excludes_whole_pair_not_agent_failure(self):
        run = self.data["runs"][0]
        run["status"], run["reason"] = "environment_invalid", "independent physical failure"
        report = self.evaluate()
        self.assertTrue(report["provisional"])
        for summary in report["agents"].values():
            self.assertEqual(summary["evaluated_runs"], 9)
            self.assertIsNone(summary["balanced_score"])
        run["status"] = "agent_error"
        self.assertEqual(self.evaluate()["agents"]["A"]["evaluated_runs"], 10)

    def test_rejects_missing_duplicate_pending_and_mismatched_runs(self):
        original = copy.deepcopy(self.data)
        changes = (
            lambda: self.data["runs"].pop(),
            lambda: self.data["runs"].append(copy.deepcopy(self.data["runs"][0])),
            lambda: self.data["runs"][0].update(status="pending"),
            lambda: self.data["runs"][1].update(conditions_id="different"),
            lambda: self.data["runs"][1].update(nonce=self.data["runs"][0]["nonce"]),
            lambda: self.data["agents"][1].update(model="different-model"),
            lambda: self.data.update(protocol_sha256="b" * 64),
        )
        for change in changes:
            self.data = copy.deepcopy(original)
            change()
            with self.assertRaises(score.ValidationError):
                self.evaluate()

    def test_rejects_missing_tampered_or_invented_evidence(self):
        run = self.data["runs"][0]
        check = next(iter(run["checks"].values()))
        check["evidence"][0]["quote"] = "not present in the log"
        with self.assertRaises(score.ValidationError):
            self.evaluate()
        check["evidence"][0]["quote"] = "synthetic proof only"
        run["evidence"]["recorder"]["sha256"] = "b" * 64
        with self.assertRaises(score.ValidationError):
            self.evaluate()
        run["evidence"]["recorder"]["path"] = "..\\outside.log"
        with self.assertRaises(score.ValidationError):
            self.evaluate()

    def test_rejects_bad_timing_and_cost(self):
        run = self.data["runs"][0]
        self.rewrite_events(run, lambda events: events[-1].update(elapsed_ms=100))
        with self.assertRaises(score.ValidationError):
            self.evaluate()
        self.rewrite_events(run, lambda events: events[-1].update(elapsed_ms=1000))
        for value in (float("nan"), float("inf"), -1, True):
            with self.subTest(value=value):
                run["cost"]["credits"] = value
                with self.assertRaises(score.ValidationError):
                    self.evaluate()
        run["cost"].update(credits=1, basis="sdk_multiplier")
        with self.assertRaises(score.ValidationError):
            self.evaluate()

    def test_token_subsets_are_not_added_and_missing_is_not_zero(self):
        run = self.data["runs"][0]
        call = {"id": "call-1", "model": "test", "input_tokens": 100, "output_tokens": 20,
                "cache_read_tokens": 50, "cache_write_tokens": 10, "reasoning_tokens": 5}
        run["usage"] = {"complete": True, "calls": [call],
                        "evidence": [{"id": "recorder", "quote": "synthetic proof only"}]}
        usage = self.evaluate()["runs"][0]["usage"]
        self.assertEqual(usage["input_tokens"], 100)
        self.assertEqual(usage["output_tokens"], 20)
        run["usage"]["complete"] = False
        self.assertIsNone(self.evaluate()["runs"][0]["usage"]["input_tokens"])
        run["usage"]["calls"].append(copy.deepcopy(call))
        with self.assertRaises(score.ValidationError):
            self.evaluate()

    def test_cli_success_invalid_input_and_no_overwrite(self):
        record, output = self.root / "runs.json", self.root / "scores.json"
        spec_path = self.root / "v1-spec.json"
        spec = score.load_json(score.SPEC_PATH)
        spec["benchmark_id"] = "imx943-board-control-v1"
        spec_path.write_text(json.dumps(spec), encoding="utf-8")
        self.data["protocol_sha256"] = score.digest(spec_path)
        record.write_text(json.dumps(self.data), encoding="utf-8")
        command = [sys.executable, str(score.SPEC_PATH.with_name("score.py")),
                   "score", str(record), "--spec", str(spec_path), "--output", str(output)]
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["agents"]["A"]["balanced_score"], 100)
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        invalid = self.root / "invalid.json"
        invalid.write_text(json.dumps(score.template("A", "B", 2)), encoding="utf-8")
        rejected = self.root / "rejected.json"
        command[3], command[-1] = str(invalid), str(rejected)
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(rejected.exists())

    def test_recorder_seals_run_and_never_overwrites(self):
        path = self.root / "live.jsonl"
        score.record_event(path, "start", "run", "nonce", "")
        with self.assertRaises(FileExistsError):
            score.record_event(path, "start", "run", "nonce", "")
        with self.assertRaises(score.ValidationError):
            score.record_event(path, "tool", "different-run", None, "dispatch")
        score.record_event(path, "tool", None, None, "dispatch")
        score.record_event(path, "end", None, None, "finished")
        with self.assertRaises(score.ValidationError):
            score.record_event(path, "tool", None, None, "too late")

    def test_billing_delta_uses_gross_quantity_not_net_money(self):
        before = {"timePeriod": {"year": 2026, "month": 12, "day": 14},
                  "user": "test-account", "usageItems": []}
        item = {"product": "copilot", "sku": "test-sku", "model": "test-model",
                "unitType": "test-ai-credit-unit", "grossQuantity": 1.25,
                "netAmount": 0}
        after = {**before, "usageItems": [item]}
        result = score.billing_delta(before, after, "test-ai-credit-unit")
        self.assertEqual(result["gross_quantity_delta"], 1.25)
        self.assertFalse(result["attribution_verified"])
        before["usageItems"] = [{**item, "grossQuantity": 1}]
        self.assertEqual(score.billing_delta(before, after, "test-ai-credit-unit")[
            "gross_quantity_delta"], 0.25)
        before_path, after_path = self.root / "before.json", self.root / "after.json"
        before_path.write_text(json.dumps(before), encoding="utf-8")
        after_path.write_text(json.dumps(after), encoding="utf-8")
        output = self.root / "billing-delta.json"
        command = [
            sys.executable, str(score.SPEC_PATH.with_name("score.py")), "billing-delta",
            "--before", str(before_path), "--after", str(after_path),
            "--unit-type", "test-ai-credit-unit", "--output", str(output),
        ]
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(receipt["gross_quantity_delta"], 0.25)
        self.assertEqual(receipt["before_sha256"], score.digest(before_path))
        self.assertEqual(receipt["after_sha256"], score.digest(after_path))
        self.assertFalse(receipt["attribution_verified"])

    def test_billing_delta_rejects_scope_unit_decrease_and_duplicates(self):
        item = {"product": "copilot", "sku": "test-sku", "model": "test-model",
                "unitType": "test-unit", "grossQuantity": 1}
        before = {"timePeriod": {"year": 2026, "month": 12, "day": 14},
                  "user": "test-account", "usageItems": [item]}
        invalid_reports = (
            {**before, "user": "other-account"},
            {**before, "timePeriod": {"year": 2026, "month": 12, "day": 15}},
            {**before, "usageItems": [{**item, "unitType": "money"}]},
            {**before, "usageItems": [{**item, "grossQuantity": 0.5}]},
            {**before, "usageItems": [item, item]},
        )
        for after in invalid_reports:
            with self.assertRaises(score.ValidationError):
                score.billing_delta(before, after, "test-unit")


if __name__ == "__main__":
    unittest.main()
