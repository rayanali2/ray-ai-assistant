"""What is said aloud: sentence by sentence while streaming, short, and screen things skipped."""

import pytest

from ray.voice.names import NAMES, correct
from ray.voice.spoken import (
    CODE_NOTE,
    LIST_NOTE,
    REST_NOTE,
    TABLE_NOTE,
    SpokenText,
    spoken,
)


def test_first_sentence_comes_out_before_the_rest_is_written() -> None:
    speech = SpokenText()
    assert speech.feed("Your review moved") == []
    assert speech.feed(" to Thursday.") == []  # nothing yet says the sentence has ended
    assert speech.feed(" The essay") == ["Your review moved to Thursday."]
    assert speech.feed(" is due Friday.") == []
    assert speech.flush() == ["The essay is due Friday."]


def test_streaming_in_small_pieces_says_the_same_as_all_at_once() -> None:
    answer = (
        "Here is the plan. It costs $3.50, e.g. for coffee.\n\n- Call Sam\n- Pack\n\n"
        "```python\nprint('hi.')\n```\n| a | b |\n|---|---|\n| 1 | 2 |\n"
        "See [the notes](https://example.com/a.b) or https://example.com/x. **Done.**"
    )
    speech = SpokenText()
    streamed = [piece for char in answer for piece in speech.feed(char)] + speech.flush()
    assert streamed == spoken(answer)
    assert streamed == [
        "Here is the plan.",
        "It costs $3.50, e.g. for coffee.",
        "Call Sam.",
        "Pack.",
        CODE_NOTE,
        TABLE_NOTE,
        "See the notes or the link on screen.",
        "Done.",
    ]


def test_a_long_list_stays_on_the_screen() -> None:
    answer = "Today:\n" + "".join(f"{n}. Task number {n}\n" for n in range(1, 8)) + "Good luck."
    assert spoken(answer) == [
        "Today:",
        "Task number 1.",
        "Task number 2.",
        "Task number 3.",
        LIST_NOTE,
        "Good luck.",
    ]


def test_a_long_answer_stops_and_points_to_the_screen() -> None:
    said = spoken("This sentence has exactly six words. " * 40)
    assert said[-1] == REST_NOTE
    assert said.count(REST_NOTE) == 1
    assert sum(len(piece.split()) for piece in said[:-1]) <= 90


def test_one_endless_sentence_is_cut_not_dropped() -> None:
    said = spoken("word " * 200)
    assert len(said) == 2 and len(said[0].split()) == 90 and said[1] == REST_NOTE


def test_code_only_answer_and_empty_answer() -> None:
    assert spoken("```\nx = 1\n```") == [CODE_NOTE]
    assert spoken("  \n") == []
    assert spoken("Run `uv sync` first.") == ["Run uv sync first."]


@pytest.mark.parametrize(
    ("heard", "meant"),
    [
        ("Ask first mate to look.", "Ask FirstMate to look."),
        ("Open codivisor.", "Open Codevisor."),
        ("Open code visor now", "Open Codevisor now"),
        ("anti-gravity can do it", "Antigravity can do it"),
        ("Tell anti-gravity to look", "Tell Antigravity to look"),
        ("Play sleepy token", "Play SleepyToken"),
        ("A note about A.B.C. please", "A note about ABC please"),
        ("My water loo form", "My Waterloo form"),
    ],
)
def test_near_misses_of_the_owners_names_are_put_right(heard: str, meant: str) -> None:
    assert correct(heard, ["ABC", "Lumen"]) == meant


@pytest.mark.parametrize(
    "text",
    [
        "The code editor is open.",
        "There was a ray on the screen.",
        "We visited Devon, and the water looks cold.",
        "My mate came first.",
        "He clawed at the codecs.",
        "The first mate on the ship wore anti-gravity boots.",
    ],
)
def test_ordinary_words_are_left_alone(text: str) -> None:
    assert correct(text, ["ABC", "Lumen"]) == text


def test_every_name_the_owner_uses_is_a_hint() -> None:
    assert {"FirstMate", "Codevisor", "SleepyToken", "Instinct"} <= set(NAMES)
