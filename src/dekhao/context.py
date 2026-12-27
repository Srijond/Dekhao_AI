"""What the user is looking at when they summon Dekhao: active window and selected text."""

from __future__ import annotations

import os
import sys
import time


def active_window_title() -> str | None:
    if sys.platform == "darwin":
        from dekhao import mac

        return mac.window_title()
    try:
        import pygetwindow as gw  # ships with pyautogui on Windows

        w = gw.getActiveWindow()
        return (w.title or None) if w else None
    except Exception:
        return None


def foreground_handle() -> int | None:
    """What focus_handle takes to come back here: a window handle, or on macOS the app's process id."""
    if sys.platform == "darwin":
        from dekhao import mac

        return mac.user_pid()
    if sys.platform != "win32":
        return None
    import ctypes

    return ctypes.windll.user32.GetForegroundWindow() or None


def user_app(summoned_over: int | None) -> int | None:
    """The app a task is for: on macOS the one in front now, else the one the shortcut was pressed in."""
    if sys.platform == "darwin":
        return foreground_handle() or summoned_over
    return summoned_over


def dekhao_in_front() -> bool:
    """True when one of Dekhao's own windows, such as the bar showing an answer, has the keyboard.

    The desktop shell passes its process id in DEKHAO_SHELL_PID; its windows belong to that process.
    """
    if sys.platform == "darwin":
        from dekhao import mac

        return mac.is_own(mac.front_pid())
    shell, handle = os.environ.get("DEKHAO_SHELL_PID"), foreground_handle()
    if not shell or not handle:
        return False
    import ctypes

    pid = ctypes.c_ulong()
    ctypes.windll.user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
    return str(pid.value) == shell


def focus_handle(handle: int | None) -> None:
    """Give keyboard focus back to the app the user was working in."""
    if sys.platform == "darwin" and handle:
        from dekhao import mac

        mac.activate(handle)
        return
    if sys.platform != "win32" or not handle:
        return
    import ctypes

    ctypes.windll.user32.SetForegroundWindow(handle)


def grab_selection(private: list[str] | None = None) -> str | None:
    """Copy the current selection without losing the user's clipboard; never from a `private` app (macOS)."""
    if sys.platform == "darwin":
        from dekhao import mac

        if private and mac.is_private(mac.app_name(mac.front_pid()), private):
            return None
        text = mac.selected_text()
        if text is not None:  # most apps say; the others are asked with a copy
            return text[:4000] or None
    try:
        import pyautogui
        import pyperclip
    except Exception:
        return None
    try:
        old = pyperclip.paste()
    except Exception:
        old = None
    sentinel = f"__dekhao_{time.time_ns()}__"
    try:
        pyperclip.copy(sentinel)
        if sys.platform == "darwin":
            mac.shortcut(["command", "c"])  # states its own modifiers, whatever is still held from the shortcut
        else:
            pyautogui.keyUp("alt")
            pyautogui.keyUp("shift")
            pyautogui.hotkey("ctrl", "c")
        time.sleep(0.15)
        text = pyperclip.paste()
    except Exception:
        text = sentinel
    finally:
        if old is not None:
            try:
                pyperclip.copy(old)
            except Exception:
                pass
    if not text or text == sentinel:
        return None
    return text[:4000]
