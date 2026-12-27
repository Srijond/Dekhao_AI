"""The tools the model can call, and the code that runs them."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Callable, Protocol

from dekhao import elements as uia
from dekhao import safety
from dekhao.screen import Screenshot, changed_share

log = logging.getLogger("dekhao.tools")

# A change this big (a menu, a dialog, a new page) is the screen reacting; a caret, a spinner or a few typed
# letters are smaller.
BIG_CHANGE = 0.005
QUIET = 0.15  # after a big change, the screen has settled once it holds this long
NO_CHANGE = 0.35  # with no big change by now, the action changed little: look
APP_START = 3.0  # an app can take this long to show a window
PAGE_LOADS = 5.0  # most time to wait for a named control to appear
TITLE_HOLDS = 0.5  # a page passes through a passing title or two before its own
MARGIN = 8  # pixels a mark is larger than the control it goes around
POLL = 0.03  # at least this long from one look to the next


class Overlay(Protocol):
    """Draws on top of the screen. Coordinates are real screen pixels."""

    def point(self, x: int, y: int, label: str) -> None: ...
    def annotate(self, shape: str, geom: dict, text: str, color: str) -> None: ...
    def say(self, text: str) -> None: ...
    def clear(self) -> None: ...
    def numbers(self, items: list[dict], seconds: float) -> None: ...
    def pulse(self, x: int, y: int) -> None: ...
    def move(self, x: int, y: int) -> None: ...
    def style(self, background: str | None, color: str | None) -> None: ...


class NullOverlay:
    def point(self, x, y, label): pass
    def annotate(self, shape, geom, text, color): pass
    def say(self, text): pass
    def clear(self): pass
    def numbers(self, items, seconds): pass
    def pulse(self, x, y): pass
    def move(self, x, y): pass
    def style(self, background, color): pass


@dataclass
class ToolResult:
    text: str
    acted: bool = False  # changed the screen, so the agent should look again
    screenshot: Screenshot | None = None
    ok: bool = True  # False when the action failed or was refused
    slow: bool = False  # the screen may take seconds to change, e.g. an app starting


def _fn(name: str, description: str, props: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": props, "required": required or []},
        },
    }


_X = {"type": "number", "description": "x in screenshot pixels"}
_Y = {"type": "number", "description": "y in screenshot pixels"}
_MARKED = {"type": "integer", "description": "a listed control's number, instead of a position: exact"}
_NAMED = {"type": "string", "description": "a control's name as the page shows it, instead of its number. It is looked "
          "up when the call runs, so it also works right after an `open` in the same turn"}
_SENSITIVE = {
    "type": "boolean",
    "description": "true if this sends, posts, buys, deletes, submits or is otherwise hard to undo; the user reviews it first",
}
_REASON = {"type": "string", "description": "one short phrase: why"}

SCHEMAS: list[dict] = [
    _fn("click", "Left-click a point.", {"x": _X, "y": _Y, "sensitive": _SENSITIVE, "reason": _REASON}, ["x", "y"]),
    _fn("double_click", "Double-click a point.", {"x": _X, "y": _Y, "sensitive": _SENSITIVE}, ["x", "y"]),
    _fn("right_click", "Right-click a point.", {"x": _X, "y": _Y}, ["x", "y"]),
    _fn(
        "drag",
        "Drag with the left button from one point to another.",
        {"x": _X, "y": _Y, "x2": _X, "y2": _Y, "sensitive": _SENSITIVE},
        ["x", "y", "x2", "y2"],
    ),
    _fn(
        "type_text",
        "Type text into the focused field, or into the listed field `element`.",
        {"text": {"type": "string"}, "element": {"type": "integer", "description": "a field's number in the list"},
         "sensitive": _SENSITIVE, "reason": _REASON},
        ["text"],
    ),
    _fn(
        "press_keys",
        "Press a key or a shortcut, e.g. ['enter'], ['mod','l'], ['mod','s'] (mod = cmd on macOS, ctrl elsewhere).",
        {"keys": {"type": "array", "items": {"type": "string"}}, "sensitive": _SENSITIVE, "reason": _REASON},
        ["keys"],
    ),
    _fn(
        "scroll",
        "Scroll at a point. Positive amount scrolls up, negative scrolls down (about 5 per page).",
        {"amount": {"type": "integer"}, "x": _X, "y": _Y},
        ["amount"],
    ),
    _fn(
        "press",
        "Press a control from the newest list by its number: a button, link, tab, menu item, checkbox or row. "
        "A field gets the keyboard focus.",
        {"element": {"type": "integer", "description": "the control's number in the list"}, "name": _NAMED,
         "sensitive": _SENSITIVE, "reason": _REASON},
    ),
    _fn("open", "Open an app by its name (\"chrome\", \"word\"), a file path, or a web URL. To open an app, give its name, never a URL: a URL opens in the default browser. "
        "When the user names an app for a URL or file, such as a browser, give it as `app`.",
        {"target": {"type": "string"}, "app": {"type": "string", "description": "the app to open the URL or file in"}},
        ["target"]),
    _fn("wait", "Wait for the screen to update, e.g. a page load.", {"seconds": {"type": "number"}}, ["seconds"]),
    _fn("screenshot", "Look at the screen again without acting.", {}),
    _fn(
        "point",
        "Show the user where something is with a pointer on screen, without clicking. Use it to teach.",
        {"element": _MARKED, "name": _NAMED, "x": _X, "y": _Y, "label": {"type": "string"}},
    ),
    _fn(
        "annotate",
        "Draw on the overlay: circle or box around a region (x, y is its centre) or around the listed control "
        "`element` or `name`, an arrow, or a text label.",
        {
            "shape": {"type": "string", "enum": ["circle", "box", "arrow", "text"]},
            "element": _MARKED,
            "name": _NAMED,
            "x": _X,
            "y": _Y,
            "w": {"type": "number", "description": "width (circle, box), in screenshot pixels"},
            "h": {"type": "number", "description": "height (circle, box), in screenshot pixels"},
            "x2": {"type": "number", "description": "arrow head x, in screenshot pixels"},
            "y2": {"type": "number", "description": "arrow head y, in screenshot pixels"},
            "text": {"type": "string"},
            "color": {"type": "string", "description": "CSS color, default #ff3b6b"},
        },
        ["shape"],
    ),
    _fn("say", "Show a short caption on screen for the user.", {"text": {"type": "string"}}, ["text"]),
    _fn("clear_annotations", "Remove everything drawn on the overlay.", {}),
    _fn(
        "style_captions",
        "Change how on-screen captions look when the user asks, e.g. a yellow background.",
        {
            "background": {"type": "string", "description": "CSS color, e.g. #ffd400 or 'navy'"},
            "color": {"type": "string", "description": "text CSS color"},
        },
    ),
]


def _relative(schemas: list[dict]) -> list[dict]:
    """The same tools for a model that gives positions from 0 to 1000 across the screenshot."""
    text = json.dumps(schemas).replace("in screenshot pixels", "from 0 to 1000 across the screenshot")
    return json.loads(text)


RELATIVE_SCHEMAS = _relative(SCHEMAS)
TOOL_NAMES = {s["function"]["name"] for s in SCHEMAS}


def by_name(args: dict) -> bool:
    return bool(args.get("name")) and "element" not in args


def _by_name(elements: list[uia.Element], name: str) -> uia.Element | None:
    """The control called `name`: exactly, else the first whose name starts with it. Required marks don't count."""
    def plain(text: str) -> str:
        return " ".join(text.replace("*", " ").casefold().split())

    wanted = plain(name)[:uia.MAX_TEXT]
    if not wanted:
        return None
    return (next((el for el in elements if plain(el.name) == wanted), None)
            or next((el for el in elements if plain(el.name).startswith(wanted)), None))


class ToolBox:
    def __init__(
        self,
        executor,
        capture: Callable[[], Screenshot],
        overlay: Overlay | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        reader=None,  # elements.Reader: the controls on screen; None to work from pixels alone
    ):
        self.executor = executor
        self._capture = capture
        self.overlay = overlay or NullOverlay()
        self.sleep = sleep
        self.clock = clock
        self.reader = reader
        self.elements: list[uia.Element] = []  # the newest list the model was given
        self.named: dict[str, uia.Element] = {}  # controls looked up by name on the screen as it is
        self._missed = False  # a name was not on this screen, which has had its time to load
        self.last: Screenshot | None = None
        self.same_tab = False  # open web addresses in the browser tab in front, which is Dekhao's own
        self.relative = False  # the model gives positions from 0 to 1000 instead of in screenshot pixels

    def schemas(self) -> list[dict]:
        schemas = RELATIVE_SCHEMAS if self.relative else SCHEMAS
        if self.reader is None:
            return [s for s in schemas if s["function"]["name"] != "press"]
        return schemas

    def observe(self, shot: Screenshot) -> str:
        """Read the controls on `shot` and return them as the list the model reads; "" when there are none."""
        self.elements = []
        if self.reader is None:
            return ""
        screen = (shot.left, shot.top, shot.left + round(shot.width * shot.scale),
                  shot.top + round(shot.height * shot.scale))
        try:
            self.elements = self.reader.read(screen)
        except Exception:  # an app that won't answer: the screenshot alone still works
            log.warning("could not read the controls on screen", exc_info=True)
        return uia.lines(self.elements, shot, self.relative)

    def element(self, args: dict) -> uia.Element | None:
        """The control `args` gives by its name or by its number in the list, if any."""
        if by_name(args):
            return self.named.get(str(args["name"]))
        try:
            n = int(args["element"])
        except (KeyError, TypeError, ValueError):
            return None
        return self.elements[n - 1] if 1 <= n <= len(self.elements) else None

    def find(self, name: str) -> None:
        """Look up a control by name on the screen as it is now, waiting for a page that is still loading.
        The numbered list stays as it is: the model may still use its numbers in the same turn."""
        until, listed = self.clock() + (0.5 if self._missed else PAGE_LOADS), self.elements
        try:
            while name not in self.named:
                self.observe(self.look())
                if (found := _by_name(self.elements, name)) is not None:
                    self.named[name] = found
                elif self.clock() >= until or self.reader is None:
                    self._missed = True
                    return
                else:
                    self.sleep(0.2)
        finally:
            self.elements = listed

    def moved_on(self) -> None:
        """The screen is another one now: what was looked up on it no longer holds."""
        self.named.clear()
        self._missed = False

    def arrive(self, before: str, longest: float) -> None:
        """Wait until the page that had the title `before` has made way for the next one, and that one is there."""
        until, seen, since = self.clock() + longest, before, self.clock()
        while before and self.clock() < until:
            title = self.in_front()
            if title != seen:
                seen, since = title, self.clock()
            if seen != before and self.clock() - since >= TITLE_HOLDS:
                return
            self.sleep(0.1)

    def lands_on(self, name: str, args: dict) -> str | None:
        """The control an action would press or drop on, described for the review; None when it can't be told."""
        listed = self.element(args)
        key = safety.presses_key(name, args)
        try:
            if key and hasattr(self.reader, "on_enter"):
                if listed is None:
                    return self.reader.on_enter(space=key == "space")
            elif name in ("click", "double_click", "drag") and self.reader is not None:
                return self._under(*(self._pt(args, "x2", "y2") if name == "drag" else self._pt(args)))
        except Exception:  # bad arguments, or an app that won't answer: the other rules still apply
            log.warning("could not tell what %s lands on", name, exc_info=True)
        return uia.describe(listed) if listed is not None else None

    def _under(self, x: int, y: int) -> str | None:
        """What is at a point now, or, where the reader can't look one up, the smallest listed control there."""
        if hasattr(self.reader, "at"):
            found = self.reader.at(x, y)
            if found is not None:
                return uia.describe(found)
        here = [el for el in self.elements if el.rect[0] <= x < el.rect[2] and el.rect[1] <= y < el.rect[3]]
        if not here:
            return None
        return uia.describe(min(here, key=lambda el: (el.rect[2] - el.rect[0]) * (el.rect[3] - el.rect[1])))

    def in_front(self) -> str:
        """The title of the window in front, which for a browser is the page's; "" when it is not to be told."""
        try:
            return self.reader.title() if hasattr(self.reader, "title") else ""
        except Exception:  # an app that won't answer
            return ""

    def look(self) -> Screenshot:
        self.last = self._capture()
        return self.last

    def settle(self, longest: float, wait_for_change: float = NO_CHANGE) -> Screenshot:
        """Look once the screen has reacted to what was done: QUIET seconds after it stops changing,
        or after `wait_for_change` with no big change at all, and never later than `longest`."""
        before = self.last.image if self.last else None
        start = self.clock()
        changed_at = None
        while True:
            looked_at = self.clock()
            shot = self.look()
            now = self.clock()
            if before is not None and changed_share(before, shot.image) >= BIG_CHANGE:
                changed_at = now
            before = shot.image
            if changed_at is None:
                settled = now - start >= wait_for_change
            else:
                settled = now - changed_at >= QUIET
            if settled or now - start >= longest:
                return shot
            self.sleep(max(0.0, POLL - (now - looked_at)))  # a capture often takes longer than POLL by itself

    def show_target(self, args: dict) -> None:
        """Point at where an action would land, so the user sees it while deciding to allow it."""
        el = self.element(args)
        try:
            x, y = el.center if el is not None else self._pt(args)
        except (KeyError, TypeError, ValueError):  # no point, or not numbers: nothing to show
            return
        self.overlay.point(x, y, str(args.get("reason", "")))

    def _pt(self, args: dict, kx: str = "x", ky: str = "y") -> tuple[int, int]:
        if self.last is None:
            self.look()
        x, y = float(args[kx]), float(args[ky])
        if self.relative:
            x, y = x * self.last.width / 1000, y * self.last.height / 1000
        return self.last.to_screen(x, y)

    def _len(self, v, across: str) -> int:
        """A length on the screen; across is the screenshot side it is measured along: "width" or "height"."""
        v = float(v)
        if self.relative:
            v *= getattr(self.last, across) / 1000
        return round(v * self.last.scale)

    def _unlisted(self, args: dict) -> ToolResult:
        if by_name(args):
            return ToolResult(f"There is no control called {args['name']!r} on the screen now.", ok=False)
        return ToolResult(f"There is no control #{args.get('element')} in the newest list.", ok=False)

    def call(self, name: str, args: dict) -> ToolResult:
        if name not in TOOL_NAMES:
            return ToolResult(f"Unknown tool {name!r}.", ok=False)
        ex, ov = self.executor, self.overlay

        if name in ("click", "double_click", "right_click"):
            x, y = self._pt(args)
            ov.pulse(x, y)
            if name == "click":
                ex.click(x, y)
            elif name == "double_click":
                ex.click(x, y, clicks=2)
            else:
                ex.click(x, y, button="right")
            return ToolResult(f"{name} at ({args['x']}, {args['y']}).", acted=True)

        if name == "press":
            el = self.element(args)
            if el is None or self.reader is None:
                return self._unlisted(args)
            which = repr(args["name"]) if by_name(args) else f"#{args['element']}"
            try:
                self.reader.check(el)
            except uia.Stale:
                return ToolResult(f"Not pressed: {which} changed since the list was made. "
                                  "Use the new list.", acted=True, ok=False)
            x, y = el.center
            ov.pulse(x, y)
            how = self.reader.press(el)
            if how is None:  # no pattern for it: click its centre
                ex.click(x, y)
                how = "click"
            return ToolResult(f"Pressed {which} {uia.describe(el)} ({how}).", acted=True)

        if name == "drag":
            x1, y1 = self._pt(args)
            x2, y2 = self._pt(args, "x2", "y2")
            ov.move(x1, y1)
            ex.drag(x1, y1, x2, y2)
            ov.move(x2, y2)
            return ToolResult("Dragged.", acted=True)

        if name == "type_text":
            if "element" in args:
                el = self.element(args)
                if el is None or self.reader is None:
                    return ToolResult(f"There is no control #{args['element']} in the newest list.", ok=False)
                try:
                    self.reader.check(el)
                except uia.Stale:
                    return ToolResult(f"Not typed: #{args['element']} changed since the list was made. "
                                      "Use the new list.", acted=True, ok=False)
                ov.move(*el.center)
                self.reader.focus(el)
            ex.type_text(str(args["text"]))
            return ToolResult(f"Typed {len(str(args['text']))} characters.", acted=True)

        if name == "press_keys":
            keys = [str(k) for k in args["keys"]]
            ex.press(keys)
            return ToolResult(f"Pressed {'+'.join(keys)}.", acted=True)

        if name == "scroll":
            if "x" in args and "y" in args:
                x, y = self._pt(args)
                ov.move(x, y)
                ex.scroll(int(args["amount"]), x, y)
            else:
                ex.scroll(int(args["amount"]))
            return ToolResult("Scrolled.", acted=True)

        if name == "open":
            if self.same_tab and ex.go_to(str(args["target"])):
                pass
            elif args.get("app"):
                ex.open(str(args["target"]), str(args["app"]))
            else:
                ex.open(str(args["target"]))
            return ToolResult(f"Opened {args['target']}.", acted=True, slow=True)

        if name == "wait":
            self.sleep(min(max(float(args.get("seconds", 1)), 0), 10))
            return ToolResult("Waited.", acted=True)

        if name == "screenshot":
            return ToolResult("Here is the screen.", screenshot=self.look())

        if name == "point":
            el = self.element(args)
            if el is None and ("element" in args or by_name(args)):
                return self._unlisted(args)
            x, y = el.center if el is not None else self._pt(args)
            ov.point(x, y, str(args.get("label", "")))
            return ToolResult("Pointer shown.")

        if name == "annotate":
            el = self.element(args)
            if el is None and ("element" in args or by_name(args)):
                return self._unlisted(args)
            x, y = el.center if el is not None else self._pt(args)
            geom = {"x": x, "y": y}
            if el is not None:
                left, top, right, bottom = el.rect
                geom |= {"w": right - left + MARGIN, "h": bottom - top + MARGIN, "field": el.role in uia.FIELDS}
                args = {k: v for k, v in args.items() if k not in ("w", "h")}
            if "w" in args:
                geom["w"] = self._len(args["w"], "width")
            if "h" in args:
                geom["h"] = self._len(args["h"], "height")
            if "x2" in args and "y2" in args:
                geom["x2"], geom["y2"] = self._pt(args, "x2", "y2")
            ov.annotate(str(args["shape"]), geom, str(args.get("text", "")), str(args.get("color", "#ff3b6b")))
            return ToolResult("Drawn.")

        if name == "say":
            ov.say(str(args["text"]))
            return ToolResult("Shown.")

        if name == "clear_annotations":
            ov.clear()
            return ToolResult("Cleared.")

        if name == "style_captions":
            ov.style(args.get("background"), args.get("color"))
            return ToolResult("Caption style updated.")

        return ToolResult(f"Unhandled tool {name!r}.")
