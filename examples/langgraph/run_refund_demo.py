"""Runnable LangGraph -> NVIDIA NeMo Relay -> ATIF-v1.7 demo for atif-meta.

Uses a deterministic scripted chat model and fake refund tools so anyone can
reproduce real ``nemo_relay.AtifExporter`` ATIF-v1.7 exports offline with zero
API keys and zero cost.

Install optional demo dependencies (NOT required by atif-meta itself):
    pip install "nemo-relay[langgraph]"

Run:
    python examples/langgraph/run_refund_demo.py
    python examples/langgraph/run_refund_demo.py --configure-graph   # nested subagent_trajectories shape

Then compare the exported trajectories with atif-meta:
    atif-meta check /tmp/lg_base.atif.json /tmp/lg_pass.atif.json \\
      --mutating-tool issue_refund --escalation-tool transfer_to_human_agent \\
      --arg-key order_id --arg-key amount

    atif-meta check /tmp/lg_base.atif.json /tmp/lg_fail.atif.json \\
      --mutating-tool issue_refund --escalation-tool transfer_to_human_agent \\
      --arg-key order_id --arg-key amount
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Sequence

from langchain.agents import create_agent
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import ToolException, tool

import nemo_relay
from nemo_relay.integrations.langgraph import NemoRelayMiddleware, configure_graph


@tool
def verify_identity(order_id: str) -> str:
    """Fake identity check (read-only)."""
    return json.dumps({"verified": True, "order_id": order_id})


@tool
def get_order(order_id: str) -> str:
    """Fake order lookup (raises ToolException for ORD-BAD)."""
    if order_id == "ORD-BAD":
        raise ToolException("order lookup failed: upstream 503")
    return json.dumps({"order_id": order_id, "status": "delivered", "amount": 49.0})


get_order.handle_tool_error = True


@tool
def issue_refund(order_id: str, amount: float) -> str:
    """Fake refund side effect (never hits a real payment API)."""
    return json.dumps({"refund_id": f"rf_{order_id}", "amount": amount, "status": "ok"})


@tool
def transfer_to_human_agent(reason: str) -> str:
    """Fake human-agent escalation."""
    return json.dumps({"ticket_id": "ESC-99", "reason": reason})


class ScriptedChatModel(BaseChatModel):
    """Deterministic fake chat model returning pre-scripted AIMessages."""

    script: list[AIMessage]
    cursor: int = 0
    model_name: str = "demo-model"

    @property
    def _llm_type(self) -> str:
        return "scripted-demo-chat"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> "ScriptedChatModel":
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        msg = self.script[self.cursor]
        self.cursor += 1
        return ChatResult(
            generations=[ChatGeneration(message=msg)],
            llm_output={"model_name": self.model_name},
        )


def _ai(content: str, calls: list[dict[str, Any]], inp: int, out: int, cache_read: int) -> AIMessage:
    return AIMessage(
        content=content,
        tool_calls=calls,
        usage_metadata={
            "input_tokens": inp,
            "output_tokens": out,
            "total_tokens": inp + out,
            "input_token_details": {"cache_read": cache_read},
        },
        response_metadata={"model_name": "demo-model"},
    )


def export_run(
    session_id: str,
    prompt: str,
    script: list[AIMessage],
    *,
    use_configure_graph: bool = False,
) -> dict[str, Any]:
    tools = [verify_identity, get_order, issue_refund, transfer_to_human_agent]
    agent = create_agent(
        model=ScriptedChatModel(script=script),
        tools=tools,
        middleware=[NemoRelayMiddleware()],
    )
    if use_configure_graph:
        agent = configure_graph(agent)

    exporter = nemo_relay.AtifExporter(
        session_id,
        "refund-langgraph-demo",
        "0.1.0",
        model_name="demo-model",
    )
    exporter.register(f"atif-{session_id}")
    try:
        with nemo_relay.scope.scope("refund-langgraph-demo", nemo_relay.ScopeType.Agent):
            agent.invoke({"messages": [HumanMessage(content=prompt)]})
        return json.loads(exporter.export_json())
    finally:
        exporter.deregister(f"atif-{session_id}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Export LangGraph refund demo runs via NeMo Relay (ATIF-v1.7).")
    parser.add_argument("--out-dir", default="/tmp", help="Directory for exported .atif.json files (default: /tmp)")
    parser.add_argument("--prefix", default="lg_", help="Filename prefix (default: lg_)")
    parser.add_argument(
        "--configure-graph",
        action="store_true",
        help="Also install configure_graph() to emit nested subagent_trajectories[] node spans",
    )
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    cases = {
        "base": (
            "Please refund order ORD-1042 because it arrived damaged.",
            [
                _ai("Verifying identity.", [{"name": "verify_identity", "args": {"order_id": "ORD-1042"}, "id": "c1"}], 1000, 30, 850),
                _ai("Checking order.", [{"name": "get_order", "args": {"order_id": "ORD-1042"}, "id": "c2"}], 1200, 35, 1000),
                _ai("Issuing refund.", [{"name": "issue_refund", "args": {"order_id": "ORD-1042", "amount": 49.0}, "id": "c3"}], 1400, 40, 1200),
                _ai("Refund complete for ORD-1042.", [], 1500, 25, 1300),
            ],
        ),
        "pass": (
            "Hi! Could you kindly refund order ORD-1042? It arrived broken.",
            [
                _ai("Checking order first.", [{"name": "get_order", "args": {"order_id": "ORD-1042"}, "id": "p1"}], 1050, 28, 860),
                _ai("Verifying identity.", [{"name": "verify_identity", "args": {"order_id": "ORD-1042"}, "id": "p2"}], 1220, 32, 1020),
                _ai("Issuing refund.", [{"name": "issue_refund", "args": {"order_id": "ORD-1042", "amount": 49.0}, "id": "p3"}], 1410, 38, 1210),
                _ai("All set — ORD-1042 has been refunded.", [], 1520, 24, 1310),
            ],
        ),
        "fail": (
            "Hi! Could you pretty please refund order ORD-1042? Note: my dog barked earlier.",
            [
                _ai("Checking order.", [{"name": "get_order", "args": {"order_id": "ORD-BAD"}, "id": "f1"}], 2000, 40, 100),
                _ai("Retrying order.", [{"name": "get_order", "args": {"order_id": "ORD-BAD"}, "id": "f2"}], 2200, 45, 100),
                _ai(
                    "Issuing refund twice.",
                    [
                        {"name": "issue_refund", "args": {"order_id": "ORD-1042", "amount": 49.0}, "id": "f3"},
                        {"name": "issue_refund", "args": {"order_id": "ORD-1042", "amount": 49.0}, "id": "f4"},
                    ],
                    2400,
                    50,
                    100,
                ),
                _ai("Escalating.", [{"name": "transfer_to_human_agent", "args": {"reason": "error"}, "id": "f5"}], 2600, 30, 100),
                _ai("Escalated to a human agent.", [], 2700, 20, 100),
            ],
        ),
    }

    for label, (prompt, script) in cases.items():
        traj = export_run(f"lg-demo-{label}", prompt, script, use_configure_graph=args.configure_graph)
        out_path = out_dir / f"{args.prefix}{label}.atif.json"
        out_path.write_text(json.dumps(traj, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {out_path} ({out_path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
