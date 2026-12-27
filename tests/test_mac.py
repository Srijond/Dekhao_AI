"""The macOS side, against a pretend Accessibility tree: no permission or display needed, on any OS."""

import pytest
from PIL import Image

from dekhao import commands, context, mac
from dekhao.elements import Element, Stale
from dekhao.screen import black_out
from dekhao.tools import ToolBox
from conftest import make_shot

SCREEN = (0, 0, 1440, 900)
PID = 42
is_browser = mac.is_browser


@pytest.fixture(autouse=True)
def no_browser(monkeypatch):
    """Which app is a browser is asked of macOS itself; other systems have nobody to ask."""
    monkeypatch.setattr(mac, "is_browser", lambda pid: False)


def ui(role, title="", rect=(0, 0, 100, 20), children=(), **more):
    el = {"AXRole": role, "AXTitle": title, "AXPosition": rect[:2],
          "AXSize": (rect[2] - rect[0], rect[3] - rect[1]), "AXChildren": list(children), **more}
    for child in children:
        child["AXParent"] = el
    return el


class FakeAX:
    def __init__(self, window=None, menubar=None, **app):
        self.tree = {"AXFocusedWindow": window, "AXMenuBar": menubar, **app}
        self.asked, self.done, self.under = [], [], None

    def app(self, pid):
        return self.tree

    def get(self, el, name):
        self.asked.append((el.get("AXSubrole"), name))
        return el.get(name)

    def many(self, el, names):
        return {n: el.get(n) for n in names}

    def at(self, x, y):
        return self.under

    def actions(self, el):
        return el.get("actions", [])

    def perform(self, el, action):
        self.done.append((el["AXTitle"], action))
        return True

    def set(self, el, name, value):
        if el is not self.tree:
            self.done.append((el["AXTitle"], name, value))
        return True


@pytest.fixture(autouse=True)
def front(monkeypatch):
    app = {"pid": PID, "name": "Mail"}
    monkeypatch.setattr(mac, "front_pid", lambda: app["pid"])
    monkeypatch.setattr(mac, "app_name", lambda pid: app["name"])
    return app


def window(*children):
    return ui("AXWindow", "Inbox", (0, 0, 800, 600), children)


def names(ax, **kw):
    return [(e.role, e.name) for e in mac.Reader(ax, **kw).read(SCREEN)]


def test_lists_the_controls_of_the_app_in_front():
    ax = FakeAX(window(ui("AXButton", AXSubrole="AXCloseButton"), ui("AXStaticText", "Hello"),
                       ui("AXTextField", AXPlaceholderValue="Search"), ui("AXRadioButton", "Drafts", AXSubrole="AXTabButton"),
                       ui("AXPopUpButton", "From", AXValue="Work")))
    assert names(ax) == [("button", "Close window"), ("field", "Search"), ("tab", "Drafts"), ("button", "From: Work")]


def test_a_control_without_a_name_goes_by_the_text_in_it():
    link = ui("AXLink", children=[ui("AXGroup", children=[ui("AXStaticText", AXValue="Read more")])])
    assert names(FakeAX(window(link))) == [("link", "Read more")]


def test_nothing_of_a_password_field_is_listed_or_read():
    secret = ui("AXTextField", "Password", AXSubrole="AXSecureTextField", AXValue="hunter2", children=[ui("AXButton", "Reveal")])
    ax = FakeAX(window(secret, ui("AXButton", "OK")))
    assert names(ax) == [("button", "OK")]
    assert not [a for a in ax.asked if a[0] == "AXSecureTextField"]


def test_private_apps_and_dekhao_itself_are_never_read(front, monkeypatch):
    ax = FakeAX(window(ui("AXButton", "Copy password")))
    front["name"] = "1Password"
    assert names(ax, private=["1password"]) == []
    front["name"] = "Electron"
    monkeypatch.setenv("DEKHAO_SHELL_PID", str(PID))
    assert names(ax) == []


def test_what_is_scrolled_out_of_sight_is_left_out():
    area = ui("AXScrollArea", rect=(0, 0, 200, 100), children=[
        ui("AXButton", "Shown", (0, 10, 50, 30)), ui("AXButton", "Below", (0, 300, 50, 320)),
        ui("AXButton", "Cut off", (0, 90, 50, 150))])
    assert names(FakeAX(window(area))) == [("button", "Shown")]


def test_a_toolbar_outside_its_window_is_still_listed():  # Chrome in full screen
    bar = ui("AXToolbar", rect=(0, 41, 1440, 87), children=[ui("AXButton", "Back", (0, 47, 40, 81))])
    assert names(FakeAX(ui("AXWindow", rect=(0, 88, 1440, 900), children=[bar]))) == [("button", "Back")]


def test_a_menu_is_read_only_while_it_is_open():
    def bar(is_open):
        item = ui("AXMenuBarItem", "File", children=[ui("AXMenu", children=[ui("AXMenuItem", "Save")])], AXSelected=is_open)
        return ui("AXMenuBar", rect=(0, 0, 1440, 24), children=[item])

    assert names(FakeAX(menubar=bar(False))) == [("menuitem", "File")]
    assert names(FakeAX(menubar=bar(True))) == [("menuitem", "File"), ("menuitem", "Save")]


def test_a_slow_app_gives_what_was_read_in_time():
    ticks = iter(i * 0.3 for i in range(100))
    ax = FakeAX(window(*[ui("AXButton", str(i)) for i in range(50)]))
    assert 0 < len(names(ax, clock=lambda: next(ticks))) < 10


def test_press_check_and_focus():
    save, row, plain, to = (ui("AXButton", "Save", actions=["AXPress"]), ui("AXRow", "Item"), ui("AXButton", "Plain"),
                            ui("AXTextField", "To"))
    ax = FakeAX(window(save, row, plain, to))
    reader = mac.Reader(ax)
    listed = {e.name: e for e in reader.read(SCREEN)}
    assert [reader.press(listed[n]) for n in ("Save", "Item", "Plain", "To")] == ["press", "select", None, "focus"]
    assert ax.done == [("Save", "AXPress"), ("Item", "AXSelected", True), ("To", "AXFocused", True)]
    reader.check(listed["Save"])
    save["AXPosition"] = (5, 5)
    with pytest.raises(Stale):
        reader.check(listed["Save"])


# -- what the review is told ---------------------------------------------------


def box(ax, executor):
    return ToolBox(executor, capture=make_shot, reader=mac.Reader(ax))


def test_a_click_is_reviewed_by_what_is_under_it(executor):
    label = ui("AXImage")
    ui("AXButton", "Send", children=[label])
    ax = FakeAX()
    ax.under = label  # an icon inside the button
    assert box(ax, executor).lands_on("click", {"x": 5, "y": 5}) == 'button "Send"'


def test_enter_is_reviewed_by_what_it_would_press(executor, front):
    delete = ui("AXButton", "Delete")
    b = box(FakeAX(ui("AXWindow", AXDefaultButton=delete), AXFocusedUIElement=ui("AXTextField", "Name")), executor)
    assert b.lands_on("press_keys", {"keys": ["Return"]}) == 'button "Delete"'
    assert b.lands_on("type_text", {"text": "yes\n"}) == 'button "Delete"'
    assert b.lands_on("type_text", {"text": "yes"}) is None
    assert b.lands_on("press_keys", {"keys": ["space"]}) is None  # Space types in a field
    b = box(FakeAX(AXFocusedUIElement=delete), executor)
    assert b.lands_on("press_keys", {"keys": ["space"]}) == 'button "Delete"'
    front["name"] = "Slack"
    assert "send" in box(FakeAX(window()), executor).lands_on("press_keys", {"keys": ["enter"]})


def test_an_app_that_does_not_answer_does_not_stop_the_task(executor):
    ax = FakeAX()
    ax.at = lambda x, y: 1 / 0
    assert box(ax, executor).lands_on("click", {"x": 5, "y": 5}) is None


# -- everyday commands ---------------------------------------------------------


@pytest.mark.parametrize("said, steps", [
    ("copy", [("press", ["command", "c"])]),
    ("zoom in", [("press", ["command", "="])]),
    ("go back", [("press", ["command", "["])]),
    ("full screen", [("press", ["ctrl", "command", "f"])]),
    ("reload", [("press", ["command", "r"])]),
    ("next tab", [("press", ["ctrl", "tab"])]),
    ("redo", [("press", ["command", "shift", "z"])]),
    ("reopen tab", [("press", ["command", "shift", "t"])]),
    ("close window", [("mac", "close_window")]),
    ("maximize", [("mac", "maximize_window")]),
    ("show the desktop", [("mac", "show_desktop")]),
    ("volume down", [("mac", "change_volume", -10)]),
    ("press delete", [("press", ["backspace"])]),
    ("write copy that", [("type", "copy that")]),
])
def test_commands_use_mac_shortcuts(monkeypatch, said, steps):
    monkeypatch.setattr(commands, "MAC", True)
    assert commands.parse(said).steps == steps


def test_no_windows_only_key_is_left_on_a_mac():
    for _, done, steps in commands.TABLE:
        for step in commands.for_mac(commands.Command(done, steps)).steps:
            assert step[0] != "press" or not {"win", "add", "subtract", "f4", "f5", "f11"} & set(step[1]), done
            assert step[0] != "mac" or callable(getattr(mac, step[1]))


def test_again_works_on_a_mac(monkeypatch):
    monkeypatch.setattr(commands, "MAC", True)
    recall = commands.Recall()
    recall.parse("louder", now=0)
    assert recall.parse("again", now=1).steps == [("mac", "change_volume", 10)]


# -- private windows -----------------------------------------------------------


def test_private_windows_are_blacked_out_on_a_retina_screen(monkeypatch):
    monkeypatch.setattr(mac, "_windows", lambda: [
        {"app": "Bitwarden", "pid": 1, "layer": 0, "bounds": {"X": 10, "Y": 10, "Width": 20, "Height": 10}},
        {"app": "Notes", "pid": 2, "layer": 0, "bounds": {"X": 50, "Y": 10, "Width": 20, "Height": 10}}])
    image = Image.new("RGB", (200, 100), "white")  # two pixels a point
    black_out(image, mac.private_rects(["bitwarden"]), {"left": 0, "top": 0, "width": 100, "height": 50})
    assert image.getpixel((30, 30)) == (0, 0, 0)
    assert image.getpixel((10, 10)) == image.getpixel((110, 30)) == (255, 255, 255)


def test_selected_text_is_not_copied_from_a_private_app(front, monkeypatch):
    monkeypatch.setattr(context.sys, "platform", "darwin")
    front["name"] = "Passwords"
    assert context.grab_selection(["Passwords"]) is None


def test_a_task_does_not_start_without_the_permissions_it_needs(mac_permissions, monkeypatch, capsys):
    from dekhao import cli

    monkeypatch.setattr(cli.sys, "platform", "darwin")
    mac_permissions.append("screen")
    assert cli.main(["run", "open notes"]) == 1
    assert "Screen Recording" in capsys.readouterr().err


def test_a_shortcut_states_its_modifiers_on_every_key():
    assert mac.shortcut_events(["command", "shift", "z"]) == [
        ("command", True, ("command",)), ("shift", True, ("command", "shift")), ("z", True, ("command", "shift")),
        ("z", False, ("command", "shift")), ("shift", False, ("command",)), ("command", False, ())]


def test_enter_in_a_dialog_that_does_not_name_its_default_button_asks_when_one_deletes(executor):
    buttons = [ui("AXButton", "Delete"), ui("AXButton", "Save")]
    lands = lambda role: box(FakeAX(ui(role, children=buttons)), executor).lands_on("press_keys", {"keys": ["enter"]})
    assert "Delete" in lands("AXSheet")
    assert lands("AXWindow") is None  # an ordinary window with a Delete button in its toolbar


def test_an_app_already_in_front_is_not_activated_again(front, monkeypatch):
    asked = []

    class Recorder(FakeAX):
        def set(self, el, name, value):
            asked.append(name)
            return True

    monkeypatch.setattr(mac, "AX", Recorder)
    monkeypatch.setattr(mac, "ACTIVATE_SECONDS", 0)
    mac.activate(PID)
    assert asked == []
    front["pid"] = 7
    mac.activate(PID)
    assert asked == ["AXFrontmost"]


def test_a_task_typed_in_the_bar_is_for_the_app_behind_it(front, monkeypatch):
    monkeypatch.setattr(context.sys, "platform", "darwin")
    monkeypatch.setenv("DEKHAO_SHELL_PID", "9")
    monkeypatch.setattr(mac, "_windows", lambda: [{"pid": 9, "layer": 1000}, {"pid": 9, "layer": 0}, {"pid": 5, "layer": 0}])
    assert context.user_app(3) == PID  # it kept its place in front
    front["pid"] = 9
    assert context.user_app(3) == 5


def test_no_modifier_is_left_held_after_typing_or_a_key(monkeypatch):
    """What macOS last saw on an event is what it takes as held."""
    pytest.importorskip("Quartz")
    import Quartz

    flags = []
    monkeypatch.setattr(Quartz, "CGEventPost", lambda tap, event: flags.append(Quartz.CGEventGetFlags(event) & 0xFF0000))
    monkeypatch.setattr(mac.time, "sleep", lambda seconds: None)
    mac.type_text("a?")
    assert flags == [0, 0, Quartz.kCGEventFlagMaskShift, 0]
    flags.clear()
    mac.shortcut(["end"])
    assert flags == [0, 0]


def test_selected_text_is_read_without_touching_the_clipboard(front, monkeypatch):
    field = ui("AXTextArea", AXSelectedText=" two words ")
    monkeypatch.setattr(mac, "AX", lambda: FakeAX(AXFocusedUIElement=field))
    monkeypatch.setattr(context.sys, "platform", "darwin")
    assert context.grab_selection() == "two words"
    field["AXSelectedText"] = ""
    assert context.grab_selection() is None
    field.update(AXSelectedText="hunter2", AXSubrole="AXSecureTextField")
    assert context.grab_selection() is None


def test_a_link_opens_in_the_app_asked_for_and_nothing_else_does(monkeypatch):
    from dekhao import actions, apps

    ran = []
    monkeypatch.setattr(actions.sys, "platform", "darwin")
    monkeypatch.setattr(actions.subprocess, "run", lambda argv, **kw: ran.append(argv))
    monkeypatch.setattr(apps, "find_app", lambda name: "/Applications/Chrome.app" if name == "chrome" else None)
    actions.Executor().open("https://youtube.com", "chrome")
    assert ran == [["open", "-a", "/Applications/Chrome.app", "https://youtube.com"]]
    for target, app in (("https://youtube.com", "nope"), ("--args", "chrome"), ("javascript:alert(1)", "chrome")):
        with pytest.raises(ValueError):
            actions.Executor().open(target, app)
    assert len(ran) == 1


@pytest.mark.parametrize("app, keys, pressed", [
    ("com.google.Chrome", ["ctrl", "l"], ["command", "l"]),
    ("com.google.Chrome", ["Ctrl", "shift", "t"], ["command", "shift", "t"]),
    ("com.google.Chrome", ["ctrl", "tab"], ["ctrl", "tab"]),  # switches tabs on a Mac too
    ("com.apple.Terminal", ["ctrl", "c"], ["ctrl", "c"]),
])
def test_windows_shortcuts_become_mac_ones_in_a_browser(front, monkeypatch, app, keys, pressed):
    AppKit = pytest.importorskip("AppKit")
    from types import SimpleNamespace

    monkeypatch.setattr(mac, "is_browser", is_browser)
    monkeypatch.setattr(AppKit, "NSRunningApplication", SimpleNamespace(
        runningApplicationWithProcessIdentifier_=lambda pid: SimpleNamespace(bundleIdentifier=lambda: app)))
    assert mac.browser_keys(keys) == pressed


def test_the_model_is_told_the_window_in_front_but_never_a_private_one(front, monkeypatch):
    monkeypatch.setattr(mac, "is_own", lambda pid: False)
    monkeypatch.setattr(mac, "window_title", lambda: "Shop :: Home - Chrome")
    assert mac.Reader(FakeAX()).title() == "Shop :: Home - Chrome"
    assert mac.Reader(FakeAX(), private=["Mail"]).title() == ""


def test_goes_to_an_address_in_the_tab_in_front_and_leaves_the_pages_own_fields_alone(front, monkeypatch):
    pressed = []
    monkeypatch.setattr(mac, "is_browser", lambda pid: True)
    page = ui("AXWebArea", "Page", children=[ui("AXTextField", "Search")])
    bar = ui("AXTextField", "Address and search bar", AXFocused=True)
    monkeypatch.setattr(mac, "shortcut", lambda keys: pressed.append(keys) or len(pressed) == 2 and bar.update(AXFocused=False))
    ax = FakeAX(window(page, ui("AXToolbar", "", children=[bar])))
    assert mac.go_to("http://localhost/orders/", ax)
    assert ax.done == [("Address and search bar", "AXFocused", True),
                       ("Address and search bar", "AXValue", "http://localhost/orders/#")]
    assert pressed == [["enter"], ["enter"]]  # the first one was lost
    assert not mac.go_to("http://localhost/", FakeAX(window(page)))  # no address field: the page is not typed into
    monkeypatch.setattr(mac, "is_browser", lambda pid: False)
    assert not mac.go_to("http://localhost/", ax)
    assert len(pressed) == 2
