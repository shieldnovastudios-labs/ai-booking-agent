from fastapi.testclient import TestClient

from agent import AgentReply
from app import RateLimiter, create_app
from handoffs import HandoffStore


class StubAgent:
    def __init__(self, handoffs):
        self.handoffs = handoffs
        self.calls = []

    def reply(self, conversation_id, text, channel="web"):
        self.calls.append((conversation_id, text, channel))
        return AgentReply("We are open Monday to Saturday.", [{"type": "availability", "service": "x", "slots": 2}])


def make(tmp_path, limit=10):
    agent = StubAgent(HandoffStore(tmp_path / "h.jsonl"))
    return TestClient(create_app(agent=agent, limiter=RateLimiter(limit))), agent


def test_chat_creates_and_reuses_conversation_id(tmp_path):
    client, agent = make(tmp_path)
    first = client.post("/chat", json={"message": "Hours?"}).json()
    assert first["reply"].startswith("We are open") and len(first["conversation_id"]) == 32
    client.post("/chat", json={"conversation_id": first["conversation_id"], "message": "And Sunday?"})
    assert agent.calls[1][0] == first["conversation_id"] and agent.calls[1][2] == "web"


def test_invalid_input_is_rejected(tmp_path):
    client, agent = make(tmp_path)
    assert client.post("/chat", json={"message": "x" * 1001}).status_code == 422
    assert client.post("/chat", json={"message": "   "}).status_code == 422
    assert client.post("/chat", json={"message": "hi", "conversation_id": "../../etc"}).status_code == 422
    assert agent.calls == []


def test_rate_limit(tmp_path):
    client, _ = make(tmp_path, limit=2)
    codes = [client.post("/chat", json={"message": "hi"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_admin_page_lists_handoffs_with_html_escaped(tmp_path):
    client, agent = make(tmp_path)
    agent.handoffs.record("conv1", "web", "<script>alert(1)</script>", "needs a quote", "555-010-1111")
    page = client.get("/admin/handoffs").text
    assert "&lt;script&gt;" in page and "<script>alert" not in page
    assert client.get("/admin/handoffs.json").json()["handoffs"][0]["customer_contact"] == "555-010-1111"


def test_widget_and_demo_data_are_served(tmp_path):
    client, _ = make(tmp_path)
    assert 'id="cw-panel"' in client.get("/").text
    assert client.get("/static/demo-conversation.json").json()["scenes"]
