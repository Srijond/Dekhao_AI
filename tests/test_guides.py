import json

import pytest
from conftest import FakeClient, reply, tool_call
from test_agent import make_agent

from dekhao import guides
from dekhao.elements import Element
from dekhao.tools import ToolBox

TEXT = """name: Stock
match: stock transfer, ভেসেল, ভয়েজ, vessel
site: http://127.0.0.1:8000
pages: /stock/, /gate/add/
---
1. Item: /stock/item/add/
"""
SITE = "http://127.0.0.1:8000"


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("DEKHAO_HOME", str(tmp_path))
    (tmp_path / "guides").mkdir()
    (tmp_path / "guides" / "stock.md").write_text(TEXT, encoding="utf-8")
    return tmp_path / "guides"


@pytest.fixture
def guide(folder):
    return guides.read(folder / "stock.md")


@pytest.mark.parametrize("request_, found", [
    ("Vessels kivabe kaj kore dekhaw", True),
    ("how does the STOCK  transfer work", True),
    ("ভেসেলের কাজ দেখাও", True),
    ("\u09ad\u09df\u09c7\u099c দেখাও", True),  # the same letter, stored the other way
    ("open youtube in chrome", False),
    ("show my stock", False),
    ("a subvessel", False),
])
def test_a_guide_goes_only_with_its_own_words(folder, request_, found):
    assert (guides.find(request_) is not None) is found


def test_a_broken_guide_is_left_out_and_the_rest_still_work(folder):
    (folder / "a.md").write_text("match: vessel\n---\nno site", encoding="utf-8")
    (folder / "b.md").write_bytes(b"\xff\xfe")
    assert guides.find("vessel").name == "Stock"


def test_no_guides_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("DEKHAO_HOME", str(tmp_path))
    assert guides.find("vessel") is None


@pytest.mark.parametrize("name, args, control, runs", [
    ("open", {"target": f"{SITE}/stock/item/add/"}, None, True),
    ("open", {"target": f"{SITE}/gate/add/"}, None, True),
    ("open", {"target": f"{SITE}/stock/3/delete/"}, None, False),
    ("open", {"target": f"{SITE}/stock/%2e%2e/users/"}, None, False),
    ("open", {"target": f"{SITE}/users/"}, None, False),
    ("open", {"target": "http://127.0.0.1:8000.evil.com/stock/"}, None, False),
    ("open", {"target": "terminal"}, None, False),
    ("scroll", {"amount": -5}, None, True),
    ("annotate", {"shape": "box", "element": 1}, None, True),
    ("press", {"element": 1}, 'link "Add Item"', True),
    ("click", {"x": 1, "y": 1}, 'tab "2. Shares"', True),
    ("press", {"element": 1}, 'button "Close"', True),
    ("press", {"element": 1}, 'button "Save"', False),
    ("press", {"element": 1}, 'button "+ Add Row"', False),
    ("press", {"element": 1}, 'link "Delete"', False),
    ("press", {"element": 1}, 'link "Save & Close"', False),
    ("press", {"element": 1}, 'cell "✕"', False),
    ("press", {"element": 1}, 'checkbox "Active"', False),
    ("click", {"x": 1, "y": 1}, None, False),
    ("double_click", {"x": 1, "y": 1}, 'link "Item"', False),
    ("drag", {"x": 1, "y": 1, "x2": 2, "y2": 2}, None, False),
    ("type_text", {"text": "x"}, None, False),
    ("press_keys", {"keys": ["enter"]}, None, False),
    ("press_keys", {"keys": ["mod", "s"]}, None, False),
    ("press_keys", {"keys": ["esc"]}, None, True),
])
def test_only_showing_is_allowed(guide, name, args, control, runs):
    assert (guides.refusal(guide, name, args, control) is None) is runs


def _typing():
    return reply(calls=[tool_call("c", "type_text", json.dumps({"text": "abc"}))])


def test_the_agent_gets_the_guide_once_and_cannot_type(folder, executor, overlay):
    client = FakeClient([_typing(), reply("ok"), _typing(), reply("ok")])
    agent, _ = make_agent(client, executor, overlay)
    agent.run("vessel dekhaw")
    agent.run("vessel type and save it for me")
    assert executor.calls == []
    sent = json.dumps(client.requests[-1]["messages"])
    assert sent.count("[Guide: Stock") == 1
    assert "switched off" in sent


def test_other_requests_neither_get_the_guide_nor_are_held_back(folder, executor):
    client = FakeClient([_typing(), reply("ok")])
    agent, _ = make_agent(client, executor)
    agent.run("write abc")
    assert executor.calls == [("type", "abc")]
    assert "[Guide" not in json.dumps(client.requests)


@pytest.mark.parametrize("title, typed", [("App :: Add Vessel", False), ("Notes", True)])
def test_a_follow_up_stays_locked_on_the_guides_pages(folder, executor, title, typed):
    client = FakeClient([reply("shown"), _typing(), reply("ok")])
    agent, _ = make_agent(client, executor)
    agent.toolbox.in_front = lambda: title
    agent.run("vessel dekhaw")
    agent.run("fill that in")
    assert bool(executor.calls) is typed


def test_pages_open_in_the_guides_browser(folder, executor):
    path = folder / "stock.md"
    path.write_text(TEXT.replace("---", "app: Google Chrome\n---"), encoding="utf-8")
    page = f"{SITE}/stock/"
    agent, _ = make_agent(FakeClient([reply(calls=[tool_call("a", "open", json.dumps({"target": page}))]), reply("ok")]),
                          executor)
    opened = []
    executor.open = lambda *args: opened.append(args)
    agent.run("vessel dekhaw")
    assert opened == [(page, "Google Chrome")]


def test_a_new_chat_forgets_the_guide(folder, executor):
    agent, _ = make_agent(FakeClient([reply("shown")]), executor)
    agent.run("vessel dekhaw")
    agent.reset()
    assert agent.guide is None and not agent.touring


def test_a_caption_is_left_up_before_the_next_page(folder, executor, overlay):
    text = "x" * 100
    calls = [tool_call("a", "say", json.dumps({"text": text})),
             tool_call("b", "open", json.dumps({"target": f"{SITE}/stock/"}))]
    agent, _ = make_agent(FakeClient([reply(calls=calls), reply("ok")]), executor, overlay)
    opened = []
    executor.open = lambda target: opened.append(agent.clock())
    agent.clock = agent.toolbox.clock
    agent.run("vessel dekhaw")
    assert opened[0] >= guides.reading_time(text) == 6.0
    assert overlay.calls == [("say", text), ("clear",)]


def test_marks_go_around_a_listed_control(executor, overlay):
    from conftest import make_shot

    box = ToolBox(executor, capture=make_shot, overlay=overlay)
    box.look()
    box.elements = [Element("field", "Name", True, (100, 20, 300, 50))]
    assert box.call("annotate", {"shape": "box", "element": 1, "text": "Name", "w": 5}).ok
    assert box.call("point", {"element": 1, "label": "here"}).ok
    assert not box.call("point", {"element": 9}).ok
    assert overlay.calls == [("annotate", "box", {"x": 200, "y": 35, "w": 208, "h": 38, "field": True}, "Name", "#ff3b6b"),
                             ("point", 200, 35, "here")]


def test_a_tour_keeps_to_one_tab_until_the_user_takes_over(folder, executor):
    page = json.dumps({"target": f"{SITE}/stock/"})
    calls = [reply(calls=[tool_call(str(n), "open", page)]) for n in range(3)]
    agent, _ = make_agent(FakeClient([*calls, reply("ok")]), executor)
    seen = []

    def go_to(url):
        seen.append("same tab")
        agent.hold(1)  # the user moves the mouse after this one
        return True

    executor.go_to, executor.open = go_to, lambda url: seen.append("new tab")
    agent.clock = agent.toolbox.clock
    agent.run("vessel dekhaw")
    assert seen == ["new tab", "same tab", "new tab"]


class PageReader:
    """A page whose controls appear only after a few reads."""

    def __init__(self, *pages):
        self.pages = list(pages)

    def read(self, screen):
        return self.pages.pop(0) if len(self.pages) > 1 else self.pages[0]


def _box(executor, overlay, reader):
    from conftest import FakeTime, make_shot

    time = FakeTime()
    return ToolBox(executor, capture=make_shot, overlay=overlay, sleep=time.sleep, clock=time.clock, reader=reader)


def test_a_control_is_found_by_name_once_the_page_has_loaded(executor, overlay):
    old = Element("button", "Old", True, (0, 0, 10, 10))
    page = [Element("field", "Vessel Name 2", True, (0, 0, 50, 20)), Element("field", "Vessel Name *", True, (0, 40, 50, 60))]
    box = _box(executor, overlay, PageReader([], [], page))
    box.elements = [old]
    box.find("vessel name")
    assert box.element({"name": "vessel name"}) is page[1]
    assert box.element({"element": 1}) is old  # numbers still mean the list the model was given
    assert box.call("annotate", {"shape": "box", "name": "vessel name", "text": "x"}).ok
    box.find("Nothing")
    missing = box.call("annotate", {"shape": "box", "name": "Nothing"})
    assert not missing.ok and "'Nothing'" in missing.text


def test_waits_for_the_next_page_and_not_for_ever(executor, overlay):
    box = _box(executor, overlay, None)
    titles = ["A", "A", "Loading", "B"]
    box.in_front = lambda: titles.pop(0) if len(titles) > 1 else titles[0]
    box.arrive("A", 6)
    assert titles == ["B"] and 0.5 < box.clock() < 2
    start = box.clock()
    box.arrive("B", 1)
    assert 1 <= box.clock() - start < 1.3


def test_save_cannot_be_pressed_by_its_name_either(folder, executor, overlay):
    client = FakeClient([reply(calls=[tool_call("s", "press", '{"name": "Save"}')]), reply("ok")])
    agent, _ = make_agent(client, executor, overlay)
    agent.toolbox.reader = PageReader([Element("button", "Save", True, (0, 0, 50, 20))])
    agent.run("vessel dekhaw")
    assert executor.calls == []
    assert "switched off" in json.dumps(client.requests[-1]["messages"])
