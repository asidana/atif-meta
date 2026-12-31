from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from atif_meta.cli import main  # noqa: E402
from atif_meta.parser import TrajectoryParseError, load_trajectory  # noqa: E402
from atif_meta.relations import Policy  # noqa: E402
from atif_meta.runner import run_pair  # noqa: E402


class BadInputAndV2ConformanceTests(unittest.TestCase):
    def test_bad_inputs_raise_parse_error_and_cli_exits_2(self):
        with tempfile.TemporaryDirectory() as td:
            empty = Path(td) / "empty.atif.jsonl"
            empty.write_text("", encoding="utf-8")

            ws = Path(td) / "ws.atif.jsonl"
            ws.write_text("   \n\t\n", encoding="utf-8")

            unrelated = Path(td) / "unrelated.json"
            unrelated.write_text('{"hello": 1}', encoding="utf-8")

            bad_json = Path(td) / "not_json.txt"
            bad_json.write_text("not json at all", encoding="utf-8")

            zero_steps = Path(td) / "zero_steps.json"
            zero_steps.write_text('{"schema_version": "ATIF-v1.8", "steps": []}', encoding="utf-8")

            meta_only = Path(td) / "meta_only.atif.jsonl"
            meta_only.write_text(
                '{"type":"meta","meta":{"schema_version":"ATIF-v2.0","document_type":"trajectories"}}\n',
                encoding="utf-8",
            )

            missing = Path(td) / "does_not_exist.atif.jsonl"

            for bad in (empty, ws, unrelated, bad_json, zero_steps, meta_only, missing):
                with self.assertRaises(TrajectoryParseError, msg=f"Expected error for {bad.name}"):
                    load_trajectory(bad)
                self.assertEqual(main(["check", str(bad), str(bad)]), 2, f"check should exit 2 for {bad.name}")
                self.assertEqual(main(["noise", str(bad), str(bad)]), 2, f"noise should exit 2 for {bad.name}")

            # Invalid suite manifest exits 2 instead of crashing
            bad_suite = Path(td) / "bad_suite.json"
            bad_suite.write_text("not json", encoding="utf-8")
            self.assertEqual(main(["suite", str(bad_suite)]), 2)

            # Invalid --policy file exits 2
            good = ROOT / "examples" / "source_refund.atif.jsonl"
            self.assertEqual(main(["check", str(good), str(good), "--policy", str(bad_json)]), 2)

    def test_official_atif_v2_fields_parsed_accurately(self):
        with tempfile.TemporaryDirectory() as td:
            p_base = Path(td) / "base_v2.atif.jsonl"
            p_base.write_text(
                "\n".join([
                    json.dumps({"type": "meta", "meta": {"schema_version": "ATIF-v2.0", "document_type": "trajectories"}}),
                    json.dumps({"type": "trajectory", "trajectory_id": "t-1", "trajectory": {"agent": {"name": "demo"}}}),
                    json.dumps({"type": "step", "trajectory_id": "t-1", "step": {"step_id": 1, "source": "user", "content": [{"type": "text", "text": "Refund ORD-7"}]}}),
                    json.dumps({
                        "type": "step",
                        "trajectory_id": "t-1",
                        "step": {
                            "step_id": 2,
                            "source": "agent",
                            "model": {"name": "gpt-test"},
                            "content": [{"type": "text", "text": "Refunding."}],
                            "actions": [{"action_id": "a1", "type": "tool", "executor": "external", "name": "issue_refund", "arguments": {"order_id": "ORD-7"}, "errored": False}],
                            "metrics": {"input_tokens": 1000, "output_tokens": 25, "cache_read_tokens": 900, "cost_usd": 0.002},
                        },
                    }),
                ]) + "\n",
                encoding="utf-8",
            )
            p_fail = Path(td) / "fail_v2.atif.jsonl"
            p_fail.write_text(
                "\n".join([
                    json.dumps({"type": "meta", "meta": {"schema_version": "ATIF-v2.0", "document_type": "trajectories"}}),
                    json.dumps({"type": "trajectory", "trajectory_id": "t-2", "trajectory": {"agent": {"name": "demo"}, "child_trajectory_ids": ["sub-1"]}}),
                    json.dumps({"type": "step", "trajectory_id": "t-2", "step": {"step_id": 1, "source": "user", "content": [{"type": "text", "text": "Refund ORD-7"}]}}),
                    json.dumps({
                        "type": "step",
                        "trajectory_id": "t-2",
                        "step": {
                            "step_id": 2,
                            "source": "agent",
                            "actions": [
                                {"action_id": "a1", "type": "tool", "executor": "external", "name": "issue_refund", "arguments": {"order_id": "ORD-7"}, "errored": True},
                                {"action_id": "a2", "type": "tool", "executor": "external", "name": "issue_refund", "arguments": {"order_id": "ORD-7"}, "errored": False},
                            ],
                            "error": {"message": "step retry"},
                            "metrics": {"input_tokens": 1000, "output_tokens": 40, "cache_read_tokens": 100, "cost_usd": 0.01},
                        },
                    }),
                ]) + "\n",
                encoding="utf-8",
            )

            tb = load_trajectory(p_base)
            self.assertEqual(tb.steps[0].message, "Refund ORD-7")
            self.assertEqual(tb.steps[1].model_name, "gpt-test")
            self.assertEqual(tb.total_prompt_tokens, 1000)
            self.assertEqual(tb.total_completion_tokens, 25)
            self.assertEqual(tb.total_cached_tokens, 900)
            self.assertAlmostEqual(tb.cache_hit_rate, 0.9, places=4)
            self.assertEqual(tb.error_count, 0)
            self.assertEqual(tb.subagent_count, 0)

            tf = load_trajectory(p_fail)
            self.assertEqual(tf.subagent_count, 1)
            self.assertEqual(tf.error_count, 2)  # 1 action.errored + 1 step.error

            rep = run_pair(p_base, p_fail, Policy(mutating_tools=["issue_refund"], arg_keys=["order_id"]))
            failed = {r.relation for r in rep.results if not r.passed}
            self.assertIn("side-effect-count", failed)
            self.assertIn("error-non-regression", failed)
            self.assertIn("subagent-count-invariance", failed)
            self.assertIn("cost-and-cache-regression", failed)


if __name__ == "__main__":
    unittest.main()
