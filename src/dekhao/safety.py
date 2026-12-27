"""Which actions need the user's review before they run.

Skydive pauses for review before actions like sending a message or deleting
files. We do the same: the model flags actions as `sensitive`, and a small set
of rules catch the obvious cases even when it forgets.
"""

from __future__ import annotations

import re

from dekhao.actions import normalize_keys

ACTION_TOOLS = {"press", "click", "double_click", "right_click", "drag", "type_text", "press_keys", "scroll", "open"}

_RISKY_COMBOS = [
    {"shift", "delete"},
    {"alt", "f4"},
    {"command", "q"},
    {"command", "backspace"},
    {"command", "delete"},
    {"ctrl", "shift", "delete"},
    {"command", "enter"},  # sends in Mail, Slack and most web forms on macOS
    {"command", "shift", "d"},  # sends in Mail on macOS
]

_RISKY_OPEN_SUFFIXES = (".exe", ".msi", ".bat", ".cmd", ".ps1", ".sh", ".command", ".app", ".scr", ".vbs",
                        ".dmg", ".pkg", ".mpkg", ".scpt", ".workflow")

_RISKY_WORDS = ("rm -rf", "del /", "format ", "drop table", "shutdown", "mkfs", "rm -r", "rm -f", "sudo ",
                "diskutil erase")

# A control with one of these words in its name sends, pays, deletes or is otherwise hard to undo.
_RISKY_CONTROL = re.compile(r"\b(?:send|delete|remove|erase|discard|pay|buy|purchase|order|checkout|submit|post|publish|"
                            r"transfer|uninstall|reset|sign out|log out|(?:to|empty) (?:the )?(?:trash|bin)|don['’]t save|"
                            r"replace|install|restart|shut down)\b", re.I)

CLICKS = {"press", "click", "double_click", "drag"}


def risky_control(control: str) -> bool:
    return bool(_RISKY_CONTROL.search(control))


def presses_key(name: str, args: dict) -> str | None:
    """"enter" or "space" when the action presses that key alone, or types a line break; else None."""
    if name == "type_text":
        return "enter" if "\n" in str(args.get("text", "")) else None
    if name != "press_keys":
        return None
    keys = normalize_keys(list(args.get("keys", [])))
    return keys[0] if keys in (["enter"], ["space"]) else None


def needs_review(name: str, args: dict, confirm_all: bool = False, control: str | None = None) -> bool:
    """`control` names the control the action lands on, such as 'button "Send"', by click or by key."""
    if name not in ACTION_TOOLS:
        return False
    if confirm_all or args.get("sensitive"):
        return True
    if control and (name in CLICKS or presses_key(name, args)) and risky_control(control):
        return True
    if name == "press_keys":
        keys = set(normalize_keys(list(args.get("keys", []))))
        return any(combo <= keys for combo in _RISKY_COMBOS)
    if name == "open":
        return str(args.get("target", "")).lower().endswith(_RISKY_OPEN_SUFFIXES)
    if name == "type_text":
        text = str(args.get("text", "")).lower()
        return any(w in text for w in _RISKY_WORDS)
    return False


def describe(name: str, args: dict, control: str | None = None) -> str:
    shown = {k: v for k, v in args.items() if k not in ("sensitive", "reason")}
    reason = args.get("reason")
    text = f"{name}({', '.join(f'{k}={v!r}' for k, v in shown.items())})"
    if control:
        text += f" on {control}"
    return f"{text} — {reason}" if reason else text
