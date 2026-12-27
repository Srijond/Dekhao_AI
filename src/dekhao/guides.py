"""Guides: how a program of the user's own works, written once and shown on its real pages.

A guide is a text file in the folder `guides` next to the settings:

    name: Stock module
    match: stock, warehouse transfer
    site: http://127.0.0.1:8000
    pages: /stock/
    app: Google Chrome
    ---
    What the module is for, its pages in order, and what each field means.

`app`, which may be left out, is the browser the user is signed in with. The guide goes to the model only with
a request that has one of the `match` words. While it is being shown the agent opens the guide's own pages, points
and explains. It never types, saves or deletes: that is checked here, for every action, and does not depend on what
the model decides.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

from dekhao.actions import normalize_keys
from dekhao.config import config_file
from dekhao.safety import ACTION_TOOLS, risky_control

log = logging.getLogger("dekhao.guides")

MAX_GUIDE = 20_000  # characters
SECONDS_PER_CHARACTER = 0.06  # how long a caption is left for reading
SECONDS_PER_MARK = 1.2
SHORTEST, LONGEST = 3.0, 14.0  # seconds

# While a guide is shown. Leaving a page waits until its caption has been read.
MOVES_ON = {"open", "press", "click", "scroll", "say", "clear_annotations"}
_SAFE_KEYS = {"escape", "esc", "pageup", "pagedown", "home", "end"}
_SAFE_CONTROL = re.compile(r'^(?:link|tab|cell|row)\b|^button "(?:close|cancel|×|next|previous|back)"$', re.I)
_CHANGES = re.compile(r"\b(?:save|update|add row|import from|approve|confirm|cancel voucher|log ?out)\b|[✕✖✗]", re.I)

RULES = """[The user has a written guide for this, below. Show it to them on the real pages; do not do the work.
- You can only show: typing, saving, adding rows and deleting are switched off. Never offer to do them.
- Asked how the whole thing works: go through the pages in the guide's order, from the first to the last. Asked about
  one part: show only that part. If a page needs something that does not exist yet, say so and go on to the next.
- For each page make these calls in this order: `open` with its full address (the site and the path from the guide);
  `say` with what the page is for and what must exist first, 1 or 2 short sentences; `annotate` with shape box and
  `name` (the field's name exactly as in the guide) for its 2 to 4 most important fields and then the Save button.
  An annotation's `text` tells what to put there or what it does, in at most 5 words; never just the field's name.
- For each tab inside a page: first `press` the tab by its `name`, then `say` and `annotate` for that tab. Never
  explain a tab that has not been pressed.
- Do not wait to see a page before explaining it. Put the calls for 3 pages one after another in one single turn, then
  the next 3. Each turn is slow and they are limited, so use as few as you can. Every page waits until it has loaded
  and its captions have been read, so never call `wait` or `screenshot` for that. If a mark failed, skip it.
- When a page needs something picked that only the screen shows, such as one voyage from a list, end the turn there.
- If a login page comes up instead, stop and ask the user to sign in there and to ask again.
- Take field names and rules only from the guide and the screen. If they differ, trust the screen and say so.
- Write captions and the answer in the language of the user's request: Bangla script for Bangla or romanised Bangla.
- End with the order of the steps in one or two sentences.]"""


@dataclass(frozen=True)
class Guide:
    name: str
    match: tuple[str, ...]
    site: str
    pages: tuple[str, ...]
    text: str
    app: str = ""

    def fits(self, words: str) -> bool:
        """Whether one of the guide's words starts a word of `words`; "vessel" fits "vessels" and "vessel-এর"."""
        said = _plain(words)
        return any(re.search(rf"(?<!\w){re.escape(m)}", said) for m in self.match)

    def has_page(self, address: str) -> bool:
        try:
            url, site = urlparse(address.strip()), urlparse(self.site)
        except ValueError:
            return False
        path = unquote(url.path)
        return ((url.scheme, url.netloc) == (site.scheme, site.netloc) and ".." not in path
                and any(path.startswith(p) for p in self.pages)
                and not re.search(r"/(?:api|delete|remove)(?:/|$)", path))

    def message(self) -> str:
        return f"{RULES}\n[Guide: {self.name}. Site: {self.site}]\n{self.text}"


def _plain(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def _list(value: str) -> tuple[str, ...]:
    return tuple(v for part in value.split(",") if (v := part.strip()))


def read(path: Path) -> Guide:
    head, _, text = path.read_text(encoding="utf-8").partition("\n---\n")
    fields = {k.strip().lower(): v.strip() for k, _, v in (line.partition(":") for line in head.splitlines())}
    missing = [k for k in ("match", "site", "pages") if not fields.get(k)]
    if missing or not text.strip():
        raise ValueError(f"needs {', '.join(missing) or 'a text after the line ---'}")
    if len(text) > MAX_GUIDE:
        raise ValueError(f"is longer than {MAX_GUIDE} characters")
    return Guide(fields.get("name") or path.stem, tuple(_plain(m) for m in _list(fields["match"])),
                 fields["site"].rstrip("/"), _list(fields["pages"]), text.strip(), fields.get("app", ""))


def find(request: str, folder: Path | None = None) -> Guide | None:
    """The guide for `request`, read afresh so that an edit counts at once; None when there is none."""
    folder = folder or config_file().with_name("guides")
    for path in sorted(folder.glob("*.md")):
        try:
            guide = read(path)
        except (OSError, ValueError) as e:
            log.warning("guide %s left out: %s", path.name, e)
            continue
        if guide.fits(request):
            return guide
    return None


def refusal(guide: Guide, name: str, args: dict, control: str | None, touring: bool = True) -> str | None:
    """Why an action may not run on the guide's pages, or None when it only shows something. `touring`: the
    request itself is about the guide, so other addresses are out of bounds too."""
    if name not in ACTION_TOOLS or name == "scroll":
        return None
    if name == "open":
        if not touring or guide.has_page(str(args.get("target", ""))):
            return None
        return f"Not opened: while showing this guide only its own pages open, under {guide.site}."
    if name == "press_keys" and set(normalize_keys(list(args.get("keys", [])))) <= _SAFE_KEYS:
        return None
    if name in ("press", "click") and control and _SAFE_CONTROL.search(control) \
            and not _CHANGES.search(control) and not risky_control(control):
        return None
    return ("Not done: this is a demonstration, so typing, saving and changing things are switched off. "
            "Point at it with `annotate` and say what the user would do there. "
            "To go to a page use `open`, or `press` a listed link or tab.")


def reading_time(caption: str) -> float:
    return min(max(len(caption) * SECONDS_PER_CHARACTER, SHORTEST), LONGEST)
