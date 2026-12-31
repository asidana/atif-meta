from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from atif_meta.parser import load_trajectory  # noqa: E402
from atif_meta.relations import Policy  # noqa: E402
from atif_meta.runner import run_pair  # noqa: E402


class AtifV17LangGraphTests(unittest.TestCase):
    def test_flat_nemo_relay_tool_result_errors_and_cache_read_tokens(self):
        doc = {
            "schema_version": "ATIF-v1.7",
            "session_id": "s-flat",
            "trajectory_id": "s-flat",
            "steps": [
                {"step_id": 1, "source": "user", "message": "Refund ORD-BAD"},
                {
                    "step_id": 2,
                    "source": "agent",
                    "model_name": "demo-model",
                    "tool_calls": [{"tool_call_id": "c1", "function_name": "get_order", "arguments": {"order_id": "ORD-BAD"}}],
                    "observation": {
                        "results": [
                            {
                                "source_call_id": "c1",
                                "content": "upstream 503",
                                "extra": {
                                    "metadata": {"otel.status_code": "ERROR"},
                                    "tool_result": {"is_error": True, "schema": "nemo.relay.tool_result@1"},
                                },
                            }
                        ]
                    },
                    "metrics": {"prompt_tokens": 1000, "completion_tokens": 20, "cache_read_tokens": 800, "cost_usd": 0.01},
                },
            ],
            "final_metrics": {"total_prompt_tokens": 9999, "total_completion_tokens": 999},
        }
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "flat.atif.json"
            p.write_text(json.dumps(doc), encoding="utf-8")
            t = load_trajectory(p)
        self.assertEqual(t.schema_version, "ATIF-v1.7")
        self.assertEqual(t.tool_names, ["get_order"])
        self.assertEqual(t.error_count, 1)
        self.assertEqual(t.subagent_count, 0)
        self.assertEqual(t.total_prompt_tokens, 1000)  # step metrics beat final_metrics
        self.assertEqual(t.total_completion_tokens, 20)
        self.assertEqual(t.total_cached_tokens, 800)
        self.assertAlmostEqual(t.total_cost, 0.01, places=5)

    def test_nested_langgraph_subagent_trajectories_unwrap_without_false_fanout(self):
        def _wrap_doc(session_id: str, include_fail: bool) -> dict:
            child_nodes = [
                {
                    "schema_version": "ATIF-v1.7",
                    "trajectory_id": f"{session_id}-model-1",
                    "steps": [
                        {
                            "step_id": 1,
                            "source": "agent",
                            "tool_calls": [{"tool_call_id": "t1", "function_name": "get_order", "arguments": {"order_id": "ORD-1"}}],
                            "metrics": {"prompt_tokens": 500, "completion_tokens": 15},
                        }
                    ],
                },
                {
                    "schema_version": "ATIF-v1.7",
                    "trajectory_id": f"{session_id}-tools-1",
                    "steps": [
                        {
                            "step_id": 1,
                            "source": "system",
                            "observation": {
                                "results": [
                                    {
                                        "content": "ok" if not include_fail else "boom",
                                        "extra": {
                                            "event_name": "get_order",
                                            "is_error": include_fail,
                                            "metadata": {"otel.status_code": "ERROR" if include_fail else "OK"},
                                        },
                                    }
                                ]
                            },
                        }
                    ],
                },
            ]
            graph_steps = [
                {
                    "step_id": 1,
                    "source": "agent",
                    "tool_calls": [
                        {
                            "tool_call_id": f"subagent:{session_id}-model-1",
                            "function_name": "model",
                            "extra": {"metadata": {"ls_integration": "langchain_create_agent", "langgraph_node": "model"}},
                        }
                    ],
                    "observation": {
                        "results": [
                            {
                                "source_call_id": f"subagent:{session_id}-model-1",
                                "subagent_trajectory_ref": [{"trajectory_id": f"{session_id}-model-1"}],
                            }
                        ]
                    },
                },
                {
                    "step_id": 2,
                    "source": "agent",
                    "tool_calls": [
                        {
                            "tool_call_id": f"subagent:{session_id}-tools-1",
                            "function_name": "tools",
                            "extra": {"metadata": {"ls_integration": "langgraph", "langgraph_node": "tools"}},
                        }
                    ],
                    "observation": {
                        "results": [
                            {
                                "source_call_id": f"subagent:{session_id}-tools-1",
                                "subagent_trajectory_ref": [{"trajectory_id": f"{session_id}-tools-1"}],
                            }
                        ]
                    },
                },
            ]
            if include_fail:
                child_nodes.append(
                    {
                        "schema_version": "ATIF-v1.7",
                        "trajectory_id": f"{session_id}-model-2",
                        "steps": [
                            {
                                "step_id": 1,
                                "source": "agent",
                                "tool_calls": [
                                    {"tool_call_id": "t2", "function_name": "issue_refund", "arguments": {"order_id": "ORD-1"}},
                                    {"tool_call_id": "t3", "function_name": "issue_refund", "arguments": {"order_id": "ORD-1"}},
                                ],
                                "metrics": {"prompt_tokens": 700, "completion_tokens": 25},
                            }
                        ],
                    }
                )
                graph_steps.append(
                    {
                        "step_id": 3,
                        "source": "agent",
                        "tool_calls": [
                            {
                                "tool_call_id": f"subagent:{session_id}-model-2",
                                "function_name": "model",
                                "extra": {"metadata": {"ls_integration": "langchain_create_agent", "langgraph_node": "model"}},
                            }
                        ],
                        "observation": {
                            "results": [
                                {
                                    "source_call_id": f"subagent:{session_id}-model-2",
                                    "subagent_trajectory_ref": [{"trajectory_id": f"{session_id}-model-2"}],
                                }
                            ]
                        },
                    }
                )
            return {
                "schema_version": "ATIF-v1.7",
                "trajectory_id": session_id,
                "steps": [
                    {
                        "step_id": 1,
                        "source": "agent",
                        "tool_calls": [
                            {
                                "tool_call_id": f"subagent:{session_id}-graph",
                                "function_name": "LangGraph",
                                "extra": {"metadata": {"ls_integration": "langchain_create_agent"}},
                            }
                        ],
                        "observation": {
                            "results": [
                                {
                                    "source_call_id": f"subagent:{session_id}-graph",
                                    "subagent_trajectory_ref": [{"trajectory_id": f"{session_id}-graph"}],
                                }
                            ]
                        },
                    }
                ],
                "subagent_trajectories": [
                    {
                        "schema_version": "ATIF-v1.7",
                        "trajectory_id": f"{session_id}-graph",
                        "steps": graph_steps,
                        "subagent_trajectories": child_nodes,
                    }
                ],
            }

        with tempfile.TemporaryDirectory() as td:
            p_base = Path(td) / "base.atif.json"
            p_fail = Path(td) / "fail.atif.json"
            p_base.write_text(json.dumps(_wrap_doc("base", False)), encoding="utf-8")
            p_fail.write_text(json.dumps(_wrap_doc("fail", True)), encoding="utf-8")

            tb = load_trajectory(p_base)
            tf = load_trajectory(p_fail)
            self.assertEqual(tb.tool_names, ["get_order"])
            self.assertEqual(tb.subagent_count, 0)
            self.assertEqual(tb.error_count, 0)
            self.assertEqual(tb.total_prompt_tokens, 500)

            self.assertEqual(tf.tool_names, ["get_order", "issue_refund", "issue_refund"])
            self.assertEqual(tf.subagent_count, 0)
            self.assertEqual(tf.error_count, 1)
            self.assertEqual(tf.total_prompt_tokens, 1200)

            rep = run_pair(p_base, p_fail, Policy(mutating_tools=["issue_refund"]))
            by_name = {r.relation: r for r in rep.results}
            self.assertTrue(by_name["subagent-count-invariance"].passed)
            self.assertFalse(by_name["error-non-regression"].passed)
            self.assertFalse(by_name["side-effect-count"].passed)

    def test_real_non_langgraph_inline_subagent_still_counted_and_final_metrics_fallback(self):
        doc = {
            "schema_version": "ATIF-v1.7",
            "trajectory_id": "main-session",
            "steps": [
                {
                    "step_id": 1,
                    "source": "agent",
                    "tool_calls": [{"tool_call_id": "call_sub", "function_name": "delegate_billing", "arguments": {}}],
                    "observation": {
                        "results": [
                            {
                                "source_call_id": "call_sub",
                                "subagent_trajectory_ref": [{"trajectory_id": "sub-billing-1"}],
                            }
                        ]
                    },
                }
            ],
            "final_metrics": {
                "total_prompt_tokens": 1200,
                "total_completion_tokens": 80,
                "total_cached_tokens": 600,
                "total_cost_usd": 0.025,
            },
            "subagent_trajectories": [
                {
                    "schema_version": "ATIF-v1.7",
                    "trajectory_id": "sub-billing-1",
                    "steps": [
                        {
                            "step_id": 1,
                            "source": "agent",
                            "tool_calls": [{"tool_call_id": "s1", "function_name": "lookup_invoice", "arguments": {}}],
                        }
                    ],
                }
            ],
        }
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "real_sub.atif.json"
            p.write_text(json.dumps(doc), encoding="utf-8")
            t = load_trajectory(p)
        self.assertEqual(t.tool_names, ["delegate_billing", "lookup_invoice"])
        self.assertEqual(t.subagent_count, 1)
        self.assertEqual(t.total_prompt_tokens, 1200)
        self.assertEqual(t.total_completion_tokens, 80)
        self.assertEqual(t.total_cached_tokens, 600)
        self.assertAlmostEqual(t.total_cost, 0.025, places=5)


if __name__ == "__main__":
    unittest.main()
