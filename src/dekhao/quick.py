"""What the bar does at once, without the model: open an app, everyday commands, press a named control,
keep to one window, number the controls, and learn and play workflows."""

from __future__ import annotations

import logging
import re
import time
from typing import Any, Callable

from dekhao import apps, commands, elements, safety
from dekhao import context as ctx
from dekhao.scope import Scope
from dekhao.workflows import MAX_NAME, MAX_STEPS, Learning, Workflows, numbered

log = logging.getLogger("dekhao.quick")

NUMBERS_SECONDS = 30.0  # how long the numbers stay on screen, and "click 2" means the second of them
BANGLA_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")


def _said(*phrases: str) -> re.Pattern:
    return re.compile(rf"^(?:please\s+)?(?:{'|'.join(phrases)})[\s.!]*$", re.I)


ONLY = _said(r"(?:use |see |look at )?only (?:use |see |look at )?(?P<app>\S+(?: \S+){0,3}?)(?: window| app)?",
             r"(?:শুধু|শুধুমাত্র|shudhu|sudhu|shudu)\s+(?P<app_bn>\S+(?: \S+){0,3}?)(?: window| app)?",
             r"(?P<this>use this window|(?:just )?this window(?: only)?|one window only)")
THIS = {"this", "this one", "it", "এই", "এটা", "এইটা", "ei", "eita", "ata", "eta"}
WHOLE = _said(r"(?:use |see |show )?(?:the )?(?:whole|entire) screen", r"(?:use |see )?all windows",
              r"(?:পুরো|সব|puro|shob|sob) (?:screen|স্ক্রিন|window|উইন্ডো)")
SHOW_NUMBERS = _said(r"(?:show |put )?numbers", r"number the buttons", r"(?:নম্বর|number|nombor) (?:দেখাও|dekhao)")
HIDE_NUMBERS = _said(r"(?:hide|clear|remove) (?:the )?numbers")
CLICK_NUMBER = _said(r"(?:click|press|tap|choose|select)?\s*(?:on )?(?:number )?#?(?P<n>\d{1,3})(?: (?:চাপো|chapo))?")
LEARN = _said(r"(?:learn|new|teach|record)(?: an?)? workflow:? (?P<name>.+?)", r"workflow (?:শেখো|shekho):? (?P<name_bn>.+?)")
SAVE = _said(r"(?:save|finish)(?: the| this)? workflow", r"workflow (?:সেভ|save)(?: করো| koro)?")
CANCEL = _said(r"(?:cancel|discard|stop learning)(?: the| this)?(?: workflow)?")
UNDO = _said(r"(?:undo|remove|delete)(?: the)? last step", r"undo step")
REVIEW = _said(r"(?:review|show)(?: the| this)? workflow")
LIST = _said(r"(?:list |show |my )?(?:my |the )?workflows")
DELETE = _said(r"(?:delete|forget|remove) workflow:? (?P<name>.+?)")
PLAY = _said(r"(?:run |play |start )?workflow:? (?P<name>.+?)")

STEP_NOTE = ("\n[This is step {n} of {of} of a workflow the user saved. The steps before it are done and right: "
             "leave what they did, and undo nothing. Do only this step, and do it now even if it was done before: "
             "the user runs the workflow again to have it done again. If you cannot finish it, "
             "or need the user, begin your reply with FAILED: and say why.]")


class Reply(str):
    """An answer for the bar. `step` is the sentence that does the same again, for a workflow being learned."""

    step: str | None = None
    failed = False
    slow = False  # what it did can take seconds to show, such as an app starting

    def __new__(cls, text: str, step: str | None = None, failed: bool = False, slow: bool = False) -> "Reply":
        self = super().__new__(cls, text)
        self.step, self.failed, self.slow = step, failed, slow
        return self


def failed(text: str) -> Reply:
    return Reply(text, failed=True)


STARTED = Reply("")  # the command goes on in the background and reports when it is done


class Quick:
    def __init__(self, engine, toolbox, executor, scope: Scope, workflows: Workflows | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.engine, self.toolbox, self.executor, self.scope = engine, toolbox, executor, scope
        self.workflows = workflows or Workflows()
        self.clock = clock
        self.recall = commands.Recall()
        self.learning: Learning | None = None
        self.numbers: dict[int, elements.Element] = {}
        self.numbers_until = 0.0
        self.numbers_pid: int | None = None

    def __call__(self, text: str) -> str | None:
        if not CLICK_NUMBER.match(text.strip().translate(BANGLA_DIGITS)):
            self._clear_numbers()  # the user moved on, and the screen is about to change
        for part in (self._window, self._workflow, self._number):
            answer = part(text)
            if answer is not None:
                return answer
        action = self._everyday(text)
        if action is None:
            return None
        self.engine.run_job(action)  # not here: the bar has the keyboard until it steps aside for a job
        return STARTED

    # -- what the bar shows ----------------------------------------------------

    def modes(self) -> dict:
        learning = self.learning and {"name": self.learning.name, "steps": len(self.learning.steps)}
        return {"only": self.scope.picked.label if self.scope.on else None, "learning": learning}

    def _tell(self) -> None:
        self.engine.emit({"type": "modes", **self.modes()})

    def _app(self) -> int | None:
        """The app a command is for: the picked window's, or the one in front or behind the bar."""
        return self.scope.picked.pid if self.scope.on else ctx.user_app(self.engine.context.get("handle"))

    # -- one window only ---------------------------------------------------------

    def _window(self, text: str) -> Reply | None:
        text = text.strip()
        if WHOLE.match(text):
            self.scope.clear()
            self._clear_numbers()
            self._tell()
            return Reply("Dekhao can see the whole screen again.", step=text)
        match = ONLY.match(text)
        if match is None:
            return None
        name = match["app"] or match["app_bn"]
        this = match["this"] or name.casefold() in THIS
        try:
            picked = self.scope.pick(pid=ctx.user_app(self.engine.context.get("handle"))) if this else self.scope.pick(name)
        except ValueError as e:
            return failed(str(e))
        self._clear_numbers()
        if self.engine.job is None:  # the conversation so far holds pictures of the whole screen
            self.engine.new_chat({})
        elif self.engine.agent is not None:
            self.engine.agent.reset()
        self._tell()
        return Reply(f"Only {picked.label} from now on. Dekhao can't see or click anything else.",
                     step=f"only {picked.app}")

    # -- numbers -----------------------------------------------------------------

    def _number(self, text: str) -> Reply | None:
        text = text.strip()
        if SHOW_NUMBERS.match(text):
            return self._show_numbers()
        if HIDE_NUMBERS.match(text):
            self._clear_numbers()
            return Reply("Numbers hidden.")
        match = CLICK_NUMBER.match(text.translate(BANGLA_DIGITS))
        if match is None or not self.numbers or self.clock() > self.numbers_until:
            return None  # with no numbers on screen "click 2" can be a calculator's key
        el = self.numbers.get(int(match["n"]))
        if el is None:
            return failed(f"There is no number {int(match['n'])}. They go from 1 to {len(self.numbers)}.")
        pid = self.numbers_pid
        self._clear_numbers()
        self.engine.run_job(lambda: self._press(el, pid))
        return STARTED

    def _show_numbers(self) -> Reply:
        reader = self.toolbox.reader
        if reader is None:
            return failed("This system gives no list of buttons to number.")
        pid = self._app()
        try:
            listed = reader.read(elements.primary_screen(), pid) if pid else reader.read(elements.primary_screen())
        except Exception:
            log.warning("could not read the controls on screen", exc_info=True)
            listed = []
        found = list({el.center: el for el in listed if el.enabled}.values())
        self._clear_numbers()
        if not found:
            return failed("This app names no buttons, so there is nothing to number.")
        self.numbers = dict(enumerate(found, 1))
        self.numbers_pid, self.numbers_until = pid, self.clock() + NUMBERS_SECONDS
        self.toolbox.overlay.numbers([{"n": n, "x": el.rect[0], "y": el.rect[1]} for n, el in self.numbers.items()],
                                     NUMBERS_SECONDS)
        return Reply(f"{len(found)} numbered. Type “click” and a number.")

    def _clear_numbers(self) -> None:
        if self.numbers:
            self.toolbox.overlay.numbers([], 0)
        self.numbers = {}

    def _press(self, el: elements.Element, pid: int | None) -> Reply:
        """Press a numbered control, on the engine's job thread: a risky one asks first."""
        what, reader = elements.describe(el), self.toolbox.reader
        if self.engine.cfg.confirm_all_actions or safety.risky_control(what):
            if not self.engine.confirm(f"press {what}"):
                return failed(f"Not pressed: {el.name or el.role}.")
        try:
            ctx.focus_handle(pid)
            self.scope.ready()
            reader.check(el)
            step = None
            if el.name and elements.match(f"click {el.name}", reader.read(elements.primary_screen())) == el:
                step = f"click {el.name}"
            self._do_press(el)
        except elements.Stale:
            return failed("The screen has changed since the numbers were shown. Type “show numbers” again.")
        except Exception as e:
            return failed(f"Could not press {el.name or el.role}: {e}")
        note = "" if step or not self.learning else " Not kept as a step: its name is not unique here."
        return Reply(f"Pressed {el.name or el.role}.{note}", step=step)

    def _do_press(self, el: elements.Element) -> None:
        x, y = el.center
        self.toolbox.overlay.pulse(x, y)
        if self.toolbox.reader.press(el) is None:
            self.executor.click(x, y)

    # -- workflows -----------------------------------------------------------------

    def _workflow(self, text: str) -> Reply | None:
        try:
            return self._workflow_command(text.strip())
        except (OSError, ValueError, AttributeError) as e:
            log.exception("workflows.json")
            return failed(f"Could not use your saved workflows: {e}")

    def _workflow_command(self, text: str) -> Reply | None:
        learning = self.learning
        if match := LEARN.match(text):
            return self._learn((match["name"] or match["name_bn"]).strip(" “”\"'"))
        if learning is not None:
            if SAVE.match(text):
                if not learning.steps:
                    return failed("There are no steps yet. Do something first, or type “cancel workflow”.")
                self.workflows.save(learning.name, learning.steps)
                self._learned()
                return Reply(f"Saved. Type “{learning.name}” to run it:\n{numbered(learning.steps)}")
            if CANCEL.match(text):
                self._learned()
                return Reply(f"“{learning.name}” was not saved.")
            if UNDO.match(text):
                if not learning.steps:
                    return failed("There are no steps yet.")
                gone = learning.steps.pop()
                self._tell()
                return Reply(f"Took out: {gone}")
            if REVIEW.match(text):
                return Reply(numbered(learning.steps) or "No steps yet.")
        elif SAVE.match(text):
            return failed("Nothing is being learned. Start with “learn workflow” and a name.")
        if LIST.match(text):
            names = self.workflows.all()
            return Reply("\n".join(f"{n} ({len(s)} steps)" for n, s in names.items())
                         or "No workflows yet. Start with “learn workflow” and a name.")
        if match := DELETE.match(text):
            name = match["name"].strip()
            return Reply(f"Deleted “{name}”.") if self.workflows.delete(name) else failed(f"No workflow is called “{name}”.")
        match = PLAY.match(text)
        try:
            found = self.workflows.find(match["name"] if match else text)
        except (OSError, ValueError, AttributeError):
            if match:
                raise
            return None  # an unreadable file must not stop everything else the user types
        if found is None:
            return failed(f"No workflow is called “{match['name']}”.") if match else None
        if learning is not None:
            return failed("Save or cancel the workflow you are teaching first.")
        self._clear_numbers()
        self.engine.run_job(lambda: self._play(*found))
        return STARTED

    def _learn(self, name: str) -> Reply:
        if self.learning is not None:
            return failed(f"“{self.learning.name}” is still being learned. Save or cancel it first.")
        if not name or len(name) > MAX_NAME:
            return failed(f"Give it a name of up to {MAX_NAME} characters.")
        taken = (ONLY, WHOLE, SHOW_NUMBERS, HIDE_NUMBERS, CLICK_NUMBER, SAVE, CANCEL, UNDO, REVIEW, LIST, DELETE, PLAY)
        if any(p.match(name) for p in taken) or commands.parse(name) or apps.quick_open(name):
            return failed(f"“{name}” is already a command. Choose another name.")
        self.learning = Learning(name)
        self._tell()
        again = " It replaces the one you have." if self.workflows.find(name) else ""
        return Reply(f"Learning “{name}”.{again} Give me the steps one at a time, then type “save workflow”.")

    def _learned(self) -> None:
        self.learning = None
        self._tell()

    def done(self, step: str) -> None:
        """Something the user asked for went well: it is the next step of a workflow being learned."""
        if self.learning is None:
            return
        if len(self.learning.steps) >= MAX_STEPS:
            self.engine.emit({"type": "error", "text": f"Not kept: a workflow has at most {MAX_STEPS} steps."})
            return
        self.learning.steps.append(step)
        self._tell()

    def _play(self, name: str, steps: list[str]) -> Reply:
        """Every step in turn, on the engine's job thread; the first that fails ends it."""
        engine, said = self.engine, []
        for n, step in enumerate(steps, 1):
            if not engine.job_goes_on():
                return failed(f"Stopped before step {n} of {len(steps)}.")
            engine.emit({"type": "status", "text": f"Step {n} of {len(steps)}: {step}"})
            try:
                self.toolbox.look()
            except Exception:  # only to notice below when the screen has settled
                log.warning("no picture before the step", exc_info=True)
            ctx.focus_handle(self._app())
            answer = self._window(step)
            if answer is None and (action := self._everyday(step)) is not None:
                answer = action()
            if answer is None:
                answer = self._ask_model(step + STEP_NOTE.format(n=n, of=len(steps)))
                said.append(f"{n}. {answer}")  # shown at the end: the model may have done less than the step says
            if answer.failed:
                return failed(f"Stopped at step {n} of {len(steps)} ({step}). {answer}")
            if n < len(steps):
                self._settle(answer.slow)
        return Reply("\n".join([f"Done: {name}, {len(steps)} {'step' if len(steps) == 1 else 'steps'}.", *said]))

    def _settle(self, slow: bool) -> None:
        from dekhao.tools import APP_START

        try:
            self.toolbox.settle(*((APP_START + 1, APP_START) if slow else (self.engine.cfg.settle_seconds,)))
        except Exception:
            self.toolbox.sleep(1.0)

    def _ask_model(self, text: str) -> Reply:
        answer = self.engine.run_agent(text)
        if answer is None:
            return failed("Choose a model in Settings first.")
        if not self.engine.job_goes_on():
            return failed("You stopped it.")
        if answer.startswith("I hit my step limit"):
            return failed(answer)
        if answer.lstrip().upper().startswith("FAILED"):
            return failed(answer.lstrip()[len("FAILED"):].lstrip(" :"))
        return Reply(answer)

    # -- everyday commands ----------------------------------------------------------

    def _everyday(self, text: str) -> Callable[[], Reply] | None:
        """Opening an app, an everyday command or a press by name, ready to be done; None when it is none of them."""
        if self.engine.cfg.confirm_all_actions:
            return None
        hit = apps.quick_open(text)
        if hit is not None:
            return lambda: self._open(text, *hit)
        site = apps.open_site(text)
        if site is not None:
            return lambda: self._open(text, text.split(maxsplit=1)[1], *site)
        command = self.recall.parse(text, self.clock())
        if command is not None:
            return lambda: self._command(text, command)
        el = self._named(text)
        return None if el is None else lambda: self._press_named(text, el)

    def _open(self, text: str, name: str, *target: str) -> Reply:
        self.engine.emit({"type": "tool", "text": f"open({name})"})
        try:
            self.executor.open(*target)
        except Exception as e:
            return failed(f"Could not open {name}: {e}")
        return Reply(f"Opened {name}.", step=text, slow=True)

    def _command(self, text: str, command: commands.Command) -> Reply:
        self.engine.emit({"type": "tool", "text": command.done})
        try:
            commands.run(command, self.executor)
        except Exception as e:
            return failed(f"Could not do that: {e}")
        return Reply(command.done, step=text)

    def _named(self, text: str) -> elements.Element | None:
        """"Click Save", "open the File menu": the one control on screen with that name, unless it is a risky one."""
        reader = self.toolbox.reader
        if reader is None or elements.SAID.match(text.strip()) is None:
            return None
        screen, handle = elements.primary_screen(), self._app()
        try:  # the app in front; when that is Dekhao's own bar, the app it was summoned over
            listed = reader.read(screen) or (reader.read(screen, handle) if handle else [])
        except Exception:
            log.warning("could not read the controls on screen", exc_info=True)
            return None
        el = elements.match(text, listed)
        return None if el is None or safety.risky_control(elements.describe(el)) else el  # the model asks first

    def _press_named(self, text: str, el: elements.Element) -> Reply:
        self.engine.emit({"type": "tool", "text": f"press {elements.describe(el)}"})
        try:
            self.scope.ready()
            self._do_press(el)
        except Exception as e:
            return failed(f"Could not press {el.name}: {e}")
        return Reply(f"Pressed {el.name}.", step=text)


def step_of(answer: Any) -> str | None:
    return getattr(answer, "step", None)
