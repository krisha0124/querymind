from types import SimpleNamespace

import pytest
from google.genai import errors

from app.llm import GeminiSQLGenerator, LLMError


def _response(text, finish_reason="STOP", block_reason=None):
    return SimpleNamespace(
        text=text,
        candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name=finish_reason))],
        prompt_feedback=SimpleNamespace(block_reason=block_reason) if block_reason else None,
    )


class FakeChat:
    def __init__(self, responses):
        self.responses = list(responses)
        self.sent: list[str] = []

    def send_message(self, message):
        self.sent.append(message)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class FakeClient:
    def __init__(self, responses):
        self.chat = FakeChat(responses)
        self.created: list[dict] = []
        self.chats = SimpleNamespace(create=self._create)

    def _create(self, model, config):
        self.created.append({"model": model, "config": config})
        return self.chat


def test_chat_is_grounded_in_schema_and_retry_continues_same_chat():
    client = FakeClient([
        _response("```sql\nSELECT bogus FROM orders\n```"),
        _response("```sql\nSELECT COUNT(*) FROM orders\n```"),
    ])
    session = GeminiSQLGenerator(model="gemini-test", client=client).session("TABLE orders (id integer)")

    assert session.first("How many orders?").sql == "SELECT bogus FROM orders"
    created = client.created[0]
    assert created["model"] == "gemini-test"
    assert "TABLE orders (id integer)" in created["config"].system_instruction
    assert created["config"].temperature == 0
    assert "<question>" in client.chat.sent[0]

    assert session.retry("column check failed: bogus").sql == "SELECT COUNT(*) FROM orders"
    assert len(client.created) == 1  # same chat, so the model sees its earlier attempt
    assert "bogus" in client.chat.sent[1]


def test_safety_block_is_a_refusal():
    client = FakeClient([_response(None, finish_reason="SAFETY")])
    g = GeminiSQLGenerator(model="m", client=client).session("s").first("q")
    assert g.refused and "SAFETY" in g.reason


def test_prompt_block_is_a_refusal():
    client = FakeClient([_response(None, block_reason=SimpleNamespace(name="PROHIBITED_CONTENT"))])
    g = GeminiSQLGenerator(model="m", client=client).session("s").first("q")
    assert g.refused and "PROHIBITED_CONTENT" in g.reason


def test_cannot_answer_is_a_refusal():
    client = FakeClient([_response("CANNOT_ANSWER: no weather data in schema")])
    g = GeminiSQLGenerator(model="m", client=client).session("s").first("q")
    assert g.refused and "weather" in g.reason


def test_missing_key_maps_to_503():
    with pytest.raises(LLMError) as exc:
        GeminiSQLGenerator(model="m", api_key=None).session("s")
    assert exc.value.status == 503


@pytest.mark.parametrize("code,status", [(401, 503), (403, 503), (429, 503), (404, 503), (400, 502)])
def test_client_errors_are_mapped(code, status):
    err = errors.ClientError(code, {"error": {"code": code, "message": "x", "status": "X"}})
    client = FakeClient([err])
    with pytest.raises(LLMError) as exc:
        GeminiSQLGenerator(model="m", client=client).session("s").first("q")
    assert exc.value.status == status


def test_server_error_maps_to_502():
    err = errors.ServerError(503, {"error": {"code": 503, "message": "busy", "status": "UNAVAILABLE"}})
    client = FakeClient([err])
    with pytest.raises(LLMError) as exc:
        GeminiSQLGenerator(model="m", client=client).session("s").first("q")
    assert exc.value.status == 502
