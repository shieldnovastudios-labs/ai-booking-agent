import json

from handoffs import HandoffStore


def test_handoff_is_appended_to_jsonl(tmp_path):
    store = HandoffStore(tmp_path / "data" / "handoffs.jsonl")
    store.record("c1", "web", "quote request", "Fence repair price", "555-010-1111")
    store.record("c2", "telegram", "asks for a person", "Wants to talk to someone", "")
    lines = (tmp_path / "data" / "handoffs.jsonl").read_text().splitlines()
    assert [json.loads(l)["conversation_id"] for l in lines] == ["c1", "c2"]
    assert [h["conversation_id"] for h in store.list()] == ["c2", "c1"]  # newest first
    assert store.list()[1]["status"] == "open"


def test_webhook_receives_the_handoff(tmp_path):
    sent = []
    store = HandoffStore(tmp_path / "h.jsonl", "https://hooks.example.com/abc", post=lambda url, p: sent.append((url, p)))
    entry = store.record("c1", "web", "quote request", "Fence repair price", "555-010-1111")
    url, payload = sent[0]
    assert url == "https://hooks.example.com/abc"
    assert payload["id"] == entry["id"] and "quote request" in payload["text"]


def test_webhook_failure_does_not_lose_the_handoff(tmp_path):
    def fail(url, payload):
        raise ConnectionError("down")

    store = HandoffStore(tmp_path / "h.jsonl", "https://hooks.example.com/abc", post=fail)
    store.record("c1", "web", "r", "s")
    assert len(store.list()) == 1


def test_no_webhook_configured_means_no_post(tmp_path):
    called = []
    store = HandoffStore(tmp_path / "h.jsonl", "", post=lambda *a: called.append(a))
    store.record("c1", "web", "r", "s")
    assert called == []
