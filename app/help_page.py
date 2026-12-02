"""The Help page, and the help assistant's chat window, both at the bottom of the menu.

Help is ``docs/HELP.md``, shown with its pictures from ``docs/help_images``: each ``##`` part of it
is a tab, and each ``###`` topic a section of that tab (or a fold to open, in a part marked
``<!-- one at a time -->``). A search box finds topics by their words. A ``> [!TIP]``,
``> [!NOTE]``, ``> [!EXAMPLE]`` or ``> [!WARNING]`` block is shown as a coloured box, and a line
that is only ``![caption](help_images/name.png)`` as that picture, from the tool's own folder.

The robot beside Help opens the help assistant (``monthend.helpbot``) when the pointer rests on
it, or when it is clicked. It says what is sent before anything is. It is on unless switched off on
the Set up page, and off whenever the AI reader is.
"""

from __future__ import annotations

import re
from decimal import ROUND_DOWN, Decimal
from pathlib import Path
from typing import NamedTuple

import streamlit as st

from monthend import helpbot
from monthend.settings import PROJECT_ROOT

HELP_FILE = PROJECT_ROOT / "docs" / "HELP.md"
PICTURES = PROJECT_ROOT / "docs" / "help_images"

PICTURE = re.compile(r"^!\[(?P<caption>[^\]]*)\]\((?:help_images/)?(?P<name>[A-Za-z0-9_-]+\.(?:png|jpg|jpeg))\)$")
CALLOUT = re.compile(r"^>\s*\[!(?P<kind>TIP|NOTE|EXAMPLE|WARNING)\]\s*(?P<title>.*)$")
ONE_AT_A_TIME = "<!-- one at a time -->"
BOXES = {"TIP": (st.success, ":material/lightbulb:"), "NOTE": (st.info, ":material/info:"),
         "EXAMPLE": (st.info, ":material/receipt_long:"), "WARNING": (st.warning, ":material/warning:")}
ROBOT, PERSON = ":material/smart_toy:", ":material/person:"

STYLE = """
<style>
/* Help and the robot sit at the foot of the menu, and stay there when the menu scrolls */
[data-testid="stSidebarContent"] {display: flex; flex-direction: column;}
[data-testid="stSidebarUserContent"] {flex: 1 0 auto; display: flex; flex-direction: column;}
[data-testid="stSidebarUserContent"] > div {flex: 1 0 auto; display: flex; flex-direction: column;}
[data-testid="stSidebarUserContent"] > div > [data-testid="stVerticalBlock"] {flex: 1 0 auto;}
[data-testid="stLayoutWrapper"]:has(> .st-key-help-corner) {margin-top: auto; position: sticky; bottom: 0;
    background: inherit; padding: 0.4rem 0 0.2rem 0; z-index: 3;}
.st-key-help-corner [data-testid="stPageLink"] a {padding: 0.35rem 0.7rem;}
/* The chat window */
.st-key-assistant-panel {width: min(27rem, 85vw);}
.st-key-assistant-panel [data-testid="stChatMessage"] {padding: 0.35rem 0.25rem;}
.st-key-assistant-panel [data-testid="stChatMessage"] p {font-size: 0.93rem;}
/* Help's pictures: a thin frame, like a screen */
.st-key-help-page [data-testid="stImage"] img {border: 1px solid #d0d7e2; border-radius: 0.5rem;}
.st-key-help-page [data-testid="stCaptionContainer"] {margin-bottom: 0.6rem;}
.st-key-help-page h3 {font-size: 1.35rem; padding-top: 0.9rem;}
</style>
"""

# The robot opens its window when the pointer rests on it, as well as when it is clicked. Added
# once per page: the menu is drawn again on every pass, the listener is not.
HOVER = """<script>
(function () {
  if (window.monthendAssistantHover) return;
  window.monthendAssistantHover = true;
  var timer = null;
  document.addEventListener("mouseover", function (event) {
    var button = event.target.closest && event.target.closest(".st-key-assistant button");
    if (!button || timer || button.getAttribute("aria-expanded") === "true") return;
    timer = setTimeout(function () {
      timer = null;
      if (button.matches(":hover") && button.getAttribute("aria-expanded") !== "true") button.click();
    }, 250);
  });
})();
</script>"""


# --------------------------------------------------------------------------- reading HELP.md


class Topic(NamedTuple):
    title: str
    text: str


class Part(NamedTuple):
    title: str
    text: str                  # before its first topic
    topics: list[Topic]
    one_at_a_time: bool        # each topic folded, to open one at a time


def help_parts(markdown: str) -> tuple[str, list[Part]]:
    """HELP.md as its opening text and its parts. The document's own title (``# ...``) is left out: the page has one."""
    opening: list[str] = []
    parts: list[Part] = []
    title, text, topics, topic = None, [], [], None
    lines = markdown.splitlines()

    def close_topic():
        nonlocal topic
        if topic is not None:
            topics.append(Topic(topic[0], "\n".join(topic[1]).strip()))
            topic = None

    def close_part():
        nonlocal title, text, topics
        close_topic()
        if title is not None:
            body = "\n".join(text).strip()
            parts.append(Part(title, body.replace(ONE_AT_A_TIME, "").strip(), topics, ONE_AT_A_TIME in body))
        title, text, topics = None, [], []

    for line in lines:
        if line.startswith("# ") and title is None and not parts and not opening:
            continue
        if line.startswith("## "):
            close_part()
            title = line[3:].strip()
        elif line.startswith("### ") and title is not None:
            close_topic()
            topic = (line[4:].strip(), [])
        elif topic is not None:
            topic[1].append(line)
        elif title is not None:
            text.append(line)
        else:
            opening.append(line)
    close_part()
    return "\n".join(opening).strip(), parts


def picture(name: str) -> Path | None:
    """A picture of Help's, from the tool's own folder; None if it is not there."""
    path = PICTURES / name
    return path if path.is_file() else None


def show(text: str) -> None:
    """Help's Markdown, with its pictures and its coloured boxes."""
    words: list[str] = []

    def flush():
        if "\n".join(words).strip():
            st.markdown("\n".join(words))
        words.clear()

    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        shown = PICTURE.match(line.strip())
        boxed = CALLOUT.match(line.strip())
        if shown:
            flush()
            path = picture(shown["name"])
            if path:
                st.image(str(path), caption=shown["caption"] or None)
        elif boxed:
            flush()
            body = [f"**{boxed['title']}**  "] if boxed["title"] else []      # the title on a line of its own
            index += 1
            while index < len(lines) and lines[index].startswith(">"):
                body.append(lines[index][1:].removeprefix(" "))
                index += 1
            box, icon = BOXES[boxed["kind"]]
            box("\n".join(body).strip(), icon=icon)
            continue
        else:
            words.append(line)
        index += 1
    flush()


def show_part(part: Part) -> None:
    if part.text:
        show(part.text)
    for topic in part.topics:
        if part.one_at_a_time:
            with st.expander(topic.title):
                show(topic.text)
        else:
            st.subheader(topic.title)
            show(topic.text)


def plain(text: str) -> str:
    """Text as it reads, for searching: no Markdown marks, no picture names."""
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return re.sub(r"[*_`>#|]", " ", text).lower()


def find(parts: list[Part], query: str) -> list[tuple[Part, Topic]]:
    """The topics holding every word searched for, in the order they come in Help."""
    words = [word for word in re.split(r"\W+", query.lower()) if word]
    found = []
    for part in parts:
        for topic in part.topics or [Topic(part.title, part.text)]:
            haystack = plain(f"{part.title} {topic.title} {topic.text}")
            if words and all(word in haystack for word in words):
                found.append((part, topic))
    return found


def help_page() -> None:
    with st.container(key="help-page"):
        st.title("Help")
        try:
            markdown = HELP_FILE.read_text(encoding="utf-8")
        except OSError:
            st.error(f"The help could not be read from {HELP_FILE}. Installing the tool again from its zip puts "
                     "it back.")
            return
        opening, parts = help_parts(markdown)
        show(opening)
        query = st.text_input("Search the help", key="help-search", icon=":material/search:",
                              placeholder="For example: late invoice, duplicate, signed amendment, missing page")
        if query.strip():
            found = find(parts, query)
            if not found:
                st.info("Nothing in the help has all of those words. Try fewer words, or ask the help assistant: the "
                        "robot beside Help at the bottom of the menu.", icon=":material/search_off:")
                return
            st.caption(f"{len(found)} {'topic has' if len(found) == 1 else 'topics have'} all of those words.")
            for part, topic in found:
                with st.expander(f"{part.title}: {topic.title}" if topic.title != part.title else part.title,
                                 expanded=len(found) <= 3):
                    show(topic.text)
            return
        for tab, part in zip(st.tabs([part.title for part in parts]), parts):
            with tab:
                show_part(part)


# --------------------------------------------------------------------------- the menu's foot, and the chat


def help_corner(help_link: st.Page) -> None:
    """The robot (the help assistant) and Help, side by side at the foot of the menu."""
    st.html(STYLE)
    st.html(HOVER, unsafe_allow_javascript=True)
    with st.container(horizontal=True, key="help-corner", vertical_alignment="center", gap="small"):
        with st.popover("", icon=ROBOT, key="assistant"):
            chat_window()
        st.page_link(help_link, label="Help", icon=":material/help:", width="stretch")


def turn_on() -> None:
    try:
        helpbot.save_assistant_switch(True)
    except OSError:
        st.session_state["assistant-notice"] = ("The switch could not be saved: another program may be using the file, "
                                                "so try again in a moment.")


def new_conversation() -> None:
    st.session_state["assistant-conversation"] = helpbot.Conversation()


def spending_line() -> str:
    try:
        spent = helpbot.spent_today()
    except helpbot.Paused as stop:
        return str(stop)
    return f"Today on this computer: ${spent.quantize(Decimal('0.01'), rounding=ROUND_DOWN)} of ${helpbot.DAILY_LIMIT:.2f}."


@st.fragment
def chat_window() -> None:
    """The help assistant: what it sends, then the conversation and a box for the question."""
    with st.container(key="assistant-panel"):
        st.markdown(f"{ROBOT} **Help assistant**")
        notice = st.session_state.pop("assistant-notice", None)
        if notice:
            st.error(notice, icon=":material/error:")
        ready = helpbot.readiness()
        if not ready.ready:
            st.write(ready.why)
            if ready.can_turn_on:
                st.write("It answers questions about this tool from the tool's own guides and code, using at most "
                         f"${helpbot.DAILY_LIMIT:.2f} of AI a day on this computer. {helpbot.WHAT_IS_SENT}")
                st.button("Turn on the help assistant", type="primary", icon=ROBOT, on_click=turn_on,
                          key="assistant-on")
                st.caption("It can be switched off again on the Set up page. The Help page needs no AI.")
            return

        conversation = st.session_state.setdefault("assistant-conversation", helpbot.Conversation())
        messages = st.container(height=340, autoscroll=True, key="assistant-messages")
        with messages:
            if not conversation.shown:
                st.chat_message("assistant", avatar=ROBOT).markdown(
                    "Ask me how to do something in the tool, or why it did something. For example: *How do I add "
                    "an invoice that came late?* or *Why is MedWaste still above contract?* It can be switched "
                    "off on the Set up page.")
            for who, text in conversation.shown:
                if who == "notice":
                    st.warning(text, icon=":material/info:")
                else:
                    st.chat_message(who, avatar=ROBOT if who == "assistant" else PERSON).markdown(text)
        question = st.chat_input("Ask about the tool", key="assistant-question", max_chars=2000)
        if question:
            with messages:
                st.chat_message("user", avatar=PERSON).markdown(question)
                with st.chat_message("assistant", avatar=ROBOT):
                    try:
                        with st.spinner("Looking that up..."):
                            reply = helpbot.ask(conversation, question)
                    except helpbot.Paused as stop:
                        conversation.shown += [("user", question), ("notice", str(stop))]
                        st.warning(str(stop), icon=":material/info:")
                    else:
                        st.markdown(reply.text)
                        if reply.note:
                            st.caption(reply.note)
        with st.container(horizontal=True, vertical_alignment="center"):
            st.caption(f"{helpbot.WHAT_IS_SENT} {spending_line()}", width="stretch")
            if conversation.shown:
                st.button("New conversation", icon=":material/add_comment:", on_click=new_conversation,
                          key="assistant-new", type="tertiary")


# --------------------------------------------------------------------------- Set up


def save_switch() -> None:
    on = bool(st.session_state["assistant-switch"])
    try:
        helpbot.save_assistant_switch(on)
    except OSError:
        st.session_state["assistant-switch"] = not on
        st.session_state["assistant-setup-notice"] = ("The switch could not be saved: another program may be using the "
                                                      "file, so try again in a moment.")


def assistant_settings(ai_enabled: bool) -> None:
    """The help assistant's switch, on the Set up page."""
    st.subheader("Help assistant")
    st.write("The robot beside **Help**, at the bottom of the menu, answers questions about the tool from its own "
             f"guides and code, using at most ${helpbot.DAILY_LIMIT:.2f} of AI a day on this computer. "
             f"{helpbot.WHAT_IS_SENT}")
    notice = st.session_state.pop("assistant-setup-notice", None)
    if notice:
        st.error(notice, icon=":material/error:")
    st.toggle("Help assistant: answer questions about the tool with AI", value=helpbot.assistant_switched_on(),
              key="assistant-switch", on_change=save_switch, disabled=not ai_enabled,
              help="Off: nothing is sent, and the robot says it is off. The Help page works either way.")
    if not ai_enabled:
        st.caption("The help assistant stays off while the AI reader is switched off.")
    elif helpbot.assistant_switched_on():
        st.caption(spending_line())
