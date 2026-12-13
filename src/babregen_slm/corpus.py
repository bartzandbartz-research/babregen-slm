# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The corpus of the coach: the documentation of both packages, and a search in it.

The corpus is one file of package data, ``data/corpus.json``. It is built at development
time by `babregen_slm.corpus_build` from the documentation pages and the ``--help`` text
of babregen and babregen-slm, and it is loaded from the package and from nowhere else.
It holds no path of a study and no content of a study, and no function of this module
takes a project root.

The search is BM25 over the chunks, computed when the corpus is loaded, with the standard
library only. A chunk is one section of a page. The words of its headings count more than
the words of its text, and a chunk whose heading or command name appears in the query as a
phrase ("gate prepare") is boosted.

    >>> from babregen_slm import corpus
    >>> hits = corpus.search("what does gate prepare do", "next action: prepare", 4000)
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import cache
from importlib import resources

__all__ = [
    "BOOST",
    "Chunk",
    "Corpus",
    "load",
    "search",
    "terms",
]

BOOST = 1.5
"""The factor for a chunk whose heading or command name occurs in the query as a phrase."""

HEADING_WEIGHT = 3
"""How many times the words of the heading count as words of the chunk."""

SITUATION_WEIGHT = 0.25
"""The weight of a word of the situation against a word of the question."""

RELATIVE_CUT = 0.4
"""A chunk with less than this share of the best score is no excerpt."""

MAX_EXCERPTS = 6
"""The most chunks that a search returns."""

FRAME = 40
"""The characters that the label and the marks of an excerpt cost beside its text."""

_K1 = 1.5
_B = 0.75

_STOP = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "can",
        "could",
        "do",
        "does",
        "for",
        "from",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "should",
        "so",
        "than",
        "that",
        "the",
        "then",
        "there",
        "this",
        "to",
        "was",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
    }
)

_WORD = re.compile(r"-{0,2}[a-z0-9_]+(?:[.\-/][a-z0-9_]+)*")
_PART = re.compile(r"[a-z0-9_]+")


def _stem(word: str) -> str:
    """A light stem: a plural, an ``-ed``, an ``-ing`` and a final ``e`` are cut."""
    if len(word) <= 4 or not word.isalpha():
        return word
    for suffix in ("ing", "ed", "es"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            break
    else:
        if word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
    if word.endswith("e") and len(word) > 3:
        word = word[:-1]
    return word


def terms(text: str) -> list[str]:
    """The search terms of a text, in order.

    A word is lowercased and kept whole, so ``--figures``, ``ui.toml`` and ``gate-prepare``
    are terms. A word with a dash, a dot or a slash also gives its parts, so that
    ``gate prepare`` finds ``gate-prepare`` and ``strict`` finds ``--strict``. Words that
    carry no meaning (``the``, ``how``) are dropped.
    """
    out: list[str] = []
    for word in _WORD.findall(text.lower()):
        if _PART.fullmatch(word):
            if word not in _STOP:
                out.append(_stem(word))
            continue
        out.append(word)
        out.extend(_stem(p) for p in _PART.findall(word) if p not in _STOP)
    return out


def _plain(text: str) -> list[str]:
    """The words of a heading or a command name for the test of a phrase."""
    return [_stem(p) for p in _PART.findall(text.lower()) if p not in _STOP]


@dataclass(frozen=True)
class Chunk:
    """One section, or a part of a long one, of a page or of a ``--help`` text.

    Attributes:
        source (str): The page or the command, such as ``babregen docs/commands.qmd``.
        kind (str): ``"doc"`` for a page, ``"help"`` for the help text of a command.
        title (str): The title of the page.
        path (tuple[str, ...]): The headings above the text, outermost first. For a help
            text, the command without the program, such as ``("gate prepare",)``.
        anchor (str): The id of the section in the page; ``""`` if it has none.
        text (str): The text, lightly stripped of markup.
    """

    source: str
    kind: str
    title: str
    path: tuple[str, ...]
    anchor: str
    text: str

    @property
    def ref(self) -> str:
        """The name of the section as a reference, ``source#anchor``."""
        return f"{self.source}#{self.anchor}" if self.anchor else self.source

    @property
    def label(self) -> str:
        """The name of the section for a person: the page and the section."""
        if self.kind == "help" or not self.path:
            return self.source
        return f"{self.source}, section {self.path[-1]}"

    @property
    def heading(self) -> str:
        """The words that name the section: the last heading, or the command."""
        return self.path[-1] if self.path else ""


class Corpus:
    """The chunks and the index of their terms.

    Args:
        chunks: The chunks.
        packages: The versions of the packages that the corpus was built from.
        sources: The SHA-256 of every source, by name.
    """

    def __init__(
        self,
        chunks: tuple[Chunk, ...] | list[Chunk],
        packages: dict[str, str] | None = None,
        sources: dict[str, str] | None = None,
    ) -> None:
        self.chunks = tuple(chunks)
        self.packages = dict(packages or {})
        self.sources = dict(sources or {})
        self._tf: list[Counter[str]] = []
        self._len: list[int] = []
        self._phrase: list[list[str]] = []
        frequency: Counter[str] = Counter()
        for chunk in self.chunks:
            words = terms(chunk.text)
            head = terms(f"{chunk.title} {' '.join(chunk.path)}")
            tf = Counter(words)
            for term in head:
                tf[term] += HEADING_WEIGHT
            for term in terms(chunk.heading):
                tf[term] += HEADING_WEIGHT
            self._tf.append(tf)
            self._len.append(sum(tf.values()))
            self._phrase.append(_plain(chunk.heading))
            frequency.update(tf.keys())
        self._df = frequency
        self._avg = (sum(self._len) / len(self._len)) if self._len else 1.0

    def scores(self, question: str, situation_words: str = "") -> list[float]:
        """The BM25 score of every chunk for the question and the words of the situation."""
        weight: dict[str, float] = {}
        for term in terms(situation_words):
            weight[term] = SITUATION_WEIGHT
        for term in terms(question):
            weight[term] = 1.0
        asked = _plain(question)
        n = len(self.chunks)
        out = []
        for tf, length, phrase in zip(self._tf, self._len, self._phrase):
            score = 0.0
            norm = _K1 * (1 - _B + _B * length / self._avg)
            for term, w in weight.items():
                freq = tf.get(term, 0)
                if freq:
                    df = self._df[term]
                    idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
                    score += w * idf * freq * (_K1 + 1) / (freq + norm)
            if score and phrase and _inside(phrase, asked):
                score *= BOOST
            out.append(score)
        return out

    def search(
        self, question: str, situation_words: str, budget: int
    ) -> tuple[Chunk, ...]:
        """The best chunks for a question, as many as fit into `budget` characters.

        Args:
            question: The words of the person.
            situation_words: The name of the next action and of its command, which weigh
                less than the question. They make "what does this step do?" find the
                section of the step.
            budget: The most characters of the text of the chunks, with `FRAME` for each.

        Returns:
            tuple[Chunk, ...]: The chunks, best first; empty if nothing matches. A chunk
                that does not fit is skipped, a smaller one that follows may fit.
        """
        if budget <= 0 or not self.chunks:
            return ()
        scored = self.scores(question, situation_words)
        order = sorted(range(len(scored)), key=lambda i: (-scored[i], i))
        best = scored[order[0]]
        if best <= 0:
            return ()
        chosen: list[Chunk] = []
        left = budget
        for i in order:
            if scored[i] < RELATIVE_CUT * best or len(chosen) == MAX_EXCERPTS:
                break
            cost = len(self.chunks[i].text) + FRAME
            if cost <= left:
                chosen.append(self.chunks[i])
                left -= cost
        return tuple(chosen)


def _inside(phrase: list[str], words: list[str]) -> bool:
    """Whether `phrase` occurs in `words` as consecutive words."""
    size = len(phrase)
    return any(words[i : i + size] == phrase for i in range(len(words) - size + 1))


def _chunk(raw: dict) -> Chunk:
    return Chunk(
        source=raw["source"],
        kind=raw["kind"],
        title=raw["title"],
        path=tuple(raw["path"]),
        anchor=raw["anchor"],
        text=raw["text"],
    )


@cache
def load() -> Corpus:
    """The corpus of the package, read once. It is the file ``data/corpus.json``; no
    other file and no directory of a project is read."""
    raw = (resources.files("babregen_slm") / "data" / "corpus.json").read_text("utf-8")
    data = json.loads(raw)
    return Corpus(
        [_chunk(c) for c in data["chunks"]], data["packages"], data["sources"]
    )


def search(question: str, situation_words: str, budget: int) -> tuple[Chunk, ...]:
    """`Corpus.search` of the corpus of the package."""
    return load().search(question, situation_words, budget)
