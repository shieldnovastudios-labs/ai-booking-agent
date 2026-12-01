from types import SimpleNamespace
from unittest.mock import MagicMock

from agent import AgentReply
from telegram_bot import GREETING, TelegramBot, conversation_id, parse_update, split_message


def msg(text="Hi", chat_type="private", chat_id=42, is_bot=False, update_id=1):
    return {"update_id": update_id, "message": {"text": text, "chat": {"id": chat_id, "type": chat_type},
                                                "from": {"id": chat_id, "is_bot": is_bot}}}


def test_parse_update_accepts_private_text_only():
    assert parse_update(msg("  ¿Precio?  ")) == (42, "¿Precio?")
    assert parse_update(msg(chat_type="group")) is None
    assert parse_update(msg(is_bot=True)) is None
    assert parse_update({"update_id": 1, "message": {"chat": {"id": 42, "type": "private"}, "photo": []}}) is None
    assert parse_update({"update_id": 1, "edited_message": {}}) is None
    assert len(parse_update(msg("x" * 5000))[1]) == 1000


def test_conversation_id_and_split():
    assert conversation_id(42) == "tg-42"
    assert split_message("a" * 5000) == ["a" * 4096, "a" * 904]


class FakeHttp:
    def __init__(self, updates):
        self.updates = updates
        self.posts = []

    def post(self, url, json):
        self.posts.append((url, json))
        result = self.updates if url.endswith("/getUpdates") else {"message_id": 1}
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"ok": True, "result": result})


def test_poll_once_routes_messages_to_agent_and_replies():
    agent = MagicMock()
    agent.reply.return_value = AgentReply("Hola, ¿en qué puedo ayudar?")
    http = FakeHttp([msg("Hola", update_id=7), msg("/start", chat_id=43, update_id=8), msg(chat_type="group", update_id=9)])
    bot = TelegramBot(agent, "TEST", http=http)

    assert bot.poll_once() == 3
    assert bot.offset == 10
    agent.reply.assert_called_once_with("tg-42", "Hola", channel="telegram")
    sends = [p for u, p in http.posts if u.endswith("/sendMessage")]
    assert sends == [{"chat_id": 42, "text": "Hola, ¿en qué puedo ayudar?"}, {"chat_id": 43, "text": GREETING}]
    get = [p for u, p in http.posts if u.endswith("/getUpdates")][0]
    assert get["offset"] == 0 and get["allowed_updates"] == ["message"]


def test_agent_error_sends_apology_instead_of_crashing():
    agent = MagicMock()
    agent.reply.side_effect = RuntimeError("no key")
    http = FakeHttp([])
    bot = TelegramBot(agent, "TEST", http=http)
    assert "unavailable" in bot.handle_update(msg("hi"))
