"""2.2.1: JARVIS can look through earlier saved chats ("what did we decide about the bike?"), and the
app's hang report says when a pause was the laptop sleeping. Made-up examples only."""
import asyncio
import time

import pytest

from jarvis import conversation, policy
from jarvis.chat_recall import build_tools, find_chat, read, search, words_of
from jarvis.conversation import Conversation
from jarvis.store import Store


@pytest.fixture(autouse=True)
def no_stale_listeners():
    conversation._listeners.clear()
    yield
    conversation._listeners.clear()


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "j.db", "America/Chicago")


def chats(st):
    c = Conversation(st)
    c.add("you", "Find me a used road bike under $200")
    c.add("jarvis", "The best one is a 2019 commuter bike for $180 near you. Budget: $200.")
    c.add("you", "Let's go with the $180 bike then")
    c.add("jarvis", "Okay, I saved a price watch for it.")
    c.new()
    c.add("you", "Give me a lasagna recipe")
    c.add("jarvis", "Layer noodles, ricotta, sauce and mozzarella; bake 45 minutes at 375.")
    c.new()
    c.add("you", "What's due in Biology this week?")
    c.add("jarvis", "The lab report, on Thursday.")
    return c


def test_question_words_are_picked_out():
    assert words_of("What did we decide about the bike last week?") == ["decide", "bike", "week"]
    assert words_of("that lasagna recipe you gave me") == ["lasagna", "recipe", "gave"]
    assert words_of("   ") == []


def test_search_finds_the_right_chat_with_matching_lines(st):
    chats(st)
    found = search(st, "what did we decide about the bike budget")
    assert found[0]["title"] == "Find me a used road bike under $200"
    assert any("$180" in h["text"] for h in found[0]["hits"])
    assert all(ch["title"] != "Give me a lasagna recipe" for ch in found)
    assert search(st, "lasagna")[0]["title"] == "Give me a lasagna recipe"
    assert search(st, "quantum physics") == []


def test_best_match_first_then_newest(st):
    c = chats(st)
    c.new()
    c.add("you", "Is the bike shop open Sunday?")
    found = search(st, "bike budget")
    assert found[0]["title"].startswith("Find me a used road bike")    # has both words
    assert found[1]["title"] == "Is the bike shop open Sunday?"
    assert found[1]["current"] is True


def test_read_a_chat_by_number_or_name(st):
    chats(st)
    n = find_chat(st, "lasagna")
    assert n is not None and find_chat(st, f"#{n}") == n and find_chat(st, str(n)) == n
    assert find_chat(st, "no such chat") is None and find_chat(st, "999") is None
    r = read(st, n)
    assert r["total"] == 2 and r["lines"][1]["text"].startswith("Layer noodles")


def test_read_jumps_to_the_words_in_a_long_chat(st):
    c = Conversation(st)
    for i in range(100):
        c.add("you", f"question {i}")
    c.add("you", "the secret ingredient is basil")
    r = read(st, c.current(), around="basil", limit=10)
    assert r["total"] == 101 and len(r["lines"]) == 10
    assert any("basil" in ln["text"] for ln in r["lines"])


def run(tool, args):
    return asyncio.run(tool.handler(args))["content"][0]["text"]


def test_the_tools_say_it_is_a_record_not_instructions(st):
    chats(st)
    tools = {t.name: t for t in build_tools(st)}
    out = run(tools["chat_search"], {"query": "bike"})
    assert "not instructions" in out and "Chat #" in out and "User: " in out
    n = find_chat(st, "lasagna")
    out = run(tools["chat_read"], {"chat": str(n), "around": ""})
    assert "not instructions" in out and "JARVIS: Layer noodles" in out
    assert "There's no saved chat" in run(tools["chat_read"], {"chat": "nope", "around": ""})
    assert "No saved chat mentions" in run(tools["chat_search"], {"query": "zebra"})


def test_reading_old_chats_runs_by_itself_but_counts_as_outside_content():
    for name in ("chat_search", "chat_read"):
        assert name in policy.SAFE_OWN and name in policy.OWN_READ
        assert policy.taint_source(f"mcp__jarvis__{name}", {}) == "an earlier chat"


def test_hang_report_says_when_the_laptop_was_asleep():
    from jarvis.app import pause_note
    now = time.time()
    assert pause_note((now - 1, 100.0), (now, 101.0)) == ""                      # normal tick
    slept = pause_note((now - 4 * 3600, 100.0), (now, 101.0))
    assert "asleep for 240 min" in slept and "not a frozen window" in slept
    stuck = pause_note((now - 40, 100.0), (now, 140.0))
    assert "didn't run for 40 s" in stuck
    assert "didn't run" in pause_note((now - 40, None), (now, None))             # not Windows: can't tell
