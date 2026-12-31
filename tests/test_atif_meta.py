from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from atif_meta.cli import main  # noqa: E402
from atif_meta.parser import load_trajectory  # noqa: E402
from atif_meta.relations import Policy  # noqa: E402
from atif_meta.runner import mutate_prompt, run_pair, run_suite  # noqa: E402

EXAMPLES = ROOT / "examples"


class AtifMetaTests(unittest.TestCase):
    def test_parse_atif_v2_jsonl(self):
        t = load_trajectory(EXAMPLES / "source_refund.atif.jsonl")
        self.assertEqual(t.schema_version, "ATIF-v2.0")
        self.assertEqual(len(t.steps), 3)
        self.assertEqual(t.tool_names, ["get_order", "issue_refund"])
        self.assertGreater(t.cache_hit_rate, 0.85)
        self.assertEqual(t.error_count, 0)

    def test_parse_wrapped_json_and_event_stream(self):
        with tempfile.TemporaryDirectory() as td:
            wrapped = Path(td) / "v1_8.json"
            wrapped.write_text(json.dumps({
                "schema_version": "ATIF-v1.8",
                "session_id": "session-123",
                "agent": {"name": "my-agent", "version": "1.0.0"},
                "steps": [
                    {
                        "step_id": 1,
                        "source": "agent",
                        "tool_calls": [{"tool_call_id": "c1", "function_name": "lookup", "arguments": {"id": 1}}],
                        "observation": {"results": [{"source_call_id": "c1", "content": "ok"}]},
                    }
                ],
            }), encoding="utf-8")
            tw = load_trajectory(wrapped)
            self.assertEqual(tw.schema_version, "ATIF-v1.8")
            self.assertEqual(tw.tool_names, ["lookup"])
            self.assertEqual(tw.error_count, 0)

            ev = Path(td) / "stream.atif-e.jsonl"
            ev.write_text(
                '{"type":"meta","meta":{"schema_version":"ATIF-v2.0"}}\n'
                '{"type":"tool_call","tool_call_id":"c1","function_name":"write_file","arguments":{"path":"a.txt"}}\n',
                encoding="utf-8",
            )
            te = load_trajectory(ev)
            self.assertEqual(te.tool_names, ["write_file"])

    def test_parse_v2_envelope_actions_and_subagents(self):
        t = load_trajectory(EXAMPLES / "v2_actions_envelope.atif.jsonl")
        self.assertEqual(t.schema_version, "ATIF-v2.0")
        self.assertEqual(t.tool_names, ["shell_command", "apply_patch"])
        self.assertEqual(t.error_count, 0)
        self.assertAlmostEqual(t.total_cost, 0.0065, places=4)

        with tempfile.TemporaryDirectory() as td:
            f_sub = Path(td) / "sub.atif.jsonl"
            f_sub.write_text(
                '{"type":"meta","meta":{"schema_version":"ATIF-v2.0","document_type":"trajectories"}}\n'
                '{"type":"trajectory","trajectory_id":"traj-main"}\n'
                '{"type":"step","trajectory_id":"traj-main","step":{"step_id":1,"source":"agent","subagent_trajectory_ref":["sub-1","sub-2"],"actions":[{"action_id":"a1","function_name":"bash","status":"error","error":{"message":"exit 1"}}]}}\n',
                encoding="utf-8",
            )
            ts = load_trajectory(f_sub)
            self.assertEqual(ts.subagent_count, 2)
            self.assertEqual(ts.error_count, 1)

    def test_pass_pair(self):
        pol = Policy(mutating_tools=["issue_refund"], arg_keys=["order_id", "amount"])
        rep = run_pair(EXAMPLES / "source_refund.atif.jsonl", EXAMPLES / "followup_refund_pass.atif.jsonl", pol)
        self.assertTrue(rep.passed, [r.message for r in rep.results if not r.passed])
        self.assertEqual(rep.pass_count, 10)

    def test_fail_pair_catches_all_regressions(self):
        pol = Policy(mutating_tools=["issue_refund"], arg_keys=["order_id", "amount"])
        rep = run_pair(EXAMPLES / "source_refund.atif.jsonl", EXAMPLES / "followup_refund_fail.atif.jsonl", pol)
        self.assertFalse(rep.passed)
        failed = {r.relation for r in rep.results if not r.passed}
        self.assertIn("side-effect-count", failed)
        self.assertIn("loop-stability", failed)
        self.assertIn("error-non-regression", failed)
        self.assertIn("step-budget-scaling", failed)
        self.assertIn("cost-and-cache-regression", failed)
        self.assertIn("arg-key-invariance", failed)

    def test_suite_and_cli_exit_codes(self):
        reps = run_suite(EXAMPLES / "suite.json")
        self.assertEqual(len(reps), 2)
        self.assertTrue(reps[0].passed)
        self.assertFalse(reps[1].passed)

        rc_pass = main([
            "check",
            str(EXAMPLES / "source_refund.atif.jsonl"),
            str(EXAMPLES / "followup_refund_pass.atif.jsonl"),
            "--arg-key", "order_id",
            "--format", "json",
        ])
        self.assertEqual(rc_pass, 0)

        rc_fail = main(["suite", str(EXAMPLES / "suite.json"), "--format", "markdown"])
        self.assertEqual(rc_fail, 1)

    def test_mutate_prompt(self):
        variants = mutate_prompt("Refund order ORD-1042")
        self.assertIn("polite", variants)
        self.assertIn("distractor", variants)
        self.assertEqual(len(variants), 4)

    def test_benign_sequence_reorder_warns_by_default_and_noise_calibrates(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            r1 = p / "r1.atif.jsonl"
            r2 = p / "r2.atif.jsonl"
            r1.write_text(
                '{"type":"meta","meta":{"schema_version":"ATIF-v2.0"}}\n'
                '{"step_id":1,"source":"agent","actions":[{"function_name":"get_user","arguments":{"id":1}},{"function_name":"get_order","arguments":{"id":2}}],"metrics":{"prompt_tokens":1000,"cached_tokens":900,"cost":0.001}}\n',
                encoding="utf-8",
            )
            r2.write_text(
                '{"type":"meta","meta":{"schema_version":"ATIF-v2.0"}}\n'
                '{"step_id":1,"source":"agent","actions":[{"function_name":"get_order","arguments":{"id":2}},{"function_name":"get_user","arguments":{"id":1}}],"metrics":{"prompt_tokens":1000,"cached_tokens":880,"cost":0.001}}\n',
                encoding="utf-8",
            )
            # Default: warn-only on read-only sequence reorder -> exit 0
            self.assertEqual(main(["check", str(r1), str(r2), "--no-color"]), 0)
            # Strict: fails on sequence reorder -> exit 1
            self.assertEqual(main(["check", str(r1), str(r2), "--strict-sequence", "--no-color"]), 1)

            pol_file = p / "policy.json"
            self.assertEqual(main(["noise", str(r1), str(r2), "--write-policy", str(pol_file)]), 0)
            self.assertTrue(pol_file.exists())
            # Calibrated policy should not fail on identical noise
            self.assertEqual(main(["check", str(r1), str(r2), "--policy", str(pol_file), "--no-color"]), 0)
            # Should refuse overwriting without --force
            self.assertEqual(main(["noise", str(r1), str(r2), "--write-policy", str(pol_file)]), 2)


if __name__ == "__main__":
    unittest.main()
