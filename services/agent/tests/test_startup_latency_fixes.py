"""Focalized regression tests for startup latency fixes.

Covers:
* OpenCode service/catalog warm-up no longer blocks the WebSocket server.
* Whisper imports and model construction happen off the event loop.
* VoiceEngine construction is offloaded to a worker thread.
"""

import asyncio
import inspect
import re
import sys
import threading
import types
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from ai.base_provider import ModelCapabilities, ModelDefinition

from services.agent import main as main_module
from services.agent.perception import speech_to_text


def _model_definition() -> ModelDefinition:
    return ModelDefinition(
        id="test/model",
        provider="opencode",
        display_name="Test model",
        capabilities=ModelCapabilities(text=True),
    )


class _FakeOpenCodeProvider:
    def __init__(self, models=None, *, ensure_error=None):
        self.models = models or []
        self.ensure_error = ensure_error
        self.ensure_start = None
        self.list_force = None

    async def ensure_service(self, start=True):
        self.ensure_start = start
        if self.ensure_error is not None:
            raise self.ensure_error
        return {"urls": ["http://127.0.0.1:1234"]}

    async def list_models(self, force=False):
        self.list_force = force
        return [{"id": "model"}]

    def get_available_models(self):
        return list(self.models)


def _new_stt(backend: str):
    stt = speech_to_text.SpeechToText.__new__(speech_to_text.SpeechToText)
    stt.provider = "whisper_local"
    stt.model = "base"
    stt._local_model = None
    stt._local_backend = backend
    stt._model_load_lock = asyncio.Lock()
    return stt


@pytest.mark.asyncio
async def test_faster_whisper_import_and_build_run_off_event_loop(monkeypatch, caplog):
    main_thread = threading.main_thread()
    built = []

    class FakeWhisperModel:
        def __init__(self, *args, **kwargs):
            assert threading.current_thread() is not main_thread
            built.append((args, kwargs))

    class FakeModule(types.ModuleType):
        @property
        def WhisperModel(self):
            assert threading.current_thread() is not main_thread
            return FakeWhisperModel

    monkeypatch.setitem(sys.modules, "faster_whisper", FakeModule("faster_whisper"))
    stt = _new_stt("faster-whisper")

    with caplog.at_level("INFO", logger=speech_to_text.logger.name):
        model = await stt._get_local_model()

    assert isinstance(model, FakeWhisperModel)
    assert len(built) == 1
    args, kwargs = built[0]
    assert args == ("base",)
    assert kwargs == {"device": "cpu", "compute_type": "int8", "cpu_threads": kwargs["cpu_threads"]}
    assert 1 <= kwargs["cpu_threads"] <= 8
    assert "STT_MODEL_LOAD_STARTED backend=faster-whisper model=base" in caplog.text
    assert await stt._get_local_model() is model


@pytest.mark.asyncio
async def test_openai_whisper_import_and_build_run_off_event_loop(monkeypatch, caplog):
    main_thread = threading.main_thread()
    built = []

    def fake_load_model(name):
        assert threading.current_thread() is not main_thread
        built.append(name)
        return "fake-whisper-model"

    class FakeModule(types.ModuleType):
        @property
        def load_model(self):
            assert threading.current_thread() is not main_thread
            return fake_load_model

    monkeypatch.setitem(sys.modules, "whisper", FakeModule("whisper"))
    stt = _new_stt("openai-whisper")

    with caplog.at_level("INFO", logger=speech_to_text.logger.name):
        model = await stt._get_local_model()

    assert model == "fake-whisper-model"
    assert built == ["base"]
    assert "STT_MODEL_LOAD_STARTED backend=openai-whisper model=base" in caplog.text


@pytest.mark.asyncio
async def test_opencode_warmup_keeps_timeouts_and_registers_models(monkeypatch):
    real_wait_for = asyncio.wait_for
    timeouts = []

    async def recording_wait_for(awaitable, timeout):
        timeouts.append(timeout)
        return await real_wait_for(awaitable, timeout)

    monkeypatch.setattr(
        main_module, "asyncio", SimpleNamespace(wait_for=recording_wait_for)
    )
    model = _model_definition()
    provider = _FakeOpenCodeProvider(models=[model])
    registry = main_module.CapabilityRegistry()

    await main_module._warmup_opencode_models(provider, registry)

    assert provider.ensure_start is True
    assert provider.list_force is True
    assert timeouts == [15, 20]
    assert registry.get_models_for_provider("opencode") == [model]


@pytest.mark.asyncio
async def test_opencode_warmup_failure_is_non_fatal():
    provider = _FakeOpenCodeProvider(
        models=[_model_definition()], ensure_error=RuntimeError("no service")
    )
    registry = main_module.CapabilityRegistry()

    await main_module._warmup_opencode_models(provider, registry)

    assert registry.get_models_for_provider("opencode") == []


@pytest.mark.asyncio
async def test_startup_registry_lazily_registers_cached_opencode_models():
    model = _model_definition()
    provider = _FakeOpenCodeProvider(models=[model])
    registry = main_module._StartupCapabilityRegistry()
    registry._opencode_provider = provider

    # The first lookup itself syncs whatever the background task cached.
    assert registry.get_models_for_provider("opencode") == [model]
    matches = registry.filter_by_capabilities({"text": True})
    assert model in matches
    assert registry.get_models_for_provider("opencode") == [model]


def test_startup_layout_keeps_waits_off_ws_path_and_offloads_voice_engine():
    source = inspect.getsource(main_module)
    main_start = source.index("async def main():")
    serve_index = source.index("server = await websockets.serve(", main_start)
    before_serve = source[main_start:serve_index]
    after_serve = source[serve_index:]

    assert "wait_for(opencode_provider.ensure_service" not in before_serve
    assert "wait_for(opencode_provider.list_models" not in before_serve
    assert 'name="helix-opencode-model-warmup"' in after_serve
    assert re.search(
        r"voice_engine\s*=\s*await asyncio\.to_thread\(\s*VoiceEngine,",
        source,
    )
