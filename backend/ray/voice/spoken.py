"""What Ray says out loud, worked out while the answer is still being written.

A spoken answer is short. Code, tables, links and long lists stay on the screen, and
after about ``BUDGET_WORDS`` words the rest does too. Text is fed in as it arrives, and
each sentence comes out as soon as it is complete, so speech can start on the first one.
"""

import re

BUDGET_WORDS = 90
LIST_ITEMS_SPOKEN = 3
_ITEM_WORDS = 16

CODE_NOTE = "The code is on screen."
TABLE_NOTE = "The table is on screen."
LIST_NOTE = "The list is on screen."
REST_NOTE = "The rest is on screen."

_ITEM = re.compile(r"^(?:[-*+•]|\d{1,3}[.)])\s+")
# The start of a line that could still turn out to be a fence, table, list or heading.
_UNDECIDED = re.compile(
    r"^(?:`{1,2}$|```|[-*+•]$|[-*+•]\s|\||#|\d{1,3}(?:$|[.)](?:$|\s))|\*{1,3}$)"
)
_SENTENCE_END = re.compile(r"[.!?…]+[\"')\]*_]*(?=\s)")
_ABBREVIATIONS = ("e.g.", "i.e.", "vs.", "mr.", "mrs.", "ms.", "dr.", "prof.")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_URL = re.compile(r"(?:https?://|www\.)[^\s)\]>]*[^\s)\]>.,;:!?]")
_INLINE_CODE = re.compile(r"`([^`]*)`")
_MARKERS = re.compile(r"[*_~#>|`]+")


def _clean(text: str) -> str:
    """One sentence without the marks that only make sense on a screen."""
    text = _IMAGE.sub(" ", text)
    text = _LINK.sub(r"\1", text)
    text = _URL.sub("the link on screen", text)
    text = _INLINE_CODE.sub(lambda m: m[1] if len(m[1]) <= 30 else "the code on screen", text)
    text = _MARKERS.sub(" ", text)
    text = " ".join(text.split())
    return text if any(char.isalnum() for char in text) else ""


class SpokenText:
    """One answer. ``feed`` it the words as they stream, then ``flush``."""

    def __init__(self, budget: int = BUDGET_WORDS) -> None:
        self.budget = budget
        self._pending = ""
        """The line still being written, less what has already been said of it."""
        self._in_prose = False
        """Part of this line has been said, so the rest of it is prose too."""
        self._fenced = False
        self._items = 0
        self._words = 0
        self._noted: set[str] = set()
        self._full = False
        self._out: list[str] = []

    def feed(self, delta: str) -> list[str]:
        self._pending += delta
        while "\n" in self._pending:
            line, _, self._pending = self._pending.partition("\n")
            self._line(line)
        self._early_sentences()
        return self._take()

    def flush(self) -> list[str]:
        line, self._pending = self._pending, ""
        if line:
            self._line(line)
        return self._take()

    def _take(self) -> list[str]:
        out, self._out = self._out, []
        return out

    def _early_sentences(self) -> None:
        """Say the finished sentences of a line that is still being written."""
        start = self._pending.lstrip()
        if self._fenced or not start or (not self._in_prose and _UNDECIDED.match(start)):
            return
        sentences, rest = _split(self._pending)
        if sentences:
            self._pending, self._in_prose, self._items = rest, True, 0
            for sentence in sentences:
                self._say(sentence)

    def _line(self, line: str) -> None:
        text = line.strip()
        in_prose, self._in_prose = self._in_prose, False
        if not in_prose:
            if text.startswith("```"):
                # Code written on one line opens and closes at once.
                if not (len(text) > 5 and text.endswith("```")):
                    self._fenced = not self._fenced
                self._note(CODE_NOTE)
                return
            if self._fenced or not text:
                return
            if text.startswith("|"):
                self._note(TABLE_NOTE)
                return
            if text.startswith("#"):  # a heading only labels what is on screen
                return
            if item := _ITEM.match(text):
                self._item(text[item.end() :])
                return
        self._items = 0
        sentences, rest = _split(text)
        for sentence in [*sentences, rest]:
            self._say(sentence)

    def _item(self, text: str) -> None:
        self._items += 1
        if self._items > LIST_ITEMS_SPOKEN or len(text.split()) > _ITEM_WORDS:
            self._items = LIST_ITEMS_SPOKEN + 1
            self._note(LIST_NOTE)
            return
        text = text.rstrip()
        self._say(text if text.endswith((".", "!", "?", "…", ":")) else f"{text}.")

    def _note(self, note: str) -> None:
        if note not in self._noted and not self._full:
            self._noted.add(note)
            self._out.append(note)

    def _say(self, raw: str) -> None:
        sentence = _clean(raw)
        if not sentence or self._full:
            return
        words = sentence.split()
        if self._words + len(words) > self.budget:
            self._full = True
            # A first sentence longer than the whole budget is cut, not dropped.
            if not self._words:
                self._out.append(" ".join(words[: self.budget]))
            self._out.append(REST_NOTE)
            return
        self._words += len(words)
        self._out.append(sentence)


def _split(text: str) -> tuple[list[str], str]:
    """The complete sentences at the start of ``text``, and what is left over."""
    sentences: list[str] = []
    start = 0
    for end in _SENTENCE_END.finditer(text):
        piece = text[start : end.end()]
        if piece.lower().endswith(_ABBREVIATIONS):
            continue
        sentences.append(piece.strip())
        start = end.end()
    return sentences, text[start:]


def spoken(text: str, budget: int = BUDGET_WORDS) -> list[str]:
    """The sentences to say for an answer that is already complete."""
    speech = SpokenText(budget)
    return [*speech.feed(text), *speech.flush()]
