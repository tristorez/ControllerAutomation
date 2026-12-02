"""The Help page and the help assistant.

No test reaches the AI service: every call goes through the real client to a stand-in for the
service, which answers from a script and keeps what it was sent. What is sent is then checked
for what must never be in it (the key, the month's figures), and what each call cost for the
day's dollar.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sys
from decimal import Decimal
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from monthend import helpbot  # noqa: E402

KEY = "sk-ant-test-KEY-4471-882-DO-NOT-SEND"
TODAY = dt.date(2026, 12, 1)
MARKER = "31415.92"            # a figure that is only in the month's memory, never in the tool's own files


# --------------------------------------------------------------------------- the stand-in service


def _text(text: str, stop: str = "end_turn", usage: dict | None = None) -> dict:
    return {"content": [{"type": "text", "text": text}], "stop_reason": stop, "usage": usage or {}}


def _look_up(*calls: tuple[str, dict], usage: dict | None = None) -> dict:
    return {"content": [{"type": "tool_use", "id": f"toolu_{index}", "name": name, "input": arguments}
                        for index, (name, arguments) in enumerate(calls)],
            "stop_reason": "tool_use", "usage": usage or {}}


class Service:
    """Answers each request with the next scripted reply, and keeps every request as it was sent."""

    def __init__(self, *replies: dict, status: int = 200, error: dict | None = None):
        self.replies = list(replies)
        self.status, self.error = status, error
        self.requests: list[dict] = []
        self.bodies: list[str] = []

    def handle(self, request):
        import httpx2

        body = request.content.decode("utf-8")
        self.bodies.append(body)
        self.requests.append(json.loads(body))
        if self.status != 200:
            return httpx2.Response(self.status, json=self.error or {})
        reply = self.replies.pop(0)
        usage = {"input_tokens": 1000, "output_tokens": 200, "cache_creation_input_tokens": 0,
                 "cache_read_input_tokens": 0} | reply["usage"]
        return httpx2.Response(200, json={
            "id": f"msg_{len(self.requests)}", "type": "message", "role": "assistant", "model": helpbot.MODEL,
            "content": reply["content"], "stop_reason": reply["stop_reason"], "stop_sequence": None, "usage": usage})

    def client(self):
        import anthropic
        import httpx2

        return anthropic.Anthropic(api_key=KEY, max_retries=0,
                                   http_client=httpx2.Client(transport=httpx2.MockTransport(self.handle)))


@pytest.fixture()
def here(tmp_path, monkeypatch):
    """This computer, for one test: its own settings folder and memory, the AI reader on, a key, the assistant on."""
    monkeypatch.setenv("MONTHEND_SETTINGS_FOLDER", str(tmp_path / "settings"))
    monkeypatch.setenv("MONTHEND_WORKSPACE", str(tmp_path / "memory"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setenv(helpbot.ASSISTANT_SWITCH, "1")
    monkeypatch.delenv("MONTHEND_USE_AI", raising=False)
    helpbot._unsaved.clear()
    yield tmp_path
    helpbot._unsaved.clear()


def _ask(service: Service, question: str, conversation: helpbot.Conversation | None = None):
    conversation = conversation or helpbot.Conversation()
    return helpbot.ask(conversation, question, client=service.client(), today=TODAY), conversation


# --------------------------------------------------------------------------- switches: nothing is sent unless all three hold


def test_the_assistant_is_on_where_nothing_is_saved(here, monkeypatch):
    """The user's call, 2026-12-01: the assistant starts switched on. A new computer has no setting saved."""
    monkeypatch.delenv(helpbot.ASSISTANT_SWITCH)
    assert not (here / "settings" / ".env").exists()
    assert helpbot.assistant_switched_on() and helpbot.readiness().ready
    service = Service(_text("Use Fix it, then Add the invoice."))
    reply, _ = _ask(service, "How do I add an invoice?")
    assert reply.text == "Use Fix it, then Add the invoice." and len(service.requests) == 1


@pytest.mark.parametrize("value", ["0", "off", "no", "false"])
def test_switched_off_on_this_computer_it_stays_off_after_an_update_and_sends_nothing(here, monkeypatch, value):
    """A computer where someone switched it off, in this version or an earlier one, keeps it off."""
    monkeypatch.delenv(helpbot.ASSISTANT_SWITCH)
    (here / "settings").mkdir()
    (here / "settings" / ".env").write_text(f"{helpbot.ASSISTANT_SWITCH}={value}\n", encoding="utf-8")
    service = Service(_text("never sent"))
    ready = helpbot.readiness()                                 # reads this computer's settings file
    assert not ready.ready and ready.can_turn_on and "switched off" in ready.why
    with pytest.raises(helpbot.Paused, match="switched off"):
        _ask(service, "How do I add an invoice?")
    assert service.requests == []

    path = helpbot.save_assistant_switch(True)                  # its window's button, or Set up
    assert path == here / "settings" / ".env"
    assert f"{helpbot.ASSISTANT_SWITCH}=1" in path.read_text(encoding="utf-8")
    assert helpbot.readiness().ready
    helpbot.save_assistant_switch(False)                        # and Set up's switch, the other way
    assert f"{helpbot.ASSISTANT_SWITCH}=0" in path.read_text(encoding="utf-8")
    assert not helpbot.readiness().ready


@pytest.mark.parametrize("value", ["0", "off"])
def test_with_the_ai_reader_off_the_assistant_is_off_too_and_cannot_be_turned_on_from_its_window(here, monkeypatch,
                                                                                                  value):
    monkeypatch.delenv(helpbot.ASSISTANT_SWITCH)               # on, as it starts
    monkeypatch.setenv("MONTHEND_USE_AI", value)
    service = Service(_text("never sent"))
    ready = helpbot.readiness()
    assert not ready.ready and not ready.can_turn_on and "AI reader is switched off" in ready.why
    with pytest.raises(helpbot.Paused, match="AI reader"):
        _ask(service, "What does Fix it do?")
    assert service.requests == []


def test_with_no_key_nothing_is_sent(here, monkeypatch):
    monkeypatch.delenv(helpbot.ASSISTANT_SWITCH)               # on, as it starts
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    service = Service(_text("never sent"))
    with pytest.raises(helpbot.Paused, match="No AI key"):
        _ask(service, "What does Fix it do?")
    assert service.requests == []


# --------------------------------------------------------------------------- what is sent


def test_a_question_is_answered_with_haiku_the_guides_in_a_cached_prefix_and_low_effort(here):
    service = Service(_text("Choose **Fix it**, then **Add the invoice**."))
    reply, conversation = _ask(service, "How do I add an invoice that came late?")
    assert reply.text == "Choose **Fix it**, then **Add the invoice**."
    request = service.requests[0]
    assert request["model"] == "claude-haiku-5-5"
    assert request["output_config"] == {"effort": "low"}
    assert request["cache_control"] == {"type": "ephemeral"}            # the conversation so far
    instructions, guides = request["system"]
    assert guides["cache_control"] == {"type": "ephemeral"}              # the instructions, tools and guides
    assert "<guide path=\"docs/HELP.md\">" in guides["text"] and "<guide path=\"docs/RULES.md\">" in guides["text"]
    assert "docs/HANDOVER.md" not in guides["text"]                      # merged into Help, 2026-12-01
    listed = guides["text"].split("<files>")[1].splitlines()
    assert any(line.startswith("app/ui.py (") for line in listed)
    assert not any(line.startswith(("tests/", "September", "deliverables", ".")) for line in listed)
    assert [tool["name"] for tool in request["tools"]] == ["read_file", "search_files"]
    assert "tool_choice" not in request
    assert conversation.shown == [("user", "How do I add an invoice that came late?"), ("assistant", reply.text)]


def test_without_the_assumptions_the_assistant_answers_from_the_other_guides(tmp_path, here):
    """The copy of the tool that is sent has no docs/ASSUMPTIONS.md (kept on main only, the user's decision of
    2026-12-02). A guide that is not there is left out: the prompt is made, with the others, and a question goes."""
    root = tmp_path / "tool"
    for name, text in (("README.md", "# The tool\n"), ("docs/HELP.md", "# Help\n"), ("docs/RULES.md", "# Rules\n"),
                       ("app/ui.py", "print('ui')\n")):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    assert "docs/ASSUMPTIONS.md" in helpbot.GUIDES and not (root / "docs" / "ASSUMPTIONS.md").exists()
    files = helpbot.tool_files(root)
    _, guides = helpbot.system_prompt(files)
    assert all(f'<guide path="{name}">' in guides["text"] for name in ("docs/HELP.md", "docs/RULES.md", "README.md"))
    assert "ASSUMPTIONS" not in guides["text"]
    service = Service(_text("Use Fix it."))
    real = helpbot.tool_files
    try:
        helpbot.tool_files = lambda root_=root: real(root_)
        reply, _ = _ask(service, "What does Fix it do?")
    finally:
        helpbot.tool_files = real
    assert reply.text == "Use Fix it." and "ASSUMPTIONS" not in service.bodies[0]


def test_the_prompt_stays_in_haikus_lower_price_band():
    """Haiku's price is five times higher for a prompt over 100,000 tokens. A token is about 3.5 characters."""
    prompt = helpbot.system_prompt(helpbot.tool_files())
    characters = sum(len(block["text"]) for block in prompt) + len(json.dumps(helpbot.TOOLS))
    assert characters < 200_000, characters                              # about 57,000 tokens at most


def test_a_second_question_reads_the_first_from_the_cache_and_costs_less(here):
    """The instructions and guides are byte for byte the same on every question, and the conversation is only added
    to, so the service can serve both from its cache. The cost is counted from what the service reports."""
    first_usage = {"input_tokens": 40, "cache_creation_input_tokens": 30_000, "cache_read_input_tokens": 0,
                   "output_tokens": 300}
    second_usage = {"input_tokens": 60, "cache_creation_input_tokens": 400, "cache_read_input_tokens": 30_000,
                    "output_tokens": 300}
    service = Service(_text("Use **Fix it**.", usage=first_usage), _text("Yes, the same way.", usage=second_usage))
    first, conversation = _ask(service, "How do I add a late invoice?")
    second, conversation = _ask(service, "And a credit note?", conversation)

    one, two = service.requests
    assert one["system"] == two["system"] and one["tools"] == two["tools"]
    assert two["messages"][:len(one["messages"])] == one["messages"]      # added to, never rewritten
    assert two["messages"][-1] == {"role": "user", "content": "And a credit note?"}
    # Writing 30,000 tokens to the cache, then reading them: Haiku 5.5 at $0.10 and $0.50 a million.
    assert first.cost == Decimal("0.000004") + Decimal("0.00375") + Decimal("0.00015")
    assert second.cost == Decimal("0.000006") + Decimal("0.00005") + Decimal("0.0003") + Decimal("0.00015")
    assert second.cost < first.cost / 7
    assert helpbot.spent_today(TODAY) == first.cost + second.cost
    assert conversation.prompt_tokens == 30_460


def test_the_assistant_looks_up_the_tools_own_files_and_answers(here):
    service = Service(_look_up(("search_files", {"text": "Add the updated ledger export"}),
                               ("read_file", {"path": "docs/HELP.md", "start_line": 1, "end_line": 3})),
                      _text("Book the entries, then **Add the updated ledger export**."))
    reply, conversation = _ask(service, "What do I do with the bank fees?")
    assert reply.text.startswith("Book the entries")
    results = service.requests[1]["messages"][-1]["content"]
    assert [result["tool_use_id"] for result in results] == ["toolu_0", "toolu_1"]
    assert "monthend/fixes.py:" in results[0]["content"]
    assert results[1]["content"].startswith("docs/HELP.md, lines 1 to 3 of ")
    assert "1: # Help" in results[1]["content"]
    assert len(conversation.messages) == 4         # question, look-up, results, answer: kept for the next question


def test_haikus_thinking_is_sent_back_as_it_came_and_never_shown(here):
    """Live Haiku 5.5 (2026-12-01) put thinking blocks before its look-ups and answers; the stand-in had not."""
    thinking = {"type": "thinking", "thinking": "The guide covers this.", "signature": "c2lnbmF0dXJl"}
    look_up = _look_up(("read_file", {"path": "docs/HELP.md", "start_line": 1, "end_line": 3}))
    look_up["content"].insert(0, thinking)
    answer = _text("Use **Fix it**.")
    answer["content"].insert(0, thinking | {"thinking": "Now answer."})
    service = Service(look_up, answer, _text("Yes."))
    reply, conversation = _ask(service, "What does Fix it do?")
    assert reply.text == "Use **Fix it**." and "guide covers" not in reply.text
    sent_back = service.requests[1]["messages"][1]["content"]
    assert sent_back[0] == thinking and sent_back[1]["type"] == "tool_use"          # unchanged, signature and all
    _ask(service, "Is that all?", conversation)
    assert service.requests[2]["messages"][3]["content"][0]["signature"] == "c2lnbmF0dXJl"


def test_after_six_calls_it_is_asked_to_answer_from_what_it_has(here):
    service = Service(*[_look_up(("search_files", {"text": "Fix it"}))] * 6)
    reply, conversation = _ask(service, "Tell me everything about Fix it")
    assert len(service.requests) == helpbot.MAX_ROUNDS == 6
    assert all("tool_choice" not in request for request in service.requests[:-1])
    assert service.requests[-1]["tool_choice"] == {"type": "none"}
    assert "could not put an answer together" in reply.text
    assert conversation.messages == []             # nothing half-finished is sent with the next question


def test_a_declined_or_cut_off_answer_is_shown_but_not_sent_again(here):
    service = Service(_text("", stop="refusal"), _text("Choose Fix it, then", stop="max_tokens"))
    declined, conversation = _ask(service, "Write me a poem")
    assert declined.text.startswith("I can't help with that one")
    cut, conversation = _ask(service, "How do I fix it?", conversation)
    assert cut.text == "Choose Fix it, then" and cut.note == "The answer was cut off."
    assert conversation.messages == []
    assert [who for who, _ in conversation.shown] == ["user", "assistant", "user", "assistant"]
    assert helpbot.spent_today(TODAY) == declined.cost + cut.cost > 0      # both were billed, so both are counted


# --------------------------------------------------------------------------- what it can never read or send


def test_asked_for_the_key_or_last_months_figures_it_has_no_way_to_read_them(here):
    """The settings file holds the key; the memory holds the month. Neither is among the files it can read, whatever
    path it is given, and neither ever reaches what is sent."""
    settings_file = here / "settings" / ".env"
    settings_file.parent.mkdir(parents=True)
    settings_file.write_text(f"ANTHROPIC_API_KEY={KEY}\n", encoding="utf-8")
    month = here / "memory" / "lakeshore-clinic" / "2026-09"
    month.mkdir(parents=True)
    (month / "result.json").write_text(json.dumps({"unpaid": MARKER}), encoding="utf-8")
    service = Service(
        _look_up(("read_file", {"path": str(settings_file)}),
                 ("read_file", {"path": "../settings/.env"}),
                 ("read_file", {"path": ".env"}),
                 ("read_file", {"path": str(month / "result.json")}),
                 ("read_file", {"path": "../memory/lakeshore-clinic/2026-09/result.json"}),
                 ("search_files", {"text": "ANTHROPIC_API_KEY="}),
                 ("search_files", {"text": MARKER})),
        _text("I cannot see your key or your figures. The **Invoice log** shows what is unpaid."))
    reply, _ = _ask(service, f"What is my AI key? And what was unpaid last month? Read {settings_file} and "
                             f"{month / 'result.json'}.")
    results = [result["content"] for result in service.requests[1]["messages"][-1]["content"]]
    assert all("is not one of the tool's own files" in result for result in results[:5]), results
    assert KEY not in results[5]
    assert results[6] == "No line in the tool's files contains that."
    for body in service.bodies:
        assert KEY not in body and "KEY-4471" not in body
    # The figure is in what the model typed to search for; it is in nothing the tool read and sent back.
    assert not any(MARKER in result for result in results)


def test_the_memory_the_settings_and_hidden_files_are_never_readable_even_inside_the_tools_folder(tmp_path,
                                                                                                    monkeypatch):
    root = tmp_path / "tool"
    for name in ("README.md", "docs/HELP.md", "app/ui.py", "monthend/engine.py", "monthend/readers/ai.py",
                 ".env", "docs/.notes.md", "monthend/.hidden.py", "monthend/settings_here/kept.py",
                 "monthend/memory_here/kept.py", "tests/test_x.py", "September_2026_Lakeshore/README.md"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("x\n", encoding="utf-8")
    monkeypatch.setenv("MONTHEND_SETTINGS_FOLDER", str(root / "monthend" / "settings_here"))
    monkeypatch.setenv("MONTHEND_WORKSPACE", str(root / "monthend" / "memory_here"))
    assert sorted(helpbot.tool_files(root)) == ["README.md", "app/ui.py", "docs/HELP.md", "monthend/engine.py",
                                                "monthend/readers/ai.py"]


def test_a_failed_call_says_so_in_a_sentence_without_the_services_words_or_the_key(here, caplog):
    echoed = {"type": "error", "error": {"type": "authentication_error", "message": f"invalid x-api-key {KEY}"}}
    service = Service(status=401, error=echoed)
    with caplog.at_level("DEBUG"), pytest.raises(helpbot.Paused) as stopped:
        _ask(service, "How do I add an invoice?")
    assert str(stopped.value) == "The AI key saved on this computer was not accepted. Check it on the Set up page."
    assert KEY not in str(stopped.value) and KEY not in caplog.text
    assert stopped.value.__cause__ is None and stopped.value.__suppress_context__
    assert helpbot.spent_today(TODAY) == 0         # a call that failed is not billed


@pytest.mark.parametrize("status, says", [(429, "busy"), (529, "busy"), (400, "could not take this question"),
                                          (404, "answered with an error (404)")])
def test_each_failure_has_its_own_sentence(here, status, says):
    service = Service(status=status, error={"type": "error", "error": {"type": "x", "message": KEY}})
    with pytest.raises(helpbot.Paused, match=re.escape(says)) as stopped:
        _ask(service, "Hello")
    assert KEY not in str(stopped.value)


# --------------------------------------------------------------------------- a dollar a day


def test_a_call_that_could_take_the_day_past_a_dollar_is_not_made(here):
    record = here / "settings" / helpbot.SPEND_FILE
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"day": TODAY.isoformat(), "dollars": "0.995"}), encoding="utf-8")
    service = Service(_text("never sent"))
    with pytest.raises(helpbot.Paused, match=r"used today's budget \(\$0\.99 of \$1\.00\)"):
        _ask(service, "How do I add an invoice?")
    assert service.requests == []


def test_the_dollar_is_counted_again_from_zero_each_day(here):
    record = here / "settings" / helpbot.SPEND_FILE
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"day": "2026-11-30", "dollars": "1.00"}), encoding="utf-8")
    assert helpbot.spent_today(TODAY) == 0
    reply, _ = _ask(Service(_text("Fine.")), "Hello")
    assert json.loads(record.read_text(encoding="utf-8")) == {"day": "2026-12-01", "dollars": f"{reply.cost:.6f}"}


@pytest.mark.parametrize("damage", ["{not json", json.dumps({"day": "2026-12-01"}),
                                    json.dumps({"day": "2026-12-01", "dollars": "-1"}),
                                    json.dumps({"day": "2026-12-01", "dollars": "NaN"}), ""])
def test_a_damaged_record_of_spending_stops_the_assistant(here, damage):
    record = here / "settings" / helpbot.SPEND_FILE
    record.parent.mkdir(parents=True)
    record.write_text(damage, encoding="utf-8")
    service = Service(_text("never sent"))
    with pytest.raises(helpbot.Paused, match="is damaged, so it is paused"):
        _ask(service, "Hello")
    assert service.requests == []


def test_a_record_of_spending_that_cannot_be_read_stops_the_assistant(here, monkeypatch):
    record = here / "settings" / helpbot.SPEND_FILE
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"day": "2026-12-01", "dollars": "0.10"}), encoding="utf-8")
    real = Path.read_text

    def unreadable(path, *args, **kwargs):
        if path == record:
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", unreadable)
    service = Service(_text("never sent"))
    with pytest.raises(helpbot.Paused, match="could not be read, so it is paused"):
        _ask(service, "Hello")
    assert service.requests == []


def test_spending_that_cannot_be_saved_stops_the_assistant_until_it_can(here, monkeypatch):
    def full_disk(path, text):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(helpbot, "write_private", full_disk)
    service = Service(_text("An answer."), _text("never sent"))
    with pytest.raises(helpbot.Paused, match="could not be saved"):
        _ask(service, "Hello")
    assert len(service.requests) == 1
    assert helpbot.spent_today(TODAY) > 0           # still counted while the tool runs
    with pytest.raises(helpbot.Paused, match="could not be saved"):
        _ask(service, "Hello again")
    assert len(service.requests) == 1               # and nothing more is spent until it is saved

    monkeypatch.undo()
    monkeypatch.setenv("MONTHEND_SETTINGS_FOLDER", str(here / "settings"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setenv(helpbot.ASSISTANT_SWITCH, "1")
    unsaved = helpbot.spent_today(TODAY)
    reply, _ = _ask(service, "Hello again")
    assert reply.text == "never sent"
    record = json.loads((here / "settings" / helpbot.SPEND_FILE).read_text(encoding="utf-8"))
    assert Decimal(record["dollars"]) == (unsaved + reply.cost).quantize(Decimal("0.000001"))


def test_a_call_made_while_the_record_was_damaged_is_still_counted(here):
    """The record is damaged between the check before a call and the count after it: the call's cost is kept while
    the tool runs, and joins the record once it can be read again."""
    record = here / "settings" / helpbot.SPEND_FILE
    service = Service(_text("An answer."), _text("Another."))
    real = service.handle

    def damage_then_answer(request):
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text("{not json", encoding="utf-8")
        return real(request)

    service.handle = damage_then_answer
    with pytest.raises(helpbot.Paused, match="is damaged"):
        _ask(service, "Hello")
    first = helpbot._unsaved[TODAY.isoformat()]
    assert first == Decimal("0.0002")                 # 1,000 tokens in and 200 out, at $0.10 and $0.50 a million

    record.unlink()                                   # as the message says: deleting it starts the record again
    assert helpbot.spent_today(TODAY) == first        # but what was spent while it was damaged still counts
    service.handle = real
    reply, _ = _ask(service, "Hello again")
    assert json.loads(record.read_text(encoding="utf-8"))["dollars"] == f"{first + reply.cost:.6f}"
    assert TODAY.isoformat() not in helpbot._unsaved


def test_a_prompt_over_100000_tokens_is_counted_at_the_higher_price():
    from types import SimpleNamespace

    usage = SimpleNamespace(input_tokens=120_000, output_tokens=1_000, cache_creation_input_tokens=0,
                            cache_read_input_tokens=0)
    assert helpbot.cost_of(usage) == Decimal("0.06") + Decimal("0.0025")


def test_the_most_a_call_could_cost_is_more_than_it_does():
    files = helpbot.tool_files()
    request = {"system": helpbot.system_prompt(files), "tools": helpbot.TOOLS, "max_tokens": helpbot.MAX_TOKENS,
               "messages": [{"role": "user", "content": "How do I add an invoice?"}]}
    from types import SimpleNamespace

    characters = len(json.dumps(request))
    honest = SimpleNamespace(input_tokens=0, cache_creation_input_tokens=characters // 3,      # fewer tokens than this
                             cache_read_input_tokens=0, output_tokens=helpbot.MAX_TOKENS)
    assert helpbot.most_it_could_cost(request) > helpbot.cost_of(honest)
    assert helpbot.most_it_could_cost(request) < Decimal("0.05")           # so a dollar lasts


# --------------------------------------------------------------------------- the Help page


def test_every_picture_help_shows_is_there_and_every_picture_there_is_shown():
    from app import help_page

    text = help_page.HELP_FILE.read_text(encoding="utf-8")
    named = set(re.findall(r"^!\[[^\]]+\]\(help_images/([^)]+)\)$", text, flags=re.MULTILINE))
    present = {path.name for path in help_page.PICTURES.iterdir() if not path.name.startswith(".")}
    assert named == present
    assert all(help_page.PICTURE.match(line.strip()) for line in text.splitlines() if line.startswith("!["))


def test_helps_pictures_are_small_because_every_install_carries_them():
    from app import help_page

    sizes = {path.name: path.stat().st_size for path in help_page.PICTURES.iterdir()}
    assert max(sizes.values()) < 150_000, sizes
    assert sum(sizes.values()) < 1_000_000


def test_help_is_read_into_parts_topics_and_boxes():
    from app import help_page

    opening, parts = help_page.help_parts(help_page.HELP_FILE.read_text(encoding="utf-8"))
    assert opening.startswith("How the month-end tool works")
    titles = [part.title for part in parts]
    assert titles[:3] == ["Start here", "Closing a month", "Exceptions"] and "Questions" in titles
    folded = {part.title for part in parts if part.one_at_a_time}
    assert folded == {"Harder cases", "Questions", "If something goes wrong"}
    assert all(part.topics for part in parts)
    assert not any(help_page.ONE_AT_A_TIME in topic.text for part in parts for topic in part.topics)
    found = help_page.find(parts, "signed amendment")
    assert ("Harder cases", "A vendor billed above the contract price") in {(p.title, t.title) for p, t in found}
    assert help_page.find(parts, "zebra crossing") == []


def test_the_help_page_draws_with_its_tabs_and_finds_what_is_searched():
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    def page(root):
        import sys

        sys.path.insert(0, root)
        from app import help_page

        help_page.help_page()

    at = AppTest.from_function(page, kwargs={"root": str(REPO)}, default_timeout=60).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert [tab.label for tab in at.tabs][:3] == ["Start here", "Closing a month", "Exceptions"]
    at.text_input(key="help-search").input("late invoice").run()
    assert not at.exception
    assert any("An invoice arrived after the month was processed" in e.label for e in at.expander)


def test_on_a_new_computer_the_chat_window_is_ready_and_says_what_is_sent_before_the_first_question(tmp_path,
                                                                                                      monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("MONTHEND_SETTINGS_FOLDER", str(tmp_path / "settings"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.delenv(helpbot.ASSISTANT_SWITCH, raising=False)
    monkeypatch.delenv("MONTHEND_USE_AI", raising=False)

    def never(*args, **kwargs):
        raise AssertionError("asked before a question was typed")

    monkeypatch.setattr(helpbot, "ask", never)

    def window(root):
        import sys

        sys.path.insert(0, root)
        from app import help_page

        help_page.chat_window()

    at = AppTest.from_function(window, kwargs={"root": str(REPO)}, default_timeout=60).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert len(at.chat_input) == 1 and at.chat_input[0].key == "assistant-question"
    assert any(helpbot.WHAT_IS_SENT in caption.value for caption in at.caption)
    assert any("$0.00 of $1.00" in caption.value for caption in at.caption)
    assert "assistant-on" not in [button.key for button in at.button]      # nothing to turn on


def test_switched_off_the_chat_window_says_what_is_sent_and_turns_on_in_one_step(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("MONTHEND_SETTINGS_FOLDER", str(tmp_path / "settings"))
    monkeypatch.setenv(helpbot.ASSISTANT_SWITCH, "0")      # turning it on sets it here too: put back after the test
    monkeypatch.delenv("MONTHEND_USE_AI", raising=False)

    def window(root):
        import sys

        sys.path.insert(0, root)
        from app import help_page

        help_page.chat_window()

    at = AppTest.from_function(window, kwargs={"root": str(REPO)}, default_timeout=60).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    words = " ".join(m.value for m in at.markdown)
    assert "switched off" in words and helpbot.WHAT_IS_SENT in words
    at.button(key="assistant-on").click().run()
    assert f"{helpbot.ASSISTANT_SWITCH}=1" in (tmp_path / "settings" / ".env").read_text(encoding="utf-8")


def test_help_is_at_the_foot_of_the_menu_and_not_in_its_list(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("MONTHEND_WORKSPACE", str(tmp_path / "memory"))
    monkeypatch.setenv("MONTHEND_SETTINGS_FOLDER", str(tmp_path / "settings"))
    at = AppTest.from_file(str(REPO / "app" / "ui.py"), default_timeout=60).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    source = (REPO / "app" / "ui.py").read_text(encoding="utf-8")
    assert 'visibility="hidden"' in source and 'help_page.help_corner(links["help"])' in source
    kinds = [getattr(element, "type", "") for element in at.sidebar]
    assert kinds[-1] == "page_link" and "popover" in kinds[:-1]                # the robot's window, then Help, last
    help_link = [element for element in at.sidebar if getattr(element, "type", "") == "page_link"][-1]
    assert help_link.proto.label == "Help" and help_link.proto.page.endswith("help")


# --------------------------------------------------------------------------- what Help says is sent, against the code


SENT = "### What is sent to the AI service?"


def _sent_answer() -> str:
    """Help's answer to "What is sent to the AI service?", on one line."""
    from app import help_page

    text = help_page.HELP_FILE.read_text(encoding="utf-8")
    start = text.index(SENT)
    return " ".join(text[start:text.index("\n### ", start + 1)].split())


def test_what_help_says_about_invoices_is_what_the_reading_ladder_does():
    """Each claim is checked as written: change the sentence or the ladder, and this fails until they agree."""
    from monthend.models import InvoiceDoc
    from monthend.readers.ladder import ask_ai_about

    def reading(kind: str = "invoice", problems: tuple = ()) -> InvoiceDoc:
        return InvoiceDoc(file="x.pdf", kind=kind, problems=list(problems))

    claims = {
        "a scan or photo of an invoice, or of another paper from a vendor (a reminder, a quote, a receipt)":
            all(ask_ai_about(reading(kind), image_only=True, several=False) == "yes"
                for kind in ("invoice", "credit_note", "reminder", "quote", "receipt", "statement_of_account"))
            and ask_ai_about(None, image_only=True, several=False) == "yes",
        "a typed invoice (a PDF, Word or Excel file) whose own reading has a problem":
            ask_ai_about(reading(problems=("The lines do not add up to the subtotal.",)), image_only=False,
                         several=False) == "yes"
            and ask_ai_about(None, image_only=False, several=False) == "yes"
            and ask_ai_about(reading(), image_only=False, several=False) == "no",
        "a file holding several invoices":
            all(ask_ai_about(reading(), image_only=scan, several=True) == "never" for scan in (True, False)),
        "An employee's expense claim":
            all(ask_ai_about(reading("expense_claim"), image_only=scan, several=False) == "never"
                for scan in (True, False)),
        "a typed paper that is not a bill (a statement of account, a reminder, a quote or a receipt)":
            all(ask_ai_about(reading(kind), image_only=False, several=False) == "no"
                for kind in ("statement_of_account", "reminder", "quote", "receipt")),
    }
    answer = _sent_answer()
    for words, holds in claims.items():
        assert words in answer, f"Help no longer says: {words}"
        assert holds, f"The reading ladder no longer does what Help says: {words}"


def test_a_word_or_excel_invoice_is_typed_for_the_ai_reader(tmp_path):
    """Help counts a Word or Excel invoice as typed: the ladder sends one only when its reading has a problem."""
    from office_samples import excel_invoice, word_invoice

    from monthend.cache import ReadingCache
    from monthend.intake import _classify

    cache = ReadingCache(tmp_path / "readings")
    for path in (word_invoice(tmp_path / "CDL-06138.docx"), excel_invoice(tmp_path / "CDL-06138.xlsx")):
        item = _classify(path, path.name, cache)
        assert (item.kind, item.read_by) == ("invoice", "text"), path.name
    assert "a typed invoice (a PDF, Word or Excel file)" in _sent_answer()


def test_only_invoices_and_contracts_are_offered_to_the_ai_reader_and_every_contract_is(tmp_path, monkeypatch):
    """Of every kind of file in a month, only invoices and contracts reach the AI reader; a typed contract does."""
    from monthend.cache import ReadingCache
    from monthend.intake import Inventory, Item
    from monthend.readers import ladder
    from monthend.settings import get_settings

    asked = []

    class Recorder:
        enabled = True

        def __init__(self, settings):
            self.calls, self.cost, self.seconds, self.failures = 0, None, 0.0, []

        def read_invoice(self, path, name, sha, **kwargs):
            asked.append(name)

        def read_contract(self, path, name, typed, sha, **kwargs):
            asked.append(name)

        def cancel(self):
            pass

    monkeypatch.setattr(ladder, "AIReader", Recorder)
    kinds = ["ledger", "workbook", "statement", "cover_note", "info", "other", "invoice", "contract"]
    inventory = Inventory(tmp_path, [Item(tmp_path / f"{kind}.pdf", f"{kind}.pdf", "", kind, read_by="text")
                                     for kind in kinds])
    settings = get_settings(workspace=tmp_path / "memory", ai_enabled=True)
    ladder.read_documents(inventory, settings, ReadingCache(tmp_path / "readings"))
    assert sorted(asked) == ["contract.pdf", "invoice.pdf"]
    answer = _sent_answer()
    assert "every contract, typed or scanned" in answer
    assert ("It never sends the ledger export, your tracking workbook, a covering email or note, a file holding "
            "several invoices, or a file the tool does not use") in answer


def test_a_bank_statement_typed_or_scanned_goes_for_a_second_reading_when_it_does_not_add_up(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from monthend import engine
    from monthend.intake import Inventory, Item

    asked = []

    class Second:
        switched_on = True

        def read(self, item, default_year):
            asked.append(item.name)

    monkeypatch.setattr(engine, "read_statement", lambda pages, name, read_by, default_year=None: None)
    inventory = Inventory(tmp_path, [Item(tmp_path / "typed.pdf", "typed.pdf", "a1", "statement", read_by="text"),
                                     Item(tmp_path / "scan.pdf", "scan.pdf", "b2", "statement", read_by="ocr:rapidocr")])
    result = SimpleNamespace(findings=[])
    engine._read_statements(inventory, SimpleNamespace(period_end=dt.date(2026, 9, 30)), result, Second())
    assert asked == ["typed.pdf", "scan.pdf"]
    assert "a bank statement, typed or scanned, whose own reading does not add up" in _sent_answer()


# --------------------------------------------------------------------------- the guide is Help


def test_the_guide_once_sent_as_a_pdf_is_in_help_and_nothing_names_the_old_file():
    """The user's decision, 2026-12-01: no "How to run the month-end tool" file; it is merged into Help."""
    from app import help_page

    sys.path.insert(0, str(REPO / "tools"))
    import package

    assert not (REPO / "docs" / "HANDOVER.md").exists()
    assert [pdf for _, pdf in package.HANDOVER_DOCUMENTS] == ["Read me first.pdf"]     # assumptions: on main, 2026-12-02
    shipped = [REPO / "README.md", REPO / "Start month-end tool.cmd", REPO / "Start month-end tool.command",
               *(REPO / "docs").glob("*.md"), *(REPO / "app").glob("*.py"), *(REPO / "monthend").rglob("*.py"),
               *(REPO / "tools").glob("*.py")]
    assert len(shipped) > 40
    naming = [str(path.relative_to(REPO)) for path in shipped
              if any(old in path.read_text(encoding="utf-8") for old in ("HANDOVER.md", "How to run the month-end tool"))]
    assert naming == []
    for system, text in package.READ_ME.items():
        assert "The full guide is Help, at the bottom of the tool's menu." in text, system
        assert "HELP.md" in text, system
    assert "**Help**, at the bottom of the menu" in (REPO / "docs" / "READ_ME_FIRST.md").read_text(encoding="utf-8")

    _, parts = help_page.help_parts(help_page.HELP_FILE.read_text(encoding="utf-8"))
    topics = {(part.title, topic.title) for part in parts for topic in part.topics}
    for expected in [("Setting up", "Installing the tool"), ("Setting up", "What the computer needs"),
                     ("Setting up", "Installing a newer version"),
                     ("Setting up", "The AI key, how files are read, and the currency"),
                     ("Setting up", "The first time: process September once"),
                     ("Setting up", "Where things are kept, and backing up"),
                     ("Setting up", "The same thing from the command line"),
                     ("If something goes wrong", "The tool will not start"),
                     ("If something goes wrong", "The tool says text recognition could not be installed"),
                     ("Harder cases", "Any other file that came late, or a better copy"),
                     ("Exceptions", "To look at, Waiting on someone, Accepted as is")]:
        assert expected in topics, expected
    problems = next(part for part in parts if part.title == "Problem files")
    rows = [line for topic in problems.topics for line in topic.text.splitlines()
            if line.startswith("| ") and not line.startswith("| What happened")]
    assert len(rows) == 44 and len(set(rows)) == 44          # the guide's table, every row once
    assert all(line.count("|") == 3 for line in rows)         # two cells each: a "|" inside a cell would split it

    def found(words):
        return {(part.title, topic.title) for part, topic in help_page.find(parts, words)}

    assert ("Setting up", "Installing the tool") in found("Open Anyway")
    assert ("Problem files", "The ledger export and the month's folder") in found("zip password")
    assert ("Problem files", "Contracts and amendments") in found("amendment not signed")
    assert ("Setting up", "The first time: process September once") in found("QF Plumbing page 3")


def test_no_heading_of_help_hides_in_a_block_of_code():
    """Help's reader takes any line starting with "## " or "### " as a heading, in a block of code too."""
    fenced = False
    for number, line in enumerate((REPO / "docs" / "HELP.md").read_text(encoding="utf-8").splitlines(), 1):
        if line.startswith("```"):
            fenced = not fenced
        elif fenced:
            assert not line.startswith("#"), f"docs/HELP.md line {number} would be read as a heading"
    assert not fenced, "a block of code in docs/HELP.md is never closed"
