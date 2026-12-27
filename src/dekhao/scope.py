"""One window only: while the user has picked a window, Dekhao sees and touches nothing else (macOS).

One `Scope` is shared by the screen capture, the control reader and the executor, so the rule holds for
the model's actions and for quick commands alike. Allowed are the picked window and the windows its app
opens afterwards (a dialog, a menu, a new document); the app's other windows stay out.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from typing import Iterable

LEAVES = [{"command", "tab"}, {"command", "space"}, {"ctrl", "space"}]  # to other apps, Spotlight, input sources
MIN_SIDE = 50  # points; smaller windows are not something a user means by "window"


class OutsideWindow(RuntimeError):
    """The action would reach beyond the picked window."""


@dataclass
class Picked:
    pid: int
    id: int
    app: str
    title: str
    others: set[int] = field(default_factory=set)  # the app's other windows when this one was picked

    @property
    def label(self) -> str:
        return f"{self.app}: {self.title}"[:60] if self.title else self.app


class Scope:
    def __init__(self, private: Iterable[str] = ()) -> None:
        self.private = tuple(private)
        self.picked: Picked | None = None

    @property
    def on(self) -> bool:
        return self.picked is not None

    def pick(self, name: str | None = None, pid: int | None = None) -> Picked:
        """Keep to the front window of the app called `name`, or of app `pid`."""
        if sys.platform != "darwin":
            raise ValueError("One window only works on a Mac for now.")
        from dekhao import mac

        windows = [w for w in mac._windows() if w["layer"] == 0 and not mac.is_own(w["pid"])
                   and min(w["bounds"]["Width"], w["bounds"]["Height"]) >= MIN_SIDE]
        if name is None:
            found = [w for w in windows if w["pid"] == pid]
        else:
            said = name.casefold()
            found = ([w for w in windows if w["app"].casefold() == said]
                     or [w for w in windows if said in w["app"].casefold()])
            apps = sorted({w["app"] for w in found})
            if len(apps) > 1:
                raise ValueError(f"Which one: {' or '.join(apps)}? Nothing has changed.")
        if not found:
            raise ValueError(f"I see no window of {name or 'that app'} on the main screen. "
                             "Open it first. Nothing has changed.")
        w = found[0]
        if mac.is_private(w["app"], self.private):
            raise ValueError(f"{w['app']} is on your private list, so Dekhao never looks at it.")
        others = {o["id"] for o in windows if o["pid"] == w["pid"] and o["id"] != w["id"]}
        self.picked = Picked(w["pid"], w["id"], w["app"], w["title"], others)
        return self.picked

    def clear(self) -> None:
        self.picked = None

    def _allowed(self, w: dict) -> bool:
        return w["pid"] == self.picked.pid and w["id"] not in self.picked.others

    def windows(self) -> list[dict]:
        """The windows Dekhao may use that are on screen now, front to back."""
        from dekhao import mac

        found = [w for w in mac._windows() if self._allowed(w)]
        if not any(w["layer"] == 0 for w in found):
            raise OutsideWindow(f"The {self.picked.app} window is closed or hidden. Bring it back, "
                                "or type “whole screen”.")
        return found

    def on_top(self) -> bool:
        """Whether the app's front window is an allowed one, whichever app has the keyboard."""
        from dekhao import mac

        front = next((w for w in mac._windows() if w["pid"] == self.picked.pid and w["layer"] == 0), None)
        return front is not None and self._allowed(front)

    def in_front(self) -> bool:
        from dekhao import mac

        return mac.front_pid() == self.picked.pid and self.on_top()

    # -- called before every action; each does nothing while the scope is off ---

    def ready(self) -> None:
        """Before a key press: the window has the keyboard, or is given it, or the action is refused."""
        if not self.on or self.in_front():
            return
        from dekhao import mac

        window = next(w for w in self.windows() if w["layer"] == 0)
        mac.raise_window(window["pid"], window["bounds"])
        if not self.in_front():
            raise OutsideWindow(f"The {self.picked.app} window is not in front, and Dekhao may use no other.")

    def keys(self, keys: list[str]) -> None:
        if self.on and any(combo <= set(keys) for combo in LEAVES):
            raise OutsideWindow(f"{'+'.join(keys)} leaves the {self.picked.app} window, the only one Dekhao may use.")
        self.ready()

    def point(self, x: int, y: int) -> None:
        """Before a click: what is on top at this point is the window."""
        if not self.on:
            return
        from dekhao import mac

        self.ready()
        top = mac.window_at(x, y)
        if top is None or not self._allowed(top):
            raise OutsideWindow(f"That point is outside the {self.picked.app} window, the only one Dekhao may use.")

    def middle(self) -> tuple[int, int]:
        """Where to scroll when no point is given: the pointer may be over another window."""
        b = next(w for w in self.windows() if w["layer"] == 0)["bounds"]
        return round(b["X"] + b["Width"] / 2), round(b["Y"] + b["Height"] / 2)

    def opening(self) -> None:
        if self.on:
            raise OutsideWindow(f"Dekhao may use only the {self.picked.app} window. "
                                "Type “whole screen” first to open something else.")
