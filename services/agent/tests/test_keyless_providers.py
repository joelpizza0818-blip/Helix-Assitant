"""Tests for keyless provider authentication and session handling.

These tests cover the behaviours that caused the original bugs:
* GitHub device flow must honour ``interval``/``slow_down`` (no infinite polling).
* Copilot requests must be form-encoded.
* The Copilot model catalog must come from the API, not hardcoded ids.
* Codex ChatGPT sessions use the responses backend with SSE parsing.
* OpenCode is reached through its native API, not a fake OpenAI endpoint.
"""

import sys
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from services.agent.ai.base_provider import ChatMessage, ChatResponse, Usage
from services.agent.ai.keyless_auth import KeylessAuthManager
from services.agent.ai.keyless_providers import (
    ClaudeCodeProvider,
    CodexProvider,
    CopilotProvider,
    OpenCodeProvider,
)
from services.agent.ai.key_manager import KeyManager
from services.agent.ai.openai_provider import OpenAIProvider
from services.agent.ai.provider_registry import ProviderRegistry


def _response(payload, status_code=200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    return resp


@pytest.fixture
def temp_auth_manager(tmp_path):
    return KeylessAuthManager(storage_dir=tmp_path, use_keyring=False)


# ─────────────────────────────────────────────────────────────────────────────
# Credential persistence
# ─────────────────────────────────────────────────────────────────────────────

def test_keyless_auth_manager_storage(temp_auth_manager):
    assert temp_auth_manager.get_saved_copilot_token() is None

    temp_auth_manager.save_copilot_token("test-github-token-12345")
    assert temp_auth_manager.get_saved_copilot_token() == "test-github-token-12345"
    assert temp_auth_manager.get_saved_github_token() == "test-github-token-12345"

    temp_auth_manager.save_codex_token("test-codex-token-67890")
    assert temp_auth_manager.get_saved_codex_token() == "test-codex-token-67890"

    temp_auth_manager.clear_copilot_auth()
    assert temp_auth_manager.get_saved_copilot_token() is None

    temp_auth_manager.clear_codex_auth()
    assert temp_auth_manager.get_saved_codex_token() is None


def test_openai_tool_conversion_omits_empty_names():
    converted = OpenAIProvider._convert_tools([
        {"name": "", "description": "bad", "parameters": {}},
        {"name": "shell", "description": "ok", "parameters": {}},
    ])
    assert [item["function"]["name"] for item in converted] == ["shell"]


def test_codex_responses_tool_conversion_omits_empty_names():
    converted = CodexProvider._responses_tools([
        {"name": "", "description": "bad", "parameters": {}},
        {"name": "shell", "description": "ok", "parameters": {}},
    ])
    assert [item["name"] for item in converted] == ["shell"]


# ─────────────────────────────────────────────────────────────────────────────
# GitHub Copilot device flow
# ─────────────────────────────────────────────────────────────────────────────

_DEVICE_PAYLOAD = {
    "device_code": "dev-code-123",
    "user_code": "ABCD-1234",
    "verification_uri": "https://github.com/login/device",
    "expires_in": 900,
    "interval": 5,
}


@pytest.mark.asyncio
async def test_copilot_device_flow_is_form_encoded(temp_auth_manager):
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = _response(_DEVICE_PAYLOAD)
        result = await temp_auth_manager.start_copilot_device_flow()

    assert result["user_code"] == "ABCD-1234"
    assert result["verification_uri"] == "https://github.com/login/device"
    assert result["verification_uri_complete"].endswith("user_code=ABCD-1234")
    assert result["interval"] >= 5

    kwargs = mock_post.call_args.kwargs
    assert "data" in kwargs, "GitHub requires form-encoded parameters"
    assert kwargs["data"]["client_id"]
    assert "json" not in kwargs


@pytest.mark.asyncio
async def test_copilot_poll_pending_then_authorized(temp_auth_manager):
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = _response(_DEVICE_PAYLOAD)
        flow = await temp_auth_manager.start_copilot_device_flow()
        state = temp_auth_manager._copilot_flows[flow["device_code"]]

        # Pending: allow the poll immediately.
        state.next_poll_at = 0
        mock_post.return_value = _response({"error": "authorization_pending"})
        pending = await temp_auth_manager.poll_copilot_device_flow(flow["device_code"])
        assert pending["status"] == "pending"
        assert pending["retry_after"] >= 5

        # Authorized.
        state.next_poll_at = 0
        mock_post.return_value = _response({"access_token": "gho_test123456"})
        with patch.object(
            temp_auth_manager, "get_copilot_session_token", new_callable=AsyncMock
        ) as session, patch.object(
            temp_auth_manager, "get_copilot_account_info", new_callable=AsyncMock
        ) as account:
            session.return_value = "session-token-abc"
            account.return_value = {"login": "tester"}
            result = await temp_auth_manager.poll_copilot_device_flow(flow["device_code"])

    assert result["status"] == "authorized"
    assert result["has_copilot"] is True
    assert temp_auth_manager.get_saved_copilot_token() == "gho_test123456"


@pytest.mark.asyncio
async def test_copilot_slow_down_increases_interval_permanently(temp_auth_manager):
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = _response(_DEVICE_PAYLOAD)
        flow = await temp_auth_manager.start_copilot_device_flow()
        state = temp_auth_manager._copilot_flows[flow["device_code"]]

        state.next_poll_at = 0
        mock_post.return_value = _response({"error": "slow_down"})
        result = await temp_auth_manager.poll_copilot_device_flow(flow["device_code"])

        assert result["status"] == "slow_down"
        assert result["retry_after"] >= 10
        assert state.interval >= 10

        # The new interval is enforced: an immediate poll must not hit GitHub.
        calls_before = mock_post.call_count
        again = await temp_auth_manager.poll_copilot_device_flow(flow["device_code"])
        assert again["status"] == "wait"
        assert mock_post.call_count == calls_before


@pytest.mark.asyncio
async def test_copilot_poll_unknown_flow_is_reported(temp_auth_manager):
    result = await temp_auth_manager.poll_copilot_device_flow("does-not-exist")
    assert result["status"] == "unknown_flow"
    assert "código nuevo" in result["message"].lower() or "nuevo" in result["message"].lower()


@pytest.mark.asyncio
async def test_copilot_catalog_maps_and_filters_models(temp_auth_manager):
    payload = {
        "data": [
            {
                "id": "gpt-4o",
                "name": "GPT-4o",
                "vendor": "OpenAI",
                "capabilities": {
                    "type": "chat",
                    "supports": {"tool_calls": True, "vision": True, "streaming": True},
                    "limits": {"max_context_window_tokens": 128000},
                },
            },
            {
                "id": "responses-only",
                "name": "Responses only",
                "vendor": "OpenAI",
                "capabilities": {"type": "chat"},
                "supported_endpoints": ["/responses"],
            },
            {
                "id": "disabled-model",
                "name": "Disabled",
                "capabilities": {"type": "chat"},
                "policy": {"state": "disabled"},
            },
            {
                "id": "embed-model",
                "name": "Embed",
                "capabilities": {"type": "embedding"},
            },
        ]
    }

    with patch.object(
        temp_auth_manager, "get_copilot_session_token", new_callable=AsyncMock
    ) as token, patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
        token.return_value = "token"
        mock_get.return_value = _response(payload)
        models = await temp_auth_manager.get_copilot_models(force=True)

    ids = [m["id"] for m in models]
    assert ids == ["gpt-4o"]
    assert models[0]["tools"] is True
    assert models[0]["context"] == 128000


# ─────────────────────────────────────────────────────────────────────────────
# Copilot provider
# ─────────────────────────────────────────────────────────────────────────────

def test_copilot_provider_uses_real_catalog(temp_auth_manager):
    provider = CopilotProvider(temp_auth_manager)
    assert provider.provider_id == "copilot"
    assert provider.no_key_required is True

    ids = [m.id for m in provider.get_available_models()]
    assert ids[0] == "copilot-auto"
    assert "gpt-4o" in ids
    # Ids that do not exist on the Copilot API must not be advertised.
    for fake in ("claude-sonnet-4.6", "gpt-5.3-codex", "grok-4.6", "mai-code"):
        assert fake not in ids


def test_copilot_provider_reads_cached_catalog(temp_auth_manager):
    temp_auth_manager._copilot_models_cache = [
        {"id": "claude-haiku-4.5", "name": "Claude Haiku 4.5", "vendor": "Anthropic", "context": 200000},
        {"id": "kimi-k3", "name": "Kimi K3", "vendor": "Moonshot AI", "context": 128000},
    ]
    provider = CopilotProvider(temp_auth_manager)
    ids = [m.id for m in provider.get_available_models()]
    assert "claude-haiku-4.5" in ids
    assert "kimi-k3" in ids


@pytest.mark.asyncio
async def test_copilot_chat_falls_back_when_model_not_supported(temp_auth_manager):
    provider = CopilotProvider(temp_auth_manager)
    with patch.object(provider, "_get_session_token", new_callable=AsyncMock) as token, patch.object(
        OpenAIProvider, "chat", new_callable=AsyncMock
    ) as base_chat:
        token.return_value = "session-token"
        base_chat.side_effect = [
            Exception("model_not_supported"),
            ChatResponse(
                content="ok",
                model="gpt-4o",
                provider="copilot",
                usage=Usage(1, 1, 2),
                finish_reason="stop",
            ),
        ]

        response = await provider.chat(
            [ChatMessage(role="user", content="hola")], "gpt-5.6-luna"
        )

    assert response.model == "gpt-4o"
    assert base_chat.await_count == 2
    assert "gpt-5.6-luna" in provider._unsupported_models


# ─────────────────────────────────────────────────────────────────────────────
# OpenCode provider
# ─────────────────────────────────────────────────────────────────────────────

def test_opencode_provider_metadata_and_model_split():
    provider = OpenCodeProvider()
    assert provider.provider_id == "opencode"
    assert provider.no_key_required is True
    assert provider.supports_tool_calling is False
    assert "4096" in provider.base_url
    # No fake models are advertised before the service reports its catalog.
    assert provider.get_available_models() == []

    assert provider._split_model("google/gemini-2.5-flash") == {
        "id": "gemini-2.5-flash",
        "providerID": "google",
    }
    assert provider._split_model("plain-model") == {
        "id": "plain-model",
        "providerID": "opencode",
    }


def test_opencode_flatten_messages():
    provider = OpenCodeProvider()
    text = provider._flatten(
        [
            ChatMessage(role="system", content="sé breve"),
            ChatMessage(role="user", content="hola"),
            ChatMessage(role="assistant", content="hey"),
        ]
    )
    assert "sé breve" in text
    assert "hola" in text
    assert "Asistente" in text


def test_opencode_error_mapping():
    provider = OpenCodeProvider()

    rate = provider._error_from_payload(
        {"_tag": "ProviderRequestError", "reason": "rate_limit", "retryAfterMs": 5000}
    )
    assert rate.code == "RATE_LIMIT"
    assert rate.retryable is True
    assert "5s" in rate.message

    auth = provider._error_from_payload({"_tag": "UnauthorizedError"})
    assert auth.code == "AUTH_ERROR"

    missing = provider._error_from_payload({"_tag": "ModelNotFoundError", "message": "nope"})
    assert missing.code == "INVALID_REQUEST"


@pytest.mark.asyncio
async def test_opencode_chat_uses_native_api_payload():
    provider = OpenCodeProvider()
    payload = {"data": {"text": "respuesta", "tokens": {"input": 4, "output": 2}}}

    with patch.object(provider, "ensure_service", new_callable=AsyncMock) as ensure, patch.object(
        provider, "_api", new_callable=AsyncMock
    ) as api:
        ensure.return_value = {"urls": ["http://127.0.0.1:28894"]}
        api.side_effect = [
            {"data": {"id": "ses_test"}},
            payload,
        ]
        response = await provider.chat(
            [ChatMessage(role="user", content="hola")], "google/gemini-2.5-flash"
        )

    assert response.content == "respuesta"
    assert response.usage.total_tokens == 6
    first_method, first_path, first_body = api.call_args_list[0].args
    assert (first_method, first_path) == ("POST", "/api/session")
    assert first_body["model"] == {"id": "gemini-2.5-flash", "providerID": "google"}
    second_method, second_path, second_body = api.call_args_list[1].args
    assert (second_method, second_path) == ("POST", "/api/session/ses_test/generate")
    assert second_body["prompt"] == "hola"


@pytest.mark.asyncio
async def test_opencode_tool_call_is_explicitly_unsupported():
    provider = OpenCodeProvider()
    with pytest.raises(Exception) as excinfo:
        await provider.tool_call([ChatMessage(role="user", content="x")], [], "google/gemini-2.5-flash")
    assert getattr(excinfo.value, "code", "") == "UNSUPPORTED"


_AGENT_MESSAGES = [
    {"type": "user", "text": "lista los archivos"},
    {
        "type": "assistant",
        "content": [
            {"type": "reasoning", "text": "usaré la shell"},
            {
                "type": "tool",
                "name": "shell",
                "state": {
                    "status": "completed",
                    "input": {"command": "dir"},
                    "content": [{"type": "text", "text": "a.txt\nb.txt"}],
                },
            },
        ],
        "tokens": {"input": 10, "output": 5, "reasoning": 2},
    },
    {
        "type": "assistant",
        "content": [{"type": "text", "text": "Hay 2 archivos."}],
        "tokens": {"input": 8, "output": 4, "reasoning": 0},
    },
    {"type": "idle", "outcome": "succeeded"},
]


def test_opencode_extract_agent_turn_collects_text_tools_and_usage():
    turn = OpenCodeProvider.extract_agent_turn(_AGENT_MESSAGES)

    assert turn["text"] == "Hay 2 archivos."
    assert turn["outcome"] == "succeeded"
    assert turn["error"] is None
    assert turn["usage"] == {"input": 18, "output": 9, "reasoning": 2}
    assert [call["name"] for call in turn["tool_calls"]] == ["shell"]
    assert turn["tool_calls"][0]["input"] == {"command": "dir"}
    assert "a.txt" in turn["tool_calls"][0]["output"]


@pytest.mark.asyncio
async def test_opencode_run_agent_uses_prompt_and_wait_endpoints():
    provider = OpenCodeProvider()

    with patch.object(provider, "ensure_service", new_callable=AsyncMock) as ensure, patch.object(
        provider, "_api", new_callable=AsyncMock
    ) as api:
        ensure.return_value = {"urls": ["http://127.0.0.1:28894"]}
        api.side_effect = [
            {"data": {"id": "ses_agent"}},          # create session
            {},                                      # switch agent (204)
            {"data": {"id": "msg_1"}},               # prompt admitted
            {},                                      # wait (204)
            {"data": _AGENT_MESSAGES},               # history
            {},                                      # delete session (204)
        ]

        result = await provider.run_agent(
            "lista los archivos", "opencode/beam-free", agent="build"
        )

    assert result["ok"] is True
    assert result["text"] == "Hay 2 archivos."
    assert result["steps"] == 1
    assert result["agent"] == "build"
    assert result["usage"]["total"] == 27

    calls = [(call.args[0], call.args[1]) for call in api.call_args_list]
    assert calls[0] == ("POST", "/api/session")
    assert calls[1] == ("POST", "/api/session/ses_agent/agent")
    assert calls[2] == ("POST", "/api/session/ses_agent/prompt")
    assert calls[3] == ("POST", "/api/experimental/session/ses_agent/wait")
    assert calls[4][0] == "GET"
    assert calls[4][1].startswith("/api/session/ses_agent/message")
    assert calls[5] == ("DELETE", "/api/session/ses_agent")

    prompt_body = api.call_args_list[2].args[2]
    assert prompt_body == {"text": "lista los archivos"}


@pytest.mark.asyncio
async def test_opencode_run_agent_reports_failed_outcome_and_cleans_up():
    provider = OpenCodeProvider()
    failed_history = [
        {"type": "idle", "outcome": "failed", "error": {"type": "ProviderError", "message": "rate limit"}}
    ]

    with patch.object(provider, "ensure_service", new_callable=AsyncMock) as ensure, patch.object(
        provider, "_api", new_callable=AsyncMock
    ) as api:
        ensure.return_value = {"urls": ["http://127.0.0.1:28894"]}
        api.side_effect = [
            {"data": {"id": "ses_fail"}},
            {"data": {"id": "msg_1"}},
            {},
            {"data": failed_history},
            {},
        ]

        with pytest.raises(Exception) as excinfo:
            await provider.run_agent("tarea", "opencode/beam-free")

    assert getattr(excinfo.value, "code", "") == "RATE_LIMIT"
    assert ("DELETE", "/api/session/ses_fail") in [
        (call.args[0], call.args[1]) for call in api.call_args_list
    ]


@pytest.mark.asyncio
async def test_opencode_delegate_tool_runs_agent_and_returns_trace():
    from services.agent.ai.base_provider import ModelCapabilities, ModelDefinition
    from services.agent.tools.opencode_delegate_tool import OpenCodeDelegateTool

    class FakeProvider:
        def get_available_models(self):
            return [
                ModelDefinition(
                    id="opencode/beam-free",
                    provider="opencode",
                    display_name="Beam",
                    capabilities=ModelCapabilities(text=True),
                )
            ]

        async def run_agent(self, prompt, model, **kwargs):
            assert prompt == "cuenta los archivos"
            assert model == "opencode/beam-free"
            assert kwargs["agent"] == "build"
            return {
                "ok": True,
                "text": "42",
                "model": model,
                "agent": "build",
                "tool_calls": [{"name": "shell", "status": "completed", "input": {}, "output": ""}],
                "steps": 1,
                "usage": {"input": 1, "output": 1, "total": 2},
            }

    tool = OpenCodeDelegateTool(FakeProvider())
    result = await tool.execute({"task": "cuenta los archivos", "agent": "build"})

    assert result.success is True
    assert result.output["result"] == "42"
    assert result.output["provider"] == "opencode"
    assert result.output["steps"] == 1
    assert "session_id" not in result.output


def test_opencode_delegate_tool_validation():
    from services.agent.tools.opencode_delegate_tool import OpenCodeDelegateTool

    tool = OpenCodeDelegateTool()
    assert tool.name == "opencode_delegate"
    assert tool.validate_params({"task": "haz algo"}) is True
    assert tool.validate_params({"task": "   "}) is False
    assert tool.validate_params({"task": "x", "agent": "unknown"}) is False
    assert tool.validate_params({"task": "x", "timeout": 5}) is False
    assert tool.validate_params({"task": "x", "keep_session": "yes"}) is False



# ─────────────────────────────────────────────────────────────────────────────
# Claude Code provider
# ─────────────────────────────────────────────────────────────────────────────

def test_claude_code_provider_metadata():
    provider = ClaudeCodeProvider()
    assert provider.provider_id == "claude_code"
    assert provider.no_key_required is True
    assert "3100" in provider.base_url
    ids = [m.id for m in provider.get_available_models()]
    assert "claude-3-7-sonnet-20250219" in ids
    assert "claude-3-5-sonnet-20241022" in ids


@pytest.mark.asyncio
async def test_claude_code_status_is_honest_without_bridge():
    provider = ClaudeCodeProvider()
    with patch.object(provider, "is_available", new_callable=AsyncMock) as available, patch.object(
        ClaudeCodeProvider, "_credentials_present", return_value=False
    ):
        available.return_value = False
        status = await provider.status()

    assert status["running"] is False
    assert status["state"] in {"unsupported", "disconnected"}


# ─────────────────────────────────────────────────────────────────────────────
# Codex provider
# ─────────────────────────────────────────────────────────────────────────────

def test_codex_provider_metadata_uses_cache_or_fallback():
    provider = CodexProvider()
    assert provider.provider_id == "openai_codex"
    ids = [m.id for m in provider.get_available_models()]
    # Without an auth manager the provider uses the documented fallback slugs.
    assert "gpt-4o" in ids
    assert "o3" not in ids


def test_codex_http_error_mapping():
    provider = CodexProvider()
    assert provider._codex_http_error(401, "{}", "m").code == "AUTH_ERROR"
    assert provider._codex_http_error(403, "{}", "m").code == "AUTH_ERROR"
    rate = provider._codex_http_error(429, "{}", "m")
    assert rate.code == "RATE_LIMIT" and rate.retryable
    model = provider._codex_http_error(400, '{"detail":"model not supported"}', "gpt-x")
    assert model.code == "INVALID_REQUEST"
    server = provider._codex_http_error(503, "{}", "m")
    assert server.code == "TEMPORARY_PROVIDER_ERROR"


def test_codex_responses_input_separates_instructions():
    provider = CodexProvider()
    instructions, items = provider._responses_input(
        [
            ChatMessage(role="system", content="eres útil"),
            ChatMessage(role="user", content="hola"),
        ]
    )
    assert instructions == "eres útil"
    assert items[0]["role"] == "user"
    assert items[0]["content"][0]["text"] == "hola"


class _FakeStreamResponse:
    def __init__(self, status_code, lines, body=b""):
        self.status_code = status_code
        self._lines = lines
        self._body = body

    async def aread(self):
        return self._body

    async def aiter_lines(self):
        for line in self._lines:
            yield line

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class _FakeClient:
    def __init__(self, response):
        self._response = response
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def stream(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self._response


@pytest.mark.asyncio
async def test_codex_sse_parsing(monkeypatch):
    provider = CodexProvider()
    lines = [
        'data: {"type":"response.output_text.delta","delta":"Hola "}',
        'data: {"type":"response.output_text.delta","delta":"mundo"}',
        'data: {"type":"response.output_item.done","item":{"type":"function_call","call_id":"call-1","name":"buscar","arguments":"{\\"q\\":\\"x\\"}"}}',
        'data: {"type":"response.completed","response":{"usage":{"input_tokens":3,"output_tokens":2,"total_tokens":5}}}',
        "data: [DONE]",
    ]
    fake = _FakeClient(_FakeStreamResponse(200, lines))
    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **k: fake)

    with patch.object(provider, "_require", new_callable=AsyncMock) as require:
        require.return_value = ("chatgpt", "token")
        result = await provider._collect_responses(
            [ChatMessage(role="user", content="hola")], "gpt-4o"
        )

    assert result["text"] == "Hola mundo"
    assert result["tool_calls"][0]["name"] == "buscar"
    assert result["usage"].total_tokens == 5


def test_codex_reasoning_payload_normalizes_effort():
    provider = CodexProvider()
    assert provider._reasoning_payload({"reasoning_effort": "bajo"}) == {"effort": "low"}
    assert provider._reasoning_payload({"effort": "LOW"}) == {"effort": "low"}
    assert provider._reasoning_payload({}) is None
    assert provider._reasoning_payload(
        {"reasoning": {"effort": "low", "summary": "auto"}}
    ) == {"effort": "low", "summary": "auto"}


@pytest.mark.asyncio
async def test_codex_tool_call_sends_reasoning_effort(monkeypatch):
    provider = CodexProvider()
    lines = [
        'data: {"type":"response.output_item.done","item":{"type":"function_call","call_id":"call-1","name":"buscar","arguments":"{\\"q\\":\\"x\\"}"}}',
        'data: {"type":"response.completed","response":{"usage":{"input_tokens":3,"output_tokens":2,"total_tokens":5}}}',
        "data: [DONE]",
    ]
    fake = _FakeClient(_FakeStreamResponse(200, lines))
    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **k: fake)

    with patch.object(provider, "_require", new_callable=AsyncMock) as require:
        require.return_value = ("chatgpt", "token")
        result = await provider.tool_call(
            [ChatMessage(role="user", content="hola")],
            [{"name": "buscar", "description": "", "parameters": {"type": "object", "properties": {}}}],
            "gpt-5.6-luna",
            reasoning_effort="low",
        )

    body = fake.calls[0][1]["json"]
    assert body["reasoning"] == {"effort": "low"}
    assert result.tool_calls[0].name == "buscar"
    assert result.tool_calls[0].arguments == {"q": "x"}


# ─────────────────────────────────────────────────────────────────────────────
# Registry availability
# ─────────────────────────────────────────────────────────────────────────────

def test_provider_registry_keyless_availability(temp_auth_manager, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_CODEX_TOKEN", raising=False)

    key_manager = MagicMock(spec=KeyManager)
    key_manager.is_provider_configured.return_value = False

    registry = ProviderRegistry(key_manager)
    copilot = CopilotProvider(temp_auth_manager)
    opencode = OpenCodeProvider()
    claude_code = ClaudeCodeProvider()
    codex = CodexProvider()

    registry.register_provider(copilot)
    registry.register_provider(opencode)
    registry.register_provider(claude_code)
    registry.register_provider(codex)

    # Copilot is unavailable until a GitHub token exists.
    assert registry.is_provider_available("copilot") is False
    temp_auth_manager.save_copilot_token("test-token")
    assert registry.is_provider_available("copilot") is True

    # Local providers are only available once their service/bridge is reachable.
    assert registry.is_provider_available("opencode") is False
    opencode.available = True
    assert registry.is_provider_available("opencode") is True

    assert registry.is_provider_available("claude_code") is False
    claude_code.available = True
    assert registry.is_provider_available("claude_code") is True

    # Codex has no session in this environment.
    assert registry.is_provider_available("openai_codex") is False
