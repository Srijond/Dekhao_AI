"""What Dekhao needs from macOS itself: permissions, the app in front, its controls, and private windows.

The controls come from the Accessibility API, the counterpart of Windows UI Automation in elements.py.
Each attribute read is a call into the other app, so one read stops after READ_SECONDS and lists what it has.

Every call to macOS goes through `AX` and the small functions at the top, so the tests can replace them.
Positions are screen points, the unit pyautogui and the overlay use on macOS too.
"""

from __future__ import annotations

import logging
import os
import subprocess
import time
from typing import Any, Iterable

from dekhao.elements import FIELDS, MAX_DEPTH, MAX_NODES, ROLES, Element, Node, Stale, _text, describe, flatten
from dekhao.safety import risky_control

log = logging.getLogger("dekhao.mac")

READ_SECONDS = 1.0  # most time one read of an app's controls takes
ACTIVATE_SECONDS = 0.5  # most time to wait for an app to come to the front
CALL_SECONDS = 0.5  # most time one call waits for the other app to answer

Rect = tuple[int, int, int, int]  # left, top, right, bottom

# AXRole -> the UIA control type elements.ROLES knows.
CONTROL_TYPES = {
    "AXButton": 50000, "AXMenuButton": 50000, "AXDisclosureTriangle": 50000, "AXTextField": 50004,
    "AXTextArea": 50030, "AXLink": 50005, "AXMenuItem": 50011, "AXMenuBarItem": 50011, "AXCell": 50029,
    "AXRow": 50007, "AXCheckBox": 50002, "AXRadioButton": 50013, "AXComboBox": 50003, "AXPopUpButton": 50000,
    "AXSlider": 50015,
}
TAB = 50019
# Buttons macOS leaves unnamed: the three at the top left of a window.
UNNAMED = {"AXCloseButton": "Close window", "AXMinimizeButton": "Minimize window", "AXZoomButton": "Zoom window",
           "AXFullScreenButton": "Full screen"}
LABELLED_INSIDE = {"AXButton", "AXLink", "AXCell", "AXRow", "AXMenuItem"}  # often named only by the text in them
ATTRIBUTES = ("AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXPlaceholderValue", "AXEnabled", "AXPosition",
              "AXSize", "AXSelected")

# Pressing Enter in these sends what was typed.
MESSENGERS = {"messages", "slack", "whatsapp", "telegram", "discord", "microsoft teams", "signal", "messenger",
              "wechat", "viber", "skype"}


# -- permissions -------------------------------------------------------------

PERMISSIONS = {"accessibility": "Accessibility (to click, type and read controls)",
               "screen": "Screen Recording (to see the screen)"}
WHERE = "System Settings > Privacy & Security"


def missing_permissions(ask: bool = False) -> list[str]:
    """The PERMISSIONS macOS has not given this process. With `ask`, macOS shows its own prompt for each."""
    import ApplicationServices as ax
    import Quartz

    missing = []
    if not ax.AXIsProcessTrusted():
        missing.append("accessibility")
        if ask:
            ax.AXIsProcessTrustedWithOptions({ax.kAXTrustedCheckOptionPrompt: True})
    if not Quartz.CGPreflightScreenCaptureAccess():
        missing.append("screen")
        if ask:
            Quartz.CGRequestScreenCaptureAccess()
    return missing


def permission_help(missing: Iterable[str]) -> str:
    names = " and ".join(PERMISSIONS[m] for m in missing)
    return f"macOS has not allowed {names}. Allow it in {WHERE}, then restart Dekhao."


# -- windows -----------------------------------------------------------------


def _windows() -> list[dict]:
    """The windows on screen, front to back. Titles are empty without the Screen Recording permission."""
    import Quartz

    options = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
    found = Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID)
    if found is None:
        raise RuntimeError("macOS did not list the windows on screen")
    return [{"id": int(w["kCGWindowNumber"]), "title": str(w.get("kCGWindowName") or ""),
             "app": str(w.get("kCGWindowOwnerName", "")), "pid": int(w["kCGWindowOwnerPID"]),
             "layer": int(w.get("kCGWindowLayer", 0)), "bounds": dict(w["kCGWindowBounds"])} for w in found]


def _own() -> set[int]:
    """Dekhao's processes: this one, and the desktop shell when there is one."""
    shell = os.environ.get("DEKHAO_SHELL_PID", "")
    return {os.getpid()} | ({int(shell)} if shell.isdigit() else set())


def is_private(app: str, private: Iterable[str]) -> bool:
    return app.strip().lower() in {p.strip().lower() for p in private}


def private_rects(private: Iterable[str]) -> list[Rect]:
    """Where the windows of the `private` apps are, also when another window covers part of one."""
    out = []
    for w in _windows():
        if is_private(w["app"], private):
            b = w["bounds"]
            out.append((int(b["X"]), int(b["Y"]), round(b["X"] + b["Width"]), round(b["Y"] + b["Height"])))
    return out


def window_at(x: int, y: int) -> dict | None:
    """The window a click at this point reaches. Dekhao's own let clicks through, as do the see-through ones
    the Dock and some tools lay over the whole screen."""
    left, top, right, bottom = primary_screen()
    for w in _windows():
        b = w["bounds"]
        cover = w["layer"] > 0 and b["Width"] >= right - left and b["Height"] >= bottom - top
        inside = b["X"] <= x < b["X"] + b["Width"] and b["Y"] <= y < b["Y"] + b["Height"]
        if inside and not cover and not is_own(w["pid"]):
            return w
    return None


def window_image(ids: list[int]):
    """The main screen with only these windows on it, black around them, one pixel for each point."""
    import Quartz
    from PIL import Image

    area = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
    shot = Quartz.CGWindowListCreateImageFromArray(area, ids, Quartz.kCGWindowImageNominalResolution)
    if shot is None:
        raise RuntimeError("macOS gave no picture of the window")
    size = Quartz.CGImageGetWidth(shot), Quartz.CGImageGetHeight(shot)
    data = bytes(Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(shot)))
    return Image.frombytes("RGB", size, data, "raw", "BGRX", Quartz.CGImageGetBytesPerRow(shot))


def front_pid() -> int | None:
    """The app in front, Dekhao included. NSWorkspace's answer goes stale without a run loop, so it is not used."""
    ax = AX()
    app = ax.get(ax.system(), "AXFocusedApplication")
    if app is not None and (pid := ax.pid(app)):
        return pid
    return next((w["pid"] for w in _windows() if w["layer"] == 0), None)


def user_pid() -> int | None:
    """The app in front, or the one behind Dekhao's own windows."""
    pid = front_pid()
    if not is_own(pid):
        return pid
    return next((w["pid"] for w in _windows() if w["layer"] == 0 and not is_own(w["pid"])), None)


def app_name(pid: int | None) -> str:
    if not pid:
        return ""
    from AppKit import NSRunningApplication

    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    return str(app.localizedName() or "") if app else ""


def is_own(pid: int | None) -> bool:
    return pid in _own()


def selected_text() -> str | None:
    """What is selected in the app in front, "" for nothing; None when the app does not say."""
    pid = front_pid()
    if pid is None:
        return None
    ax = AX()
    focused = ax.get(ax.app(pid), "AXFocusedUIElement")
    if focused is None or ax.get(focused, "AXSubrole") == "AXSecureTextField":
        return None if focused is None else ""
    text = ax.get(focused, "AXSelectedText")
    return text.strip() if isinstance(text, str) else None


def window_title() -> str | None:
    pid = front_pid()
    if pid is None:
        return None
    ax = AX()
    window = ax.get(ax.app(pid), "AXFocusedWindow")
    title = str(ax.get(window, "AXTitle") or "") if window is not None else ""
    return " - ".join(part for part in (title, app_name(pid)) if part) or None


def activate(pid: int) -> None:
    """Bring an app to the front. One already there is left alone: asking again can cost it the keyboard."""
    if front_pid() == pid:
        return
    ax = AX()
    if not ax.set(ax.app(pid), "AXFrontmost", True):
        log.warning("could not bring the user's app back to the front")
        return
    give_up = time.monotonic() + ACTIVATE_SECONDS
    while front_pid() != pid and time.monotonic() < give_up:  # the next keys are for that app
        time.sleep(0.02)


def raise_window(pid: int, bounds: dict) -> None:
    """Bring one window of an app to the front, found by where it is."""
    ax = AX()
    for window in ax.get(ax.app(pid), "AXWindows") or ():
        values = ax.many(window, ("AXPosition", "AXSize"))
        if _rect(values)[:2] == (round(bounds["X"]), round(bounds["Y"])) and values["AXSize"] and (
                round(values["AXSize"][0]), round(values["AXSize"][1])) == (round(bounds["Width"]), round(bounds["Height"])):
            ax.perform(window, "AXRaise")
            break
    activate(pid)


def primary_screen() -> Rect:
    import Quartz

    b = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
    return int(b.origin.x), int(b.origin.y), round(b.origin.x + b.size.width), round(b.origin.y + b.size.height)


# -- shortcuts ---------------------------------------------------------------

FLAGS = {"command": "kCGEventFlagMaskCommand", "shift": "kCGEventFlagMaskShift", "alt": "kCGEventFlagMaskAlternate",
         "ctrl": "kCGEventFlagMaskControl", "fn": "kCGEventFlagMaskSecondaryFn"}
KEY_GAP = 0.02  # seconds between two key events
TYPE_GAP = 0.008  # the same while typing text


def shortcut_events(keys: list[str]) -> list[tuple[str, bool, tuple[str, ...]]]:
    """(key, down, modifiers held) for each event of a shortcut: down in order, then up in reverse."""
    events, held = [], []
    for key in keys:
        if key in FLAGS:
            held.append(key)
        events.append((key, True, tuple(held)))
    for key in reversed(keys):
        if key in FLAGS:
            held.remove(key)
        events.append((key, False, tuple(held)))
    return events


def shortcut(keys: list[str]) -> None:
    """Press one key, or several together, with the modifiers stated on every event.

    pyautogui leaves them to be inferred, and now and then macOS misses one: Cmd+N then types an "n".
    After End or an arrow it also leaves Fn held, and the next "n" opens Notification Centre.
    """
    import Quartz
    from pyautogui._pyautogui_osx import keyboardMapping

    codes = {k: keyboardMapping.get(k) for k in keys}
    if unknown := [k for k, code in codes.items() if code is None]:
        raise ValueError(f"no such key on a Mac: {', '.join(unknown)}")
    for key, down, held in shortcut_events(keys):
        event = Quartz.CGEventCreateKeyboardEvent(None, codes[key], down)
        flags = 0
        for name in held:
            flags |= getattr(Quartz, FLAGS[name])
        Quartz.CGEventSetFlags(event, flags)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
        time.sleep(KEY_GAP)


def type_text(text: str) -> None:
    """Type characters, each event carrying its character and Shift itself.

    pyautogui presses Shift as a key of its own; now and then macOS misses it, and "One" arrives as "one".
    """
    import Quartz
    from pyautogui import isShiftCharacter
    from pyautogui._pyautogui_osx import keyboardMapping

    for char in text.replace("\r\n", "\n").replace("\r", "\n"):
        code = keyboardMapping.get(char.lower())
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, code or 0, down)
            if char not in "\n\t":  # Return and Tab are keys, not characters
                Quartz.CGEventKeyboardSetUnicodeString(event, 1, char)
            # Released without Shift: macOS would go on taking it as held, for the user's next keys and clicks too.
            Quartz.CGEventSetFlags(event, Quartz.kCGEventFlagMaskShift if down and isShiftCharacter(char) else 0)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
            time.sleep(TYPE_GAP)


# -- actions with no shortcut every app shares -------------------------------


def _front_window(ax: "AX"):
    pid = front_pid()
    window = ax.get(ax.app(pid), "AXFocusedWindow") if pid and not is_own(pid) else None
    if window is None:
        raise RuntimeError("there is no window in front")
    return window


def close_window() -> None:
    """The window's own close button: Cmd+W would close only a tab in a browser."""
    ax = AX()
    button = ax.get(_front_window(ax), "AXCloseButton")
    if button is None or not ax.perform(button, "AXPress"):
        raise RuntimeError("this window has no close button")


def maximize_window() -> None:
    """Fill the screen between the menu bar and the Dock, without entering full screen."""
    from AppKit import NSScreen

    ax = AX()
    window = _front_window(ax)
    screen = NSScreen.screens()[0]
    area = screen.visibleFrame()  # measured from the bottom left; Accessibility measures from the top left
    top = screen.frame().size.height - area.origin.y - area.size.height
    if not (ax.move(window, area.origin.x, top) and ax.resize(window, area.size.width, area.size.height)):
        raise RuntimeError("this window can't be resized")


def show_desktop() -> None:
    subprocess.Popen(["/System/Applications/Mission Control.app/Contents/MacOS/Mission Control", "1"])


def change_volume(percent: int | None) -> None:
    """Louder or quieter by `percent`; None toggles mute. The volume keys don't work as simulated key presses."""
    if percent is None:
        script = "set volume output muted not (output muted of (get volume settings))"
    else:
        script = f"set volume output volume ((output volume of (get volume settings)) + ({int(percent)}))"
    subprocess.run(["osascript", "-e", script], check=True, capture_output=True, timeout=5)


# -- controls ----------------------------------------------------------------


class AX:
    """The Accessibility calls used here, with errors as None or False."""

    def __init__(self) -> None:
        import ApplicationServices

        self.api = ApplicationServices
        self.api.AXUIElementSetMessagingTimeout(self.system(), CALL_SECONDS)  # on this element: for every call

    def system(self):
        return self.api.AXUIElementCreateSystemWide()

    def app(self, pid: int):
        return self.api.AXUIElementCreateApplication(pid)

    def pid(self, el) -> int | None:
        err, pid = self.api.AXUIElementGetPid(el, None)
        return pid if err == 0 else None

    def get(self, el, name: str) -> Any:
        err, value = self.api.AXUIElementCopyAttributeValue(el, name, None)
        return value if err == 0 else None

    def many(self, el, names: tuple[str, ...]) -> dict[str, Any]:
        """Several attributes in one call; those the element lacks are None."""
        err, values = self.api.AXUIElementCopyMultipleAttributeValues(el, names, 0, None)
        if err != 0 or values is None:
            return dict.fromkeys(names)
        return {n: self._plain(v) for n, v in zip(names, values)}

    def _plain(self, value) -> Any:
        """Points and sizes as pairs, a missing attribute as None, the rest as it is."""
        api = self.api
        if not isinstance(value, api.AXValueRef):
            return value
        kind = api.AXValueGetType(value)
        if kind == api.kAXValueCGPointType:
            p = api.AXValueGetValue(value, kind, None)[1]
            return p.x, p.y
        if kind == api.kAXValueCGSizeType:
            s = api.AXValueGetValue(value, kind, None)[1]
            return s.width, s.height
        return None  # an error code in place of the value

    def at(self, x: int, y: int):
        err, el = self.api.AXUIElementCopyElementAtPosition(self.system(), x, y, None)
        return el if err == 0 else None

    def actions(self, el) -> list[str]:
        err, names = self.api.AXUIElementCopyActionNames(el, None)
        return list(names or []) if err == 0 else []

    def perform(self, el, action: str) -> bool:
        """True also when the app is slow to answer: a button that opens a dialog can hold the call until it closes."""
        return self.api.AXUIElementPerformAction(el, action) in (0, self.api.kAXErrorCannotComplete)

    def set(self, el, name: str, value) -> bool:
        return self.api.AXUIElementSetAttributeValue(el, name, value) == 0

    def move(self, el, x: float, y: float) -> bool:
        return self.set(el, "AXPosition", self.api.AXValueCreate(self.api.kAXValueCGPointType, (x, y)))

    def resize(self, el, width: float, height: float) -> bool:
        return self.set(el, "AXSize", self.api.AXValueCreate(self.api.kAXValueCGSizeType, (width, height)))


def _rect(values: dict) -> Rect:
    at, size = values.get("AXPosition"), values.get("AXSize")
    if not at or not size:
        return 0, 0, 0, 0
    return round(at[0]), round(at[1]), round(at[0] + size[0]), round(at[1] + size[1])


def _overlap(a: Rect, b: Rect) -> Rect:
    return max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])


def _empty(r: Rect) -> bool:
    return r[2] <= r[0] or r[3] <= r[1]


def _name(values: dict) -> str:
    for key in ("AXTitle", "AXDescription", "AXPlaceholderValue"):
        if isinstance(values.get(key), str) and values[key].strip():
            return _text(values[key])
    return UNNAMED.get(values.get("AXSubrole"), "")


TITLE_LENGTH = 120
BROWSERS = {"com.google.Chrome", "com.apple.Safari", "org.mozilla.firefox", "com.microsoft.edgemac", "com.brave.Browser",
            "company.thebrowser.Browser", "com.operasoftware.Opera", "com.vivaldi.Vivaldi"}


def is_browser(pid: int | None) -> bool:
    from AppKit import NSRunningApplication

    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid or 0)
    return app is not None and app.bundleIdentifier() in BROWSERS


def go_to(url: str, ax: "AX | None" = None) -> bool:
    """Open `url` in the tab in front; False when no browser is in front or its address field can't be set."""
    pid = front_pid()
    if not is_browser(pid):
        return False
    ax = ax or AX()
    bar = _address_field(ax, ax.get(ax.app(pid), "AXFocusedWindow"))
    # The browser completes an address from its history (/orders/ to /orders/add/), but not one that ends in "#".
    address = url if "#" in url else url + "#"
    if bar is None or not (ax.set(bar, "AXFocused", True) and ax.set(bar, "AXValue", address)):
        return False
    for _ in range(3):  # Enter is lost when it comes before the browser has taken the address in
        time.sleep(0.15)
        shortcut(["enter"])
        until = time.monotonic() + 0.8
        while time.monotonic() < until:
            if not ax.get(bar, "AXFocused"):  # the page has the keyboard: the browser is on its way
                return True
            time.sleep(0.05)
    return False


def _address_field(ax: "AX", el, depth: int = 0):
    """The first text field of a browser window outside the page itself."""
    if el is None or depth > 12:
        return None
    for child in ax.get(el, "AXChildren") or ():
        role = ax.get(child, "AXRole")
        if role == "AXTextField":
            return child
        if role != "AXWebArea" and (found := _address_field(ax, child, depth + 1)) is not None:
            return found
    return None


def browser_keys(keys: list[str]) -> list[str]:
    """Ctrl+L and the like, which models know from Windows, as Cmd+L when a browser is in front: there Ctrl with a
    letter is no shortcut. Other apps keep Ctrl, which means something in a terminal or an editor."""
    held, key = {k.strip().lower() for k in keys[:-1]}, keys[-1].strip().lower() if keys else ""
    if not (len(key) == 1 and key.isalpha() and held & {"ctrl", "control"} and held <= {"ctrl", "control", "shift"}):
        return keys
    if not is_browser(front_pid()):
        return keys
    return ["command" if k.strip().lower() in ("ctrl", "control") else k for k in keys]


class Reader:
    """Reads the controls of the app in front, and presses them, through Accessibility."""

    def __init__(self, ax=None, private: Iterable[str] = (), clock=time.monotonic, scope=None) -> None:
        self.scope = scope  # scope.Scope: read only the window the user picked
        self.ax = ax or AX()
        self.private = tuple(private)
        self.clock = clock
        self._woken: set[int] = set()

    def read(self, screen: Rect, pid: int | None = None) -> list[Element]:
        """The controls of app `pid`, or of the app in front: its menu bar and open menu, then its window."""
        if self.scope is not None and self.scope.on:
            if not self.scope.on_top():
                return []
            pid = self.scope.picked.pid
        pid = pid or front_pid()
        if pid is None or is_own(pid) or is_private(app_name(pid), self.private):
            return []
        app = self.ax.app(pid)
        if pid not in self._woken:  # Electron apps build their tree only once asked to
            self._woken.add(pid)
            self.ax.set(app, "AXManualAccessibility", True)
            if is_browser(pid):  # nor does Chrome list what is in a page; it answers "no" to this, and then does
                self.ax.set(app, "AXEnhancedUserInterface", True)
        limits = [MAX_NODES, self.clock() + READ_SECONDS]
        window = self.ax.get(app, "AXFocusedWindow") or self.ax.get(app, "AXMainWindow")
        roots = [r for r in (self.ax.get(app, "AXMenuBar"), window) if r is not None]
        root = Node(0, "", "", True, False, pid, (0, 0, 0, 0),
                    [n for r in roots if (n := self._node(r, pid, screen, 0, limits))])
        return flatten(root, pid, screen)

    def title(self) -> str:
        """The title of the window in front, unless the list of controls would leave it out too."""
        pid = front_pid()
        if pid is None or is_own(pid) or is_private(app_name(pid), self.private):
            return ""
        if self.scope is not None and self.scope.on and not self.scope.in_front():
            return ""
        return (window_title() or "")[:TITLE_LENGTH]

    def _node(self, el, pid: int, clip: Rect, depth: int, limits: list) -> Node | None:
        """`el` and what is inside it; None when it is scrolled out of sight."""
        limits[0] -= 1
        values = self.ax.many(el, ATTRIBUTES)
        role, subrole, rect = values["AXRole"], values["AXSubrole"], _rect(values)
        seen = _overlap(rect, clip)
        if not _empty(rect) and _empty(seen):
            return None
        kind = TAB if subrole == "AXTabButton" else CONTROL_TYPES.get(role, 0)
        node = Node(kind, _name(values), "", values["AXEnabled"] is not False, subrole == "AXSecureTextField", pid,
                    rect, live=el)
        if role == "AXPopUpButton" and (chosen := self.ax.get(el, "AXValue")):
            node.name = _text(f"{node.name}: {chosen}" if node.name else chosen)
        # A closed menu still lists its items, so a menu is read only while it is open.
        closed = role == "AXMenuBarItem" and not values["AXSelected"]
        if node.password or closed or depth >= MAX_DEPTH:
            return node
        # Not clipped to the window: Chrome's toolbar lies outside its window's frame in full screen.
        inner = seen if role == "AXScrollArea" and not _empty(seen) else clip
        for child in self.ax.get(el, "AXChildren") or ():
            if limits[0] <= 0 or self.clock() > limits[1]:
                break
            if (found := self._node(child, pid, inner, depth + 1, limits)) is not None:
                node.children.append(found)
        if role in LABELLED_INSIDE and not node.name:
            node.name = self._text_inside(el)
        # Only what the screenshot shows: a control half under the edge of its list has its centre out of sight.
        cx, cy = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
        if kind and not (clip[0] <= cx < clip[2] and clip[1] <= cy < clip[3]):
            node.control_type = 0
        return node

    def _text_inside(self, el, depth: int = 0) -> str:
        """The words shown in an unnamed control. Only plain text is read, never the contents of a field."""
        words: list[str] = []
        for child in list(self.ax.get(el, "AXChildren") or ())[:8]:
            role = self.ax.get(child, "AXRole")
            if role == "AXStaticText":
                words.append(str(self.ax.get(child, "AXValue") or self.ax.get(child, "AXTitle") or ""))
            elif role in ("AXGroup", "AXCell") and depth < 2:
                words.append(self._text_inside(child, depth + 1))
        return _text(" ".join(words))

    # -- acting ----------------------------------------------------------------

    def check(self, el: Element) -> None:
        """Raise Stale unless the control is still there, with the same name, where the list said."""
        values = self.ax.many(el.live, ATTRIBUTES)
        name = _name(values)
        if _rect(values) != el.rect or (name and not el.name.startswith(name)):
            raise Stale()

    def focus(self, el: Element) -> None:
        if not self.ax.set(el.live, "AXFocused", True):
            raise RuntimeError(f"could not put the keyboard in {el.role} {el.name!r}; click it instead")

    def press(self, el: Element) -> str | None:
        """Press the control the way it is meant to be used; None when it has no such way (click it then)."""
        if el.role in FIELDS:
            return "focus" if self.ax.set(el.live, "AXFocused", True) else None
        if "AXPress" in self.ax.actions(el.live) and self.ax.perform(el.live, "AXPress"):
            return "press"
        if el.role == "row" and self.ax.set(el.live, "AXSelected", True):
            return "select"
        return None

    # -- what an action would do, for the safety review ------------------------

    def at(self, x: int, y: int) -> Element | None:
        """The named control at a point, whichever app it belongs to; the point may be on a label or icon in it."""
        el = self.ax.at(x, y)
        for _ in range(4):
            if el is None:
                return None
            if (found := self._element(el)) is not None:
                return found
            el = self.ax.get(el, "AXParent")
        return None

    def _element(self, el) -> Element | None:
        values = self.ax.many(el, ATTRIBUTES)
        role = ROLES.get(CONTROL_TYPES.get(values["AXRole"], 0))
        if role is None or values["AXSubrole"] == "AXSecureTextField":
            return None
        name = _name(values) or (self._text_inside(el) if values["AXRole"] in LABELLED_INSIDE else "")
        return Element(role, name, values["AXEnabled"] is not False, _rect(values), el) if name else None

    def on_enter(self, space: bool = False) -> str | None:
        """What Enter (or Space) would press or do in the app in front, when that can be told."""
        pid = front_pid()
        if pid is None:
            return None
        app = self.ax.app(pid)
        focused = self.ax.get(app, "AXFocusedUIElement")
        if focused is not None:
            found = self._element(focused)
            if found is not None and found.role not in FIELDS:
                return f'{found.role} "{found.name}"'
        if space:
            return None
        window = self.ax.get(app, "AXFocusedWindow")
        default = self.ax.get(window, "AXDefaultButton") if window is not None else None
        if default is not None and (found := self._element(default)) is not None:
            return f'{found.role} "{found.name}"'
        if default is None and window is not None and (risky := self._risky_button(window)):
            return f"Enter in a dialog with {risky}"  # it does not say which button Enter presses
        name = app_name(pid)
        return f"Enter to send in {name}" if name.lower() in MESSENGERS else None

    def _risky_button(self, window) -> str | None:
        """A button such as Delete in a dialog; None for an ordinary window."""
        values = self.ax.many(window, ATTRIBUTES)
        if values["AXRole"] != "AXSheet" and values["AXSubrole"] not in ("AXDialog", "AXSystemDialog"):
            return None
        found = (self._element(child) for child in self.ax.get(window, "AXChildren") or ())
        return next((describe(el) for el in found if el is not None and risky_control(describe(el))), None)
