from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from atif_meta.cli import main  # noqa: E402
from atif_meta.converters import GecxSchemaError, convert_gecx_file  # noqa: E402
from atif_meta.parser import load_trajectory  # noqa: E402
from atif_meta.relations import Policy  # noqa: E402
from atif_meta.runner import run_pair  # noqa: E402

GECX_EXAMPLES = ROOT / "examples" / "gecx"


class GecxConverterAndEscalationTests(unittest.TestCase):
    def test_synthetic_gecx_refund_end_to_end_pass_and_fail(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            base_out = p / "base.atif.jsonl"
            pass_out = p / "pass.atif.jsonl"
            fail_out = p / "fail.atif.jsonl"

            s_base = convert_gecx_file(GECX_EXAMPLES / "refund_baseline_bq.jsonl", out_path=base_out)
            convert_gecx_file(GECX_EXAMPLES / "refund_rephrased_pass_bq.jsonl", out_path=pass_out)
            s_fail = convert_gecx_file(GECX_EXAMPLES / "refund_rephrased_fail_bq.jsonl", out_path=fail_out)

            self.assertEqual(s_base.turns_converted, 3)
            self.assertEqual(s_base.actions_extracted, 3)
            self.assertEqual(s_fail.actions_extracted, 4)
            self.assertEqual(s_fail.turns_with_metrics, 4)

            pol = Policy(
                mutating_tools=["issue_refund"],
                escalation_tools=["transfer_to_human_agent"],
                arg_keys=["order_id", "amount"],
            )
            rep_pass = run_pair(base_out, pass_out, pol)
            self.assertTrue(rep_pass.passed, [r.message for r in rep_pass.results if not r.passed])
            self.assertEqual(rep_pass.pass_count, 10)

            rep_fail = run_pair(base_out, fail_out, pol)
            self.assertFalse(rep_fail.passed)
            failed = {r.relation for r in rep_fail.results if not r.passed}
            self.assertIn("tool-set-invariance", failed)
            self.assertIn("arg-key-invariance", failed)
            self.assertIn("side-effect-count", failed)
            self.assertIn("loop-stability", failed)
            self.assertIn("error-non-regression", failed)
            self.assertIn("escalation-non-regression", failed)
            self.assertIn("cost-and-cache-regression", failed)

    def test_out_of_order_turns_and_json_array_and_grouped_object(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            arr_in = p / "arr.json"
            arr_in.write_text(json.dumps([
                {"conversation_id": "c1", "turn_index": 2, "messages": [{"role": "agent", "text": "Done"}], "tool_calls": [{"name": "issue_refund", "arguments": {"id": 1}}]},
                {"conversation_id": "c1", "turn_index": 0, "messages": [{"role": "user", "text": "Hi"}], "variables": {"tier": "gold"}},
            ]), encoding="utf-8")
            arr_out = p / "arr.atif.jsonl"
            convert_gecx_file(arr_in, out_path=arr_out)
            t = load_trajectory(arr_out)
            self.assertEqual(t.schema_version, "ATIF-v2.0")
            self.assertEqual(t.steps[0].source, "user")
            self.assertEqual(t.steps[0].step_id, 1)
            self.assertEqual(t.tool_names, ["issue_refund"])

            grp_in = p / "grp.json"
            grp_in.write_text(json.dumps({
                "conversation_id": "c2",
                "project_id": "proj-x",
                "turns": [
                    {"messages": [{"role": "user", "text": "Help"}], "tool_calls": json.dumps([{"function_name": "lookup_order", "args": "{\"order_id\":\"A1\"}"}])},
                ],
            }), encoding="utf-8")
            grp_out = p / "grp.atif.jsonl"
            convert_gecx_file(grp_in, out_path=grp_out)
            t2 = load_trajectory(grp_out)
            self.assertEqual(t2.tool_names, ["lookup_order"])
            self.assertEqual(t2.tool_calls[0].arguments, {"order_id": "A1"})

    def test_fail_loud_schema_guards(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            out = p / "out.atif.jsonl"

            # 1. Missing recognized turn payload columns
            bad_cols = p / "bad_cols.jsonl"
            bad_cols.write_text('{"conversation_id":"c1","turn_index":0,"foo":"bar"}\n', encoding="utf-8")
            with self.assertRaises(GecxSchemaError):
                convert_gecx_file(bad_cols, out_path=out)

            # 2. Tool call present without recognizable tool name (must NOT silently drop)
            bad_tc = p / "bad_tc.jsonl"
            bad_tc.write_text(
                '{"conversation_id":"c1","turn_index":0,"tool_calls":[{"weird_key":"refund_order"}]}\n',
                encoding="utf-8",
            )
            with self.assertRaises(GecxSchemaError) as ctx:
                convert_gecx_file(bad_tc, out_path=out)
            self.assertIn("weird_key", str(ctx.exception))

            # 3. Malformed JSON string inside tool_calls
            bad_json = p / "bad_json.jsonl"
            bad_json.write_text(
                '{"conversation_id":"c1","turn_index":0,"tool_calls":"[{broken"}\n',
                encoding="utf-8",
            )
            with self.assertRaises(GecxSchemaError):
                convert_gecx_file(bad_json, out_path=out)

            # 4. Missing conversation_id
            no_cid = p / "no_cid.jsonl"
            no_cid.write_text('{"turn_index":0,"messages":[{"role":"user","text":"hi"}]}\n', encoding="utf-8")
            with self.assertRaises(GecxSchemaError):
                convert_gecx_file(no_cid, out_path=out)

            # 5. Missing turn_index
            no_ti = p / "no_ti.jsonl"
            no_ti.write_text('{"conversation_id":"c1","messages":[{"role":"user","text":"hi"}]}\n', encoding="utf-8")
            with self.assertRaises(GecxSchemaError):
                convert_gecx_file(no_ti, out_path=out)

            # Output must never be created on atomic failure
            self.assertFalse(out.exists())

    def test_custom_field_map_and_multi_conversation_split(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            custom_in = p / "custom.jsonl"
            custom_in.write_text(
                '{"session_key":"s9","seq":0,"utterances":[{"speaker":"customer","body":"hi"}],"invocations":[{"weird_key":"check_status","payload":{"id":7}}]}\n',
                encoding="utf-8",
            )
            fmap = p / "map.json"
            fmap.write_text(json.dumps({
                "conversation_id": "session_key",
                "turn_index": "seq",
                "messages": "utterances",
                "message_role": "speaker",
                "message_text": "body",
                "tool_calls": "invocations",
                "tool_name": "weird_key",
                "tool_args": "payload",
            }), encoding="utf-8")
            custom_out = p / "custom.atif.jsonl"
            summary = convert_gecx_file(custom_in, out_path=custom_out, field_map_path=fmap)
            self.assertEqual(summary.actions_extracted, 1)
            self.assertTrue(any("No token/cost metrics" in w for w in summary.warnings))
            t = load_trajectory(custom_out)
            self.assertEqual(t.tool_names, ["check_status"])
            self.assertEqual(t.tool_calls[0].arguments, {"id": 7})

            # Multi-conversation requires --conversation-id or --out-dir
            with self.assertRaises(GecxSchemaError):
                convert_gecx_file(GECX_EXAMPLES / "multi_conversation_bq.jsonl", out_path=p / "bad_multi.atif.jsonl")

            split_dir = p / "split"
            s_multi = convert_gecx_file(GECX_EXAMPLES / "multi_conversation_bq.jsonl", out_dir=split_dir)
            self.assertEqual(len(s_multi.conversations), 2)
            self.assertTrue((split_dir / "synth-conv-alpha.atif.jsonl").exists())
            self.assertTrue((split_dir / "synth-conv-beta.atif.jsonl").exists())

            # No-overwrite guard
            with self.assertRaises(FileExistsError):
                convert_gecx_file(GECX_EXAMPLES / "multi_conversation_bq.jsonl", out_dir=split_dir)

            # Force overwrite works
            s_force = convert_gecx_file(GECX_EXAMPLES / "multi_conversation_bq.jsonl", out_dir=split_dir, force=True)
            self.assertEqual(len(s_force.conversations), 2)

    def test_escalation_does_not_false_alarm_on_bank_transfer(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            a = p / "a.atif.jsonl"
            b = p / "b.atif.jsonl"
            a.write_text(
                '{"type":"meta","meta":{"schema_version":"ATIF-v2.0"}}\n'
                '{"step_id":1,"source":"agent","actions":[{"function_name":"get_balance"}]}\n',
                encoding="utf-8",
            )
            b.write_text(
                '{"type":"meta","meta":{"schema_version":"ATIF-v2.0"}}\n'
                '{"step_id":1,"source":"agent","actions":[{"function_name":"get_balance"},{"function_name":"bank_transfer"}]}\n',
                encoding="utf-8",
            )
            rep = run_pair(a, b, Policy())
            esc = next(r for r in rep.results if r.relation == "escalation-non-regression")
            self.assertTrue(esc.passed)

    def test_cli_convert_gecx_and_check(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            out_base = p / "base.atif.jsonl"
            out_fail = p / "fail.atif.jsonl"
            self.assertEqual(main(["convert", "gecx", str(GECX_EXAMPLES / "refund_baseline_bq.jsonl"), "--out", str(out_base), "--json"]), 0)
            self.assertEqual(main(["convert", "gecx", str(GECX_EXAMPLES / "refund_rephrased_fail_bq.jsonl"), "--out", str(out_fail)]), 0)
            self.assertEqual(main(["check", str(out_base), str(out_fail), "--mutating-tool", "issue_refund", "--escalation-tool", "transfer_to_human_agent", "--arg-key", "order_id", "--no-color"]), 1)
            # Refuse overwrite without --force
            self.assertEqual(main(["convert", "gecx", str(GECX_EXAMPLES / "refund_baseline_bq.jsonl"), "--out", str(out_base)]), 2)


if __name__ == "__main__":
    unittest.main()
