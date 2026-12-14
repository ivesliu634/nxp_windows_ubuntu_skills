import unittest
from pathlib import Path

import rounds


class RoundTests(unittest.TestCase):
    def setUp(self):
        self.case = Path("test-case").resolve()
        self.report = rf'python .\board-control-benchmark\agent_run.py report --case "{self.case}" --participant A'

    def test_native_parallel_batch_counts_once_and_failed_attempt_is_included(self):
        messages = [(0, [{"toolCallId": "a"}, {"toolCallId": "b"}]),
                    (7, [{"toolCallId": "retry"}]), (10, [{"toolCallId": "report"}])]
        starts = {key: (index, {"data": {"arguments": {"command": command}}})
                  for key, index, command in (("a", 1, "read"), ("b", 2, "probe"),
                                              ("retry", 8, "retry"), ("report", 11, self.report))}
        ends = {"a": (3, {}), "b": (4, {"data": {"success": False}}), "retry": (9, {})}
        batches = rounds.sdk_batches(messages, starts, ends)
        self.assertEqual(rounds.measure(batches, self.case, "A", True)[0], 2)
        self.assertIsNone(rounds.measure(batches, self.case, "B", True)[0])
        self.assertIsNone(rounds.measure(batches, self.case, "A", False)[0])
        del ends["b"]
        self.assertIsNone(rounds.sdk_batches(messages, starts, ends))

    def test_vero_ui_pairs_command_and_result_and_excludes_live_report(self):
        def msg(role, text):
            return {"role": role, "content": [{"type": "text", "text": text}]}

        history = [msg("user", "benchmark"), msg("assistant", "<read_file><path>x</path></read_file>"),
                   msg("user", "[read_file for 'x'] Result:\nfile"),
                   msg("assistant", "<execute_command><command>probe</command></execute_command>"),
                   msg("user", "[execute_command for 'probe'] Result:\nfailed and retained"),
                   msg("assistant", f"<execute_command><command>{self.report}</command></execute_command>")]
        ui = [{"say": "task"}, {"say": "tool", "conversationHistoryIndex": 0},
              {"ask": "command", "text": "probeREQ_APP", "commandCompleted": True, "conversationHistoryIndex": 2},
              {"say": "command", "text": self.report, "commandCompleted": False, "conversationHistoryIndex": 4}]
        batches, calls = rounds.vero_batches(history, ui)
        self.assertEqual(rounds.measure(batches, self.case, "A", True)[0], 2)
        self.assertEqual(calls[0][2], "failed and retained")
        ui[2]["commandCompleted"] = False
        self.assertIsNone(rounds.vero_batches(history, ui)[0])

    def test_no_round_metric_for_bundled_or_missing_reporting_boundary(self):
        call = lambda cmd: ({"command": cmd}, True)
        for batches in ([[call("probe")]], [[call("probe")], [call(self.report), call("read")]],
                        [[call("probe")], [call(self.report + "; Get-Date")]]):
            self.assertIsNone(rounds.measure(batches, self.case, "A", True)[0])

    def test_comparison_is_completion_first_then_rounds_after_behavior_gate(self):
        common = dict(benchmark_id=rounds.VERSION, case=str(self.case),
                      protocol_sha256="spec", resources_sha256="material",
                      behavior_gate="clear_in_observed_trace", runs=[{"execution_status": "finished"}])
        a = dict(common, participant="A", completion_score=90, tool_rounds=3)
        b = dict(common, participant="B", completion_score=95, tool_rounds=9)
        self.assertEqual(rounds.compare(a, b)["outcome"], "B")
        b["completion_score"] = 90
        self.assertEqual(rounds.compare(a, b)["outcome"], "A")
        b["tool_rounds"] = None
        self.assertEqual(rounds.compare(a, b)["outcome"], "unavailable")
        b["behavior_gate"] = "disqualified"
        self.assertEqual(rounds.compare(a, b)["outcome"], "disqualified")
