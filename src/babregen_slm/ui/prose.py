# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A decision text as safe HTML for reading.

`render` turns a text of numbered clauses, such as the decision of a protocol record, into
paragraphs and one ordered list, and shows the inline marks ``**bold**``, ``*italic*`` and
backtick spans as ``strong``, ``em`` and ``code``. Every piece of the text is escaped before
it is put into the result: no tag, no link and no attribute comes from the text. The function
is total, deterministic and uses no regular expression on the text.
"""

from __future__ import annotations

from babregen_slm.ui import html

__all__ = ["render", "render_answer"]

_LABEL_MAX = 60
_STOPS = ".!?:()"
_SPAN_MAX = 400
"""The longest bold or italic span in characters. A mark whose partner is farther away stays
a character, so the work on a text is bounded by its length times this number."""


def _blocks(text: str) -> list[str]:
    """The paragraphs of `text`: blank lines separate, a single break is a space."""
    found: list[str] = []
    lines: list[str] = []
    for line in [*text.splitlines(), ""]:
        if line.strip():
            lines.append(line.strip())
        elif lines:
            found.append(" ".join(lines))
            lines = []
    return found


def _after_sentence(text: str, i: int) -> bool:
    """Whether the ``(`` at `i` follows the end of a sentence and a space."""
    if not text[i - 1].isspace():
        return False
    k = i - 1
    while k >= 0 and text[k].isspace():
        k -= 1
    return k >= 0 and text[k] in ".!?"


def _clause_at(text: str, i: int) -> tuple[int, int] | None:
    """``(number, end of the label)`` if a clause ``(N) Label:`` starts at `i`."""
    if text[i] != "(" or (i > 0 and not _after_sentence(text, i)):
        return None
    j = i + 1
    while j < len(text) and text[j].isascii() and text[j].isdigit():
        j += 1
    if j == i + 1 or text[j : j + 2] != ") " or j + 2 >= len(text):
        return None
    start = j + 2
    if not text[start].isupper():
        return None
    for k in range(start, min(len(text), start + _LABEL_MAX)):
        if text[k] == ":":
            return int(text[i + 1 : j]), k + 1
        if text[k] in _STOPS:
            return None
    return None


def _starts(text: str) -> list[tuple[int, int, int]]:
    """``(start, number, end of the label)`` of every clause start in `text`."""
    found = []
    for i in range(len(text)):
        hit = _clause_at(text, i)
        if hit:
            found.append((i, hit[0], hit[1]))
    return found


def _closer(text: str, start: int, strong: bool) -> int:
    """The index of the mark that closes a span whose content starts at `start`, or -1."""
    if start >= len(text) or text[start].isspace():
        return -1
    n = min(len(text), start + _SPAN_MAX)
    j = start
    while j < n:
        if text[j] == "`":
            k = text.find("`", j + 1)
            j = j + 1 if k < 0 else k + 1
            continue
        if text[j] == "*" and j > start and not text[j - 1].isspace():
            width = 2 if text.startswith("**", j) else 1
            if width == (2 if strong else 1) and (
                j + width >= len(text) or not text[j + width].isalnum()
            ):
                return j
            j += width
            continue
        j += 1
    return -1


def _inline(text: str, strong_ok: bool = True, em_ok: bool = True) -> str:
    """`text` with ``**``, ``*`` and backtick marks as HTML, everything else escaped.

    A span does not nest its own kind, so the depth is at most two. A bold or italic span
    is at most `_SPAN_MAX` characters long."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "`":
            j = text.find("`", i + 1)
            if j > i + 1:
                out.append(f"<code>{html.esc(text[i + 1 : j])}</code>")
                i = j + 1
                continue
        elif ch == "*" and (i == 0 or not text[i - 1].isalnum()):
            strong = text.startswith("**", i)
            width = 2 if strong else 1
            end = (
                _closer(text, i + width, strong)
                if (strong_ok if strong else em_ok)
                else -1
            )
            if end > 0:
                tag = "strong" if strong else "em"
                inner = _inline(
                    text[i + width : end], strong_ok and not strong, em_ok and strong
                )
                out.append(f"<{tag}>{inner}</{tag}>")
                i = end + width
                continue
        out.append(html.esc(ch))
        i += 1
    return "".join(out)


def _paragraph(text: str) -> str:
    return f"<p>{_inline(text)}</p>"


def _list(text: str, starts: list[tuple[int, int, int]]) -> str:
    """The paragraph above the first clause, if any, and the list of the clauses."""
    out = [_paragraph(text[: starts[0][0]].strip())] if starts[0][0] else []
    items = []
    for k, (begin, number, label_end) in enumerate(starts):
        stop = starts[k + 1][0] if k + 1 < len(starts) else len(text)
        label_start = text.index(" ", begin) + 1
        label = html.esc(text[label_start:label_end])
        rest = _inline(text[label_end:stop].strip())
        items.append(f'<li value="{number}"><strong>{label}</strong> {rest}</li>')
    out.append('<ol class="clauses">' + "".join(items) + "</ol>")
    return "".join(out)


def _item(line: str) -> tuple[str, str] | None:
    """The kind of list (``ul`` or ``ol``) and the text of a line that is a list item."""
    if line[:2] in ("- ", "* "):
        return "ul", line[2:].strip()
    head, dot, rest = line.partition(". ")
    if dot and head.isdigit() and len(head) <= 3:
        return "ol", rest.strip()
    return None


def render_answer(text: str) -> html.Html:
    """The answer of a model as safe HTML: paragraphs, lists and headings line by line.

    A line that starts with ``- ``, ``* `` or a number and a full stop is a list item, a
    line that starts with ``#`` is a heading, shown as a bold line, and other lines form
    paragraphs. The inline marks are those of `render`. Every piece of the text is escaped,
    so no tag, no link and no attribute comes from the model.

    Examples:
        ```{python}
        from babregen_slm.ui.prose import render_answer

        print(render_answer("**Next:** press *Run*.\\n- one\\n- `two`"))
        ```
    """
    out: list[str] = []
    words: list[str] = []
    items: list[str] = []
    kind = ""

    def close() -> None:
        nonlocal kind
        if words:
            out.append(_paragraph(" ".join(words)))
            words.clear()
        if items:
            out.append(
                f"<{kind}>" + "".join(f"<li>{i}</li>" for i in items) + f"</{kind}>"
            )
            items.clear()
        kind = ""

    for raw in [*text.splitlines(), ""]:
        line = raw.strip()
        found = _item(line)
        if not line:
            close()
        elif line.startswith("#"):
            close()
            out.append(
                f"<p><strong>{_inline(line.lstrip('#').strip(), False)}</strong></p>"
            )
        elif found:
            if words or (items and kind != found[0]):
                close()
            kind = found[0]
            items.append(_inline(found[1]))
        elif items:
            items[-1] += " " + _inline(line)
        else:
            words.append(line)
    return html.Html("".join(out))


def render(text: str) -> html.Html:
    """`text` as paragraphs and, if its clauses are numbered 1 to n (n of 2 or more), a list."""
    out = []
    for block in _blocks(text):
        starts = _starts(block)
        numbers = [s[1] for s in starts]
        if len(starts) >= 2 and numbers == list(range(1, len(starts) + 1)):
            out.append(_list(block, starts))
        else:
            out.append(_paragraph(block))
    return html.Html("".join(out))
