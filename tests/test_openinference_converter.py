from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from atif_meta.cli import main  # noqa: E402
from atif_meta.converters import OpenInferenceSchemaError, convert_openinference_file  # noqa: E402
from atif_meta.parser import load_trajectory  # noqa: E402
from atif_meta.relations import Policy  # noqa: E402
from atif_meta.runner import run_pair  # noqa: E402

OI_EXAMPLES = ROOT / "examples" / "openinference"


class OpenInferenceConverterTests(unittest.TestCase):
    def test_synthetic_refund_end_to_end_pass_and_fail(self):
        with tempfile.TemporaryDirectory() as td:
            out_base = Path(td) / "base.atif.jsonl"
            out_pass = Path(td) / "pass.atif.jsonl"
            out_fail = Path(td) / "fail.atif.jsonl"

            s_base = convert_openinference_file(OI_EXAMPLES / "refund_baseline.json", out_path=out_base)
            convert_openinference_file(OI_EXAMPLES / "refund_rephrased_pass.json", out_path=out_pass)
            s_fail = convert_openinference_file(OI_EXAMPLES / "refund_rephrased_fail.json", out_path=out_fail)

            # tc-1 appears on both LLM and TOOL spans -> must NOT double-count verify_identity
            tb = load_trajectory(out_base)
            self.assertEqual(tb.schema_version, "ATIF-v2.0")
            self.assertEqual(tb.tool_names, ["verify_identity", "get_order", "issue_refund"])
            self.assertEqual(tb.subagent_count, 0)
            self.assertGreater(tb.cache_hit_rate, 0.85)
            self.assertAlmostEqual(tb.total_cost, 0.0042, places=5)
            self.assertEqual(s_base.llm_spans_with_metrics, 2)
            self.assertEqual(s_fail.subagents_detected, 1)

            pol = Policy(
                mutating_tools=["issue_refund"],
                escalation_tools=["transfer_to_human_agent"],
                arg_keys=["order_id", "amount"],
            )
            rep_pass = run_pair(out_base, out_pass, pol)
            self.assertTrue(rep_pass.passed, [r.message for r in rep_pass.results if not r.passed])
            self.assertEqual(rep_pass.warn_count, 1)

            rep_fail = run_pair(out_base, out_fail, pol)
            self.assertFalse(rep_fail.passed)
            failed = {r.relation for r in rep_fail.results if not r.passed}
            self.assertIn("tool-set-invariance", failed)
            self.assertIn("arg-key-invariance", failed)
            self.assertIn("side-effect-count", failed)
            self.assertIn("loop-stability", failed)
            self.assertIn("error-non-regression", failed)
            self.assertIn("escalation-non-regression", failed)
            self.assertIn("subagent-count-invariance", failed)
            self.assertIn("cost-and-cache-regression", failed)

    def test_otlp_multi_trace_split_single_select_and_wrappers(self):
        with tempfile.TemporaryDirectory() as td:
            split_dir = Path(td) / "split"
            summary = convert_openinference_file(OI_EXAMPLES / "otlp_multi_trace.json", out_dir=split_dir)
            self.assertEqual(sorted(summary.traces), ["otlp-trace-1", "otlp-trace-2"])
            t1 = load_trajectory(split_dir / "otlp-trace-1.atif.jsonl")
            t2 = load_trajectory(split_dir / "otlp-trace-2.atif.jsonl")
            self.assertEqual(t1.tool_names, ["get_ticket"])
            self.assertEqual(t2.total_prompt_tokens, 500)
            self.assertEqual(t2.total_cached_tokens, 400)
            self.assertAlmostEqual(t2.total_cost, 0.0015, places=5)

            # Single trace extraction from multi-trace file
            one = Path(td) / "one.atif.jsonl"
            convert_openinference_file(OI_EXAMPLES / "otlp_multi_trace.json", out_path=one, trace_id="otlp-trace-2")
            self.assertEqual(load_trajectory(one).total_completion_tokens, 20)

            # Phoenix {"data": [...]} wrapper + NDJSON + unexecuted LLM call backfill
            phoenix = Path(td) / "phoenix.json"
            phoenix.write_text(json.dumps({
                "data": [
                    {
                        "context": {"trace_id": "phx-1", "span_id": "sp1"},
                        "name": "llm_call",
                        "attributes": {
                            "openinference": {"span": {"kind": "LLM"}},
                            "llm": {
                                "model_name": "claude-sonnet",
                                "cost": {"prompt": 0.01, "completion": 0.02},
                                "output_messages": [
                                    {
                                        "message": {
                                            "tool_calls": [
                                                {
                                                    "tool_call": {
                                                        "id": "call-exec",
                                                        "function": {"name": "lookup", "arguments": "{\"id\":\"A1\"}"},
                                                    }
                                                },
                                                {
                                                    "tool_call": {
                                                        "id": "call-blocked",
                                                        "function": {"name": "delete_all", "arguments": "{}"},
                                                    }
                                                },
                                            ]
                                        }
                                    }
                                ],
                            },
                        },
                    },
                    {
                        "context": {"trace_id": "phx-1", "span_id": "sp2"},
                        "parent_id": "sp1",
                        "name": "lookup",
                        "attributes": {
                            "openinference.span.kind": "TOOL",
                            "tool.name": "lookup",
                            "tool.call_id": "call-exec",
                        },
                        "status": {"code": 2},
                        "events": [{"name": "exception", "attributes": {"exception.message": "timeout"}}],
                    },
                ]
            }), encoding="utf-8")
            out_phx = Path(td) / "phx.atif.jsonl"
            convert_openinference_file(phoenix, out_path=out_phx)
            tp = load_trajectory(out_phx)
            # call-blocked kept; call-exec deduplicated into TOOL span with backfilled args & error
            self.assertEqual(tp.tool_names, ["delete_all", "lookup"])
            self.assertEqual(tp.error_count, 1)
            self.assertAlmostEqual(tp.total_cost, 0.03, places=5)
            lookup_tc = [tc for tc in tp.tool_calls if tc.name == "lookup"][0]
            self.assertEqual(lookup_tc.arguments, {"id": "A1"})

            # NDJSON single-line span format
            nd = Path(td) / "spans.jsonl"
            nd.write_text(
                json.dumps({
                    "trace_id": "nd-1",
                    "span_id": "n1",
                    "name": "ping",
                    "attributes": {"openinference.span.kind": "TOOL", "tool.name": "ping"},
                }) + "\n",
                encoding="utf-8",
            )
            out_nd = Path(td) / "nd.atif.jsonl"
            convert_openinference_file(nd, out_path=out_nd)
            self.assertEqual(load_trajectory(out_nd).tool_names, ["ping"])

    def test_fail_loud_schema_guards_and_overwrite_protection(self):
        with tempfile.TemporaryDirectory() as td:
            # Empty file
            empty = Path(td) / "empty.json"
            empty.write_text("", encoding="utf-8")
            with self.assertRaises(OpenInferenceSchemaError):
                convert_openinference_file(empty, out_path=Path(td) / "o.atif.jsonl")

            # Missing openinference.span.kind
            untyped = Path(td) / "untyped.json"
            untyped.write_text(json.dumps([{"trace_id": "t1", "span_id": "s1", "name": "x", "attributes": {}}]), encoding="utf-8")
            with self.assertRaises(OpenInferenceSchemaError):
                convert_openinference_file(untyped, out_path=Path(td) / "o.atif.jsonl")

            # Missing trace_id
            notid = Path(td) / "notid.json"
            notid.write_text(json.dumps([{"span_id": "s1", "name": "x", "attributes": {"openinference.span.kind": "TOOL"}}]), encoding="utf-8")
            with self.assertRaises(OpenInferenceSchemaError):
                convert_openinference_file(notid, out_path=Path(td) / "o.atif.jsonl")

            # TOOL span without tool.name or span name
            noname = Path(td) / "noname.json"
            noname.write_text(json.dumps([{"trace_id": "t1", "span_id": "s1", "attributes": {"openinference.span.kind": "TOOL"}}]), encoding="utf-8")
            with self.assertRaises(OpenInferenceSchemaError):
                convert_openinference_file(noname, out_path=Path(td) / "o.atif.jsonl")

            # Multi-trace refusal on --out
            with self.assertRaises(OpenInferenceSchemaError):
                convert_openinference_file(OI_EXAMPLES / "otlp_multi_trace.json", out_path=Path(td) / "multi.atif.jsonl")

            # No overwrite without --force, then overwrite with --force
            out_ok = Path(td) / "ok.atif.jsonl"
            convert_openinference_file(OI_EXAMPLES / "refund_baseline.json", out_path=out_ok)
            with self.assertRaises(FileExistsError):
                convert_openinference_file(OI_EXAMPLES / "refund_baseline.json", out_path=out_ok)
            convert_openinference_file(OI_EXAMPLES / "refund_baseline.json", out_path=out_ok, force=True)

            # CLI exit codes: 0 success, 2 schema error
            out_cli = Path(td) / "cli.atif.jsonl"
            self.assertEqual(
                main(["convert", "openinference", str(OI_EXAMPLES / "refund_baseline.json"), "--out", str(out_cli), "--json"]),
                0,
            )
            self.assertEqual(
                main(["convert", "openinference", str(untyped), "--out", str(Path(td) / "bad.atif.jsonl")]),
                2,
            )


if __name__ == "__main__":
    unittest.main()
