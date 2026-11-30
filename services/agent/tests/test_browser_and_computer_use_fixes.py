from __future__ import annotations

import asyncio
import io
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from PIL import Image

from services.agent.computer_use.coordinates import Rect
from services.agent.computer_use.models import ActionKind, ActionRequest, Mechanism
from services.agent.computer_use.platform.windows import input as win_input
from services.agent.computer_use.platform.windows.backend import WindowsBackend
from services.agent.computer_use.platform.windows.screen import WindowsScreen
from services.agent.computer_use.tree import ElementRecord
from services.agent.perception.screen_engine import ScreenEngine
from services.agent.tools.browser_control_tool import BrowserControlTool


def _png_bytes(size: tuple[int, int] = (4, 4), color: tuple[int, int, int] = (10, 20, 30)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def test_visual_result_retries_observe_on_navigation_error():
    tool = BrowserControlTool()
    fake_obs = SimpleNamespace(to_text=lambda _limit=5000: "New page text")
    wait_mock = AsyncMock()
    observe_mock = AsyncMock(
        side_effect=[
            RuntimeError("Locator.evaluate_all: Execution context was destroyed, most likely because of a navigation."),
            fake_obs,
        ]
    )
    session = SimpleNamespace(
        observe=observe_mock,
        screenshot=AsyncMock(return_value=b"png"),
        page=SimpleNamespace(wait_for_load_state=wait_mock),
        browser_target="isolated",
    )

    result = asyncio.run(tool._visual_result(session, "press_key"))

    assert result.success is True
    assert result.output["page"] == "New page text"
    assert observe_mock.await_count == 2
    wait_mock.assert_awaited_once_with("domcontentloaded")


def test_visual_result_propagates_non_navigation_observe_error():
    tool = BrowserControlTool()
    session = SimpleNamespace(
        observe=AsyncMock(side_effect=RuntimeError("Unexpected DOM error")),
        screenshot=AsyncMock(return_value=b"png"),
        page=SimpleNamespace(wait_for_load_state=AsyncMock()),
    )

    with pytest.raises(RuntimeError, match="Unexpected DOM error"):
        asyncio.run(tool._visual_result(session, "click"))


def test_screen_engine_capture_full_falls_back_to_gdi_on_screenshot_error():
    from mss.exception import ScreenShotError

    engine = ScreenEngine()
    expected = _png_bytes((8, 8))

    fake_sct = MagicMock()
    fake_sct.__enter__.return_value = fake_sct
    fake_sct.__exit__.return_value = False
    fake_sct.monitors = [
        {"left": 0, "top": 0, "width": 100, "height": 100},
        {"left": 0, "top": 0, "width": 100, "height": 100},
    ]
    fake_sct.grab.side_effect = ScreenShotError("gdi32.BitBlt() failed")

    with patch("mss.mss", return_value=fake_sct), patch.object(
        engine, "_capture_desktop_gdi", return_value=expected
    ) as gdi_mock:
        result = engine.capture_full()

    assert result == expected
    gdi_mock.assert_called_once()


def test_screen_engine_capture_full_falls_back_to_foreground_window_when_gdi_fails():
    from mss.exception import ScreenShotError

    engine = ScreenEngine()
    expected = _png_bytes((6, 6))

    fake_sct = MagicMock()
    fake_sct.__enter__.return_value = fake_sct
    fake_sct.__exit__.return_value = False
    fake_sct.monitors = [
        {"left": 0, "top": 0, "width": 100, "height": 100},
        {"left": 0, "top": 0, "width": 100, "height": 100},
    ]
    fake_sct.grab.side_effect = ScreenShotError("BitBlt failed")

    with patch("mss.mss", return_value=fake_sct), patch.object(
        engine, "_capture_desktop_gdi", side_effect=RuntimeError("GDI failed")
    ), patch.object(
        engine, "_capture_foreground_window_fallback", return_value=expected
    ) as fg_mock:
        result = engine.capture_full()

    assert result == expected
    fg_mock.assert_called_once()


def test_windows_screen_capture_falls_back_to_gdi_when_capture_full_raises():
    from mss.exception import ScreenShotError

    expected = _png_bytes((10, 10))
    fake_engine = SimpleNamespace(
        capture_full=MagicMock(side_effect=ScreenShotError("BitBlt failed")),
        _capture_desktop_gdi=MagicMock(return_value=expected),
    )
    screen = WindowsScreen(screen_engine=fake_engine)

    with patch.object(screen, "monitors", return_value=[]):
        frame = screen.capture()

    assert frame.image == expected
    assert frame.method == "gdi_no_captureblt"


def test_native_type_text_switches_to_wm_char_on_error_5():
    posted: list[tuple[int, int, int, int]] = []

    def fake_post(hwnd, msg, wparam, lparam):
        posted.append((hwnd, msg, wparam, lparam))

    with patch.object(win_input, "_ensure_window_focus") as focus_mock, patch.object(
        win_input, "_send", side_effect=win_input.SendInputAccessDenied("error 5")
    ), patch.object(win_input, "_resolve_message_target", return_value=999), patch.object(
        win_input, "_post_message", side_effect=fake_post
    ):
        win_input.type_text("ab", hwnd=123)

    focus_mock.assert_called_once_with(123)
    assert posted == [
        (999, win_input.WM_CHAR, ord("a"), 1),
        (999, win_input.WM_CHAR, ord("b"), 1),
    ]


def test_native_press_key_switches_to_wm_keydown_on_error_5():
    posted: list[tuple[int, int, int, int]] = []

    def fake_post(hwnd, msg, wparam, lparam):
        posted.append((hwnd, msg, wparam, lparam))

    with patch.object(win_input, "_ensure_window_focus") as focus_mock, patch.object(
        win_input, "_send", side_effect=win_input.SendInputAccessDenied("error 5")
    ), patch.object(win_input, "_resolve_message_target", return_value=888), patch.object(
        win_input, "_post_message", side_effect=fake_post
    ):
        win_input.press_key("enter", hwnd=456)

    focus_mock.assert_called_once_with(456)
    assert posted == [
        (888, win_input.WM_KEYDOWN, win_input._VK["enter"], 1),
        (888, win_input.WM_KEYUP, win_input._VK["enter"], 0xC0000001),
    ]


def test_windows_backend_keyboard_falls_back_to_value_pattern_on_uipi_error_5():
    fake_control = object()
    fake_acc = SimpleNamespace(
        resolve=MagicMock(return_value=fake_control),
        focus=MagicMock(return_value=True),
        perform=MagicMock(return_value="value"),
    )
    backend = WindowsBackend(screen=MagicMock(), accessibility=fake_acc)
    record = ElementRecord(
        element_id="cu-1234567890ab",
        window_id="win:101",
        role="edit",
        name="Input",
        bounds=Rect(0, 0, 100, 30),
        path="0/0",
        automation_id="input-1",
        password=False,
        actions=("value",),
    )
    req = ActionRequest(
        kind=ActionKind.TYPE_TEXT,
        window_id="win:101",
        element_id=record.element_id,
        text="hello",
    )

    with patch(
        "services.agent.computer_use.platform.windows.backend._focus_window",
        return_value=True,
    ), patch(
        "services.agent.computer_use.platform.windows.backend.native_type_text",
        side_effect=win_input.SendInputAccessDenied("error 5"),
    ):
        result = backend._execute_keyboard(req, record, allow_physical_input=True)

    assert result.performed is True
    assert result.mechanism is Mechanism.ACCESSIBILITY
    assert result.data["fallback_from"] == "sendinput_uipi"
    fake_acc.perform.assert_called_once()


def test_computer_use_tools_uses_canonical_runtime_get_engine():
    from services.agent.computer_use.runtime import get_engine as canonical_get_engine
    from services.agent.tools import computer_use_tools

    assert computer_use_tools.get_engine is canonical_get_engine
