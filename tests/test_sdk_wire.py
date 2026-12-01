"""Runs the agent through the REAL anthropic SDK with a fake HTTP transport.

No network and no API key: httpx.MockTransport answers instead of Anthropic.
This checks that the request we build is accepted by the SDK, what JSON goes
over the wire, and that SDK response objects can be sent back as history.
"""

import json
from pathlib import Path

import anthropic
import httpx

from agent import BookingAgent, load_docs

DOCS = Path(__file__).resolve().parents[1] / "docs"


def api_message(content, stop_reason):
    return {
        "id": "msg_test", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
        "content": content, "stop_reason": stop_reason, "stop_sequence": None,
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }


def test_agent_round_trip_through_real_sdk(business, booking, handoffs, now):
    bodies, betas = [], []
    replies = [
        api_message([
            {"type": "thinking", "thinking": "", "signature": "sig-abc"},
            {"type": "tool_use", "id": "toolu_01", "name": "check_availability",
             "input": {"service": "handyman_hour", "date_from": "2026-12-02", "date_to": "2026-12-02"}},
        ], "tool_use"),
        api_message([{"type": "text", "text": "Wednesday at 8:00 AM is free.", "citations": None}], "end_turn"),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        betas.append(request.headers.get("anthropic-beta", ""))
        return httpx.Response(200, json=replies.pop(0))

    client = anthropic.Anthropic(api_key="test-key", http_client=httpx.Client(transport=httpx.MockTransport(handler)),
                                 max_retries=0)
    agent = BookingAgent(business, booking, handoffs, load_docs(DOCS), client=client, clock=lambda: now)
    assert agent.reply("conv-wire0001", "Anything Wednesday?").text == "Wednesday at 8:00 AM is free."

    first, second = bodies
    assert "server-side-fallback-2026-07-01" in betas[0]
    assert first["model"] == "claude-sonnet-5-5" and first["fallbacks"] == "default"
    assert first["cache_control"] == {"type": "ephemeral"} and first["tool_choice"] == {"type": "auto"}
    assert first["tools"][0]["strict"] is True
    # History sent back: the thinking block exactly as received, then our tool result.
    assistant = second["messages"][1]
    assert assistant["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig-abc"}
    result = second["messages"][2]["content"][0]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "toolu_01"
    assert json.loads(result["content"])["slots"][0]["start"] == "2026-12-02T08:00"
