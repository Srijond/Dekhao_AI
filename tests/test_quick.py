"""One window only, numbers and workflows, with a pretend screen: no display or permission needed, on any OS."""

import json

import pytest

from conftest import FakeOverlay, reply
from dekhao import context, elements, mac, quick
from dekhao.actions import Executor
from dekhao.elements import Element, Stale
from dekhao.quick import Quick
from dekhao.scope import OutsideWindow, Scope
from dekhao.screen import capture
from dekhao.workflows import Workflows
from test_engine import Shell


def win(id, app, pid, layer=0, title="", box=(0, 0, 400, 300)):
    x, y, w, h = box
    return {"id": id, "app": app, "pid": pid, "layer": layer, "title": title,
            "bounds": {"X": x, "Y": y, "Width": w, "Height": h}}


@pytest.fixture
def screen(monkeypatch):
    """The windows on screen, front to back, and what was done to them."""
    state = {"windows": [win(1, "Notes", 10, title="Shopping"), win(2, "WhatsApp", 20, box=(300, 0, 400, 300)),
                         win(3, "Notes", 10, title="Diary", box=(0, 300, 400, 300))], "front": 10, "raised": []}
    monkeypatch.setattr("dekhao.scope.sys.platform", "darwin")
    monkeypatch.setattr(mac, "_windows", lambda: state["windows"])
    monkeypatch.setattr(mac, "front_pid", lambda: state["front"])
    monkeypatch.setattr(mac, "primary_screen", lambda: (0, 0, 1440, 900))
    monkeypatch.setattr(elements, "primary_screen", lambda: (0, 0, 1440, 900))
    monkeypatch.setattr(mac, "raise_window", lambda pid, bounds: state["raised"].append(pid))
    monkeypatch.setattr(context, "user_app", lambda handle: state["front"])
    monkeypatch.setattr(context, "focus_handle", lambda handle: None)
    monkeypatch.setattr(context, "dekhao_in_front", lambda: False)
    return state


# -- one window only -----------------------------------------------------------


def test_only_the_picked_window_and_what_it_opens_can_be_used(screen):
    scope = Scope()
    assert scope.pick("notes").label == "Notes: Shopping"
    screen["windows"].insert(0, win(9, "Notes", 10, layer=101))  # a menu it opened
    assert [w["id"] for w in scope.windows()] == [9, 1]  # not the Diary, not WhatsApp
    scope.point(100, 100)
    with pytest.raises(OutsideWindow):
        scope.point(600, 100)  # WhatsApp
    with pytest.raises(OutsideWindow):
        scope.point(100, 400)  # the app's other window
    with pytest.raises(OutsideWindow):
        scope.point(1000, 800)  # the desktop


def test_a_click_where_another_window_covers_the_picked_one_is_refused(screen):
    scope = Scope()
    scope.pick("notes")
    screen["windows"].insert(0, win(5, "WhatsApp", 20, box=(50, 50, 100, 100)))
    with pytest.raises(OutsideWindow):
        scope.point(100, 100)
    screen["windows"][0] = win(6, "Dock", 30, layer=20, box=(0, 0, 1440, 900))  # see-through, over everything
    scope.point(100, 100)


def test_keys_go_to_the_picked_window_or_nowhere(screen):
    scope = Scope()
    ex = Executor(scope=scope)
    scope.pick("notes")
    screen["front"] = 20  # WhatsApp took the keyboard, and raising Notes does not help
    for act in (lambda: ex.type_text("hi"), lambda: ex.press(["enter"]), lambda: ex.open("Safari")):
        with pytest.raises(OutsideWindow):
            act()
    assert screen["raised"] == [10, 10]
    screen["front"] = 10
    for keys in (["cmd", "tab"], ["command", "space"]):
        with pytest.raises(OutsideWindow):
            ex.press(keys)
    screen["windows"].reverse()  # Notes is in front, but with the Diary
    with pytest.raises(OutsideWindow):
        ex.type_text("hi")


def test_the_picture_holds_only_the_picked_window(screen, monkeypatch):
    from PIL import Image

    asked = []
    monkeypatch.setattr(mac, "window_image", lambda ids: asked.append(ids) or Image.new("RGB", (1440, 900)))
    scope = Scope()
    scope.pick("notes")
    shot = capture(1280, scope=scope)
    assert asked == [[1]] and shot.to_screen(640, 400) == (720, 450)
    screen["windows"] = [w for w in screen["windows"] if w["id"] != 1]
    with pytest.raises(OutsideWindow):  # closed: no picture at all, rather than of something else
        capture(1280, scope=scope)


def test_a_name_that_fits_no_window_or_two_apps_changes_nothing(screen):
    screen["windows"] += [win(7, "Microsoft Word", 40), win(8, "Microsoft Excel", 41)]
    scope = Scope(private=["WhatsApp"])
    for name in ("pages", "microsoft", "whatsapp"):
        with pytest.raises(ValueError):
            scope.pick(name)
    assert not scope.on


# -- the bar's commands ----------------------------------------------------------


class FakeReader:
    def __init__(self, *found):
        self.found, self.pressed, self.stale = list(found), [], False

    def read(self, screen, pid=None):
        return self.found

    def check(self, el):
        if self.stale:
            raise Stale()

    def press(self, el):
        self.pressed.append(el.name)
        return "press"


def button(name, x):
    return Element("button", name, True, (x, 0, x + 20, 20))


class Bar(Shell):
    def __init__(self, tmp_path, replies=(), **kw):
        super().__init__(replies, **kw)
        engine = self.engine
        engine.agent = engine.make_agent(engine)
        self.box = engine.agent.toolbox
        self.box.reader = FakeReader(button("Back", 0), button("Search", 50), button("Delete", 100))
        self.box.overlay = self.overlay = FakeOverlay()
        self.quick = Quick(engine, self.box, self.executor, Scope(), Workflows(tmp_path / "workflows.json"))
        engine.quick, engine.on_done, engine.modes = self.quick, self.quick.done, self.quick.modes
        engine.confirm = engine.ask

    def say(self, text):
        self.send(type="task.run", text=text)
        return self.next("finished")["answer"]


@pytest.fixture
def bar(screen, tmp_path, monkeypatch):
    monkeypatch.setattr(quick.apps, "quick_open", lambda text: ("notes", "Notes.app") if text == "open notes" else None)
    monkeypatch.setattr("dekhao.commands.MAC", False)
    return lambda replies=(), **kw: Bar(tmp_path, replies, **kw)


def test_only_and_whole_screen_from_the_bar(bar):
    shell = bar([reply("Hi.")])
    shell.engine.agent.messages.append({"role": "user", "content": "an old picture of everything"})
    assert "Only Notes" in shell.say("only notes")
    assert shell.engine.modes()["only"] == "Notes: Shopping"
    assert len(shell.engine.agent.messages) == 1  # the pictures of the whole screen are gone
    shell.say("what is this")
    assert "limits you to this window" in json.dumps(shell.client.requests[0]["messages"])
    shell.say("whole screen")
    assert not shell.quick.scope.on


@pytest.mark.parametrize("text", ["only Notes", "শুধু Notes", "use only the notes", "only this window", "sudhu notes"])
def test_ways_to_ask_for_one_window(bar, text):
    shell = bar()
    shell.say(text.replace("the notes", "notes"))
    assert shell.quick.scope.on


def test_a_mistyped_window_never_reaches_the_model(bar):
    shell = bar()
    assert "no window of" in shell.say("only Ntes")
    assert shell.client.requests == []


def test_click_a_number(bar):
    shell = bar()
    assert shell.say("show numbers").startswith("3 numbered")
    assert ("numbers", [1, 2, 3]) in shell.overlay.calls
    assert shell.say("click 2") == "Pressed Search."
    assert shell.box.reader.pressed == ["Search"]
    assert shell.overlay.calls[-2:] == [("numbers", []), ("pulse", 60, 10)]


def test_bangla_digits_and_a_number_that_is_not_there(bar):
    shell = bar()
    shell.say("show numbers")
    assert "from 1 to 3" in shell.say("click 9")
    assert shell.say("click ১") == "Pressed Back."


def test_a_risky_number_asks_first(bar):
    shell = bar()
    for ok in (False, True):
        shell.say("show numbers")
        shell.send(type="task.run", text="click 3")
        assert "Delete" in shell.next("confirm")["text"]
        shell.send(type="task.confirm", ok=ok)
        shell.next("finished")
        assert shell.box.reader.pressed == (["Delete"] if ok else [])


def test_numbers_for_a_screen_that_changed_or_ran_out_press_nothing(bar):
    shell = bar([reply("Which 2?")])
    shell.say("show numbers")
    shell.box.reader.stale = True
    assert "has changed" in shell.say("click 2")
    shell.say("show numbers")
    shell.quick.numbers_until = 0
    assert shell.say("click 2") == "Which 2?"  # an ordinary request again
    assert shell.box.reader.pressed == []


def test_learn_save_and_run_a_workflow(bar):
    shell = bar([reply("Opened the budget."), reply("Opened it again.")])
    shell.say("learn workflow সকালের কাজ")
    shell.say("open notes")
    shell.say("show numbers")
    shell.say("click 2")
    shell.say("open my budget sheet and scroll to May")
    assert "3. open my budget" in shell.say("save workflow")
    assert shell.quick.workflows.all() == {"সকালের কাজ": ["open notes", "click Search", "open my budget sheet and scroll to May"]}
    shell.executor.calls.clear()
    assert shell.say("সকালের কাজ") == "Done: সকালের কাজ, 3 steps.\n3. Opened it again."
    assert shell.executor.calls == [("open", "Notes.app")]
    assert shell.box.reader.pressed == ["Search", "Search"]
    assert "step 3 of 3" in json.dumps(shell.client.requests[1]["messages"])


def test_what_failed_is_not_learned_and_a_step_can_be_taken_out(bar):
    shell = bar()
    shell.say("learn workflow x-ray")
    shell.say("only Ntes")
    shell.say("scroll down")
    shell.say("open notes")
    assert shell.say("undo last step") == "Took out: open notes"
    shell.say("save workflow")
    assert shell.quick.workflows.all() == {"x-ray": ["scroll down"]}


def test_a_workflow_stops_at_the_step_that_fails(bar):
    shell = bar([reply("FAILED: you are signed out.")])
    shell.quick.workflows.save("mail", ["read my mail", "open notes"])
    assert shell.say("run workflow mail") == "Stopped at step 1 of 2 (read my mail). you are signed out."
    assert shell.executor.calls == []


def test_stop_ends_a_workflow_between_steps(bar):
    shell = bar()
    shell.quick.workflows.save("two", ["scroll down", "scroll up"])
    shell.quick._settle = lambda slow: shell.send(type="task.stop")
    assert shell.say("two") == "Stopped before step 2 of 2."
    assert len(shell.executor.calls) == 1


def test_a_risky_button_in_a_workflow_still_goes_through_the_model(bar):
    shell = bar([reply("I left it.")])
    shell.quick.workflows.save("tidy", ["click Delete"])
    shell.say("tidy")
    assert shell.box.reader.pressed == [] and len(shell.client.requests) == 1


def test_a_workflow_cannot_take_the_name_of_a_command(bar):
    shell = bar()
    for name in ("scroll down", "whole screen", "open notes", "only notes", "5"):
        assert "already a command" in shell.say(f"learn workflow {name}")
    assert shell.quick.learning is None


def test_a_broken_workflows_file_breaks_only_workflows(bar, tmp_path):
    (tmp_path / "workflows.json").write_text("{oops")
    shell = bar()
    assert shell.say("scroll down") == "Scrolled down."
    assert "Could not use" in shell.say("workflows")
    assert (tmp_path / "workflows.json").read_text() == "{oops"


def test_nothing_is_typed_until_the_bar_has_let_go_of_the_keyboard(bar):
    shell = bar()
    shell.engine.aside_seconds = 5
    shell.send(type="task.run", text="type: hello")
    shell.next("working")
    assert shell.executor.calls == []
    shell.send(type="bar.aside")
    assert shell.next("finished")["answer"] == "Typed “hello”."
    assert shell.executor.calls == [("type", "hello")]


def test_numbers_go_away_when_the_user_moves_on(bar):
    shell = bar()
    shell.say("show numbers")
    shell.say("scroll down")
    assert shell.overlay.calls[-1] == ("numbers", []) and not shell.quick.numbers


def test_open_a_site_in_the_browser_the_user_names(bar, monkeypatch):
    monkeypatch.setattr(quick.apps, "find_app", lambda name: "Chrome.app" if name == "chrome" else None)
    shell = bar()
    shell.executor.open = lambda *a: shell.executor.calls.append(a)
    assert shell.say("open youtube in chrome") == "Opened youtube in chrome."
    assert shell.executor.calls == [("https://www.youtube.com", "chrome")]
