# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The page shell, tables, badges, forms and editor links of the interface.

Pages are built with f-strings. Every dynamic value goes through `esc`, and the helpers
here escape what they are given; text that is already HTML is wrapped in `Html` by the
helper that made it and passes through unchanged. A function in this module never takes a
free string as markup.

The style sheet is that of the review pages (`babregen.review.page.STYLE`) plus a few
rules for the navigation, badges and facts. Both are served from fixed routes of the same
origin, so a page carries no inline style or script and the content security policy needs
no hash.
"""

from __future__ import annotations

import html as _html
import re
from collections.abc import Iterable, Sequence
from pathlib import Path
from urllib.parse import quote

from babregen.review.page import STYLE as REVIEW_STYLE

__all__ = [
    "EXTRA_STYLE",
    "SCRIPT",
    "Html",
    "Wide",
    "badge",
    "cell",
    "counted",
    "editor_link",
    "esc",
    "external",
    "form",
    "link",
    "page",
    "select",
    "stylesheet",
    "table",
    "with_file_links",
]

EXTRA_STYLE = """\
nav.nav a{color:#fff;margin-right:.9rem}
.bar .count{margin-left:auto}
.badge{display:inline-block;padding:0 .55rem;border-radius:1rem;font-size:.8rem;border:1px solid #888;background:#fff}
.badge.ok{border-color:#1d6b2f;color:#1d6b2f}
.badge.result{border-color:#8a5a00;color:#8a5a00}
.badge.failed,.badge.interrupted{border-color:#a01818;color:#a01818}
.badge.running{border-color:#1f3a5f;color:#1f3a5f}
input[type=file]{display:block;margin-top:.4rem;font:inherit;font-weight:400}
dl.facts{display:grid;grid-template-columns:max-content 1fr;gap:.2rem 1rem;margin:.5rem 0}
dl.facts dt{font-weight:600}dl.facts dd{margin:0}
.log{font:13px/1.45 ui-monospace,Menlo,monospace;white-space:pre-wrap}
.diff .add{background:#e6f2e8;color:#1d6b2f}.diff .del{background:#fbe9e9;color:#a01818}
.note{color:#555;font-size:.9rem}
.report{border-left:.4rem solid #1d6b2f;padding:.35rem .8rem;margin:.8rem 0}
.prose{max-width:46rem;line-height:1.6}
.prose p{margin:.5rem 0}
ol.clauses{list-style:none;margin:.5rem 0;padding:0}
ol.clauses li{position:relative;margin:0 0 .7rem;padding-left:3rem}
ol.clauses li::before{content:"(" attr(value) ")";position:absolute;left:0;color:#555;font-variant-numeric:tabular-nums}
.prose code{font:.9em ui-monospace,Menlo,monospace;background:#eeeee8;padding:0 .2rem;border-radius:.2rem}
.progress{display:flex;gap:2px;margin:.5rem 0 .2rem}
.seg{flex:1;min-width:0;height:1.4rem;border-radius:3px;background:#e4e4de;color:#fff;font-size:.72rem;line-height:1.4rem;text-align:center;overflow:hidden}
.seg.accepted,.seg.done{background:#1f3a5f}.seg.rejected{background:#fff;color:#a01818;border:2px solid #a01818;line-height:1.15rem}
.seg.now{background:#fff;color:#1f3a5f;border:2px solid #1f3a5f;line-height:1.15rem;font-weight:700}
.legend{font-size:.82rem;color:#555;margin:.2rem 0 .6rem}.legend>span{margin-right:1rem;white-space:nowrap}
.legend .seg{display:inline-block;width:1.2rem;vertical-align:middle}
.busy{height:.6rem;border-radius:3px;background:#e4e4de;overflow:hidden;margin:.5rem 0 .6rem}
.busy>span{display:block;width:30%;height:100%;border-radius:3px;background:#1f3a5f;animation:busy 1.6s ease-in-out infinite alternate}
@keyframes busy{from{margin-left:0}to{margin-left:70%}}
@media (prefers-reduced-motion:reduce){.busy>span{animation:none;width:100%;opacity:.45}}
.lead{border:1px solid #1f3a5f;border-left-width:.4rem;border-radius:.3rem;padding:.2rem 1rem .6rem;margin:1rem 0;background:#fff}
.lead.stop{border-color:#a01818}.lead.done{border-color:#1d6b2f}
.lead h2{margin-top:.6rem}
.lead .warning{color:#a01818;font-weight:700}
a.go{display:inline-block;padding:.35rem .9rem;border:1px solid #1f3a5f;border-radius:.3rem;background:#1f3a5f;color:#fff;text-decoration:none}
label.text .note,fieldset .note{display:block;font-weight:400}
label.text select,label.text input[type=number]{display:block;margin-top:.2rem;font:inherit;max-width:100%}
label.text input[type=number]{width:9rem}
.about{background:#fff;border:1px solid #d8d8d2;border-radius:8px;padding:.6rem 1rem;margin:.8rem 0}
.about p{margin:.3rem 0}
h2{margin-top:1.4rem}
nav.nav a[aria-current]{font-weight:700;text-decoration:none;border-bottom:2px solid #fff}
ol.steps{list-style:none;display:flex;flex-wrap:wrap;gap:.3rem .4rem;padding:0;margin:.6rem 0 0;font-size:.85rem}
ol.steps li{padding:.1rem .6rem;border:1px solid #c9c9c2;border-radius:1rem;background:#fff;color:#666}
ol.steps li.done{color:#1d6b2f;border-color:#1d6b2f}
ol.steps li.here{color:#1f3a5f;border:2px solid #1f3a5f;font-weight:700}
button{background:#fff;color:#1f3a5f}
.lead form button{padding:.45rem 1.1rem;border:1px solid #1f3a5f;border-radius:.3rem;background:#1f3a5f;color:#fff;font:inherit;font-weight:600;cursor:pointer}
.lead details{margin:.5rem 0}
.lead summary,main>details>summary{cursor:pointer;color:#555;font-size:.9rem}
main>details>summary{font-size:1.1rem;font-weight:600;color:inherit;margin-top:1.4rem}
aside.coach{background:#fff;border:1px solid #d8d8d2;border-radius:8px;padding:.2rem 1rem .8rem;margin:1rem;font-size:.92rem}
aside.coach h2{margin-top:.6rem;font-size:1.05rem}
aside.coach textarea{width:100%;box-sizing:border-box;font:inherit}
aside.coach form{border:0;margin:.4rem 0;padding:0}
aside.coach .answer{border-left:.25rem solid #1f3a5f;padding-left:.7rem;margin:.5rem 0;max-height:60vh;overflow-y:auto;overflow-wrap:anywhere}
aside.coach .answer p{margin:.4rem 0}aside.coach .answer ul,aside.coach .answer ol{margin:.3rem 0;padding-left:1.2rem}
aside.coach .asked{color:#555;white-space:pre-wrap}
@media (min-width:72rem){
.frame{display:grid;grid-template-columns:minmax(0,1fr) 22rem;align-items:start}
aside.coach{position:sticky;top:3.2rem;max-height:calc(100vh - 4.5rem);overflow:auto;margin:1rem 1rem 1rem 0}
}
"""
"""The rules that the interface adds to the style sheet of the review pages."""

SCRIPT = """\
(function () {
"use strict";
var seconds = Number(document.body.getAttribute("data-refresh") || 0);
if (seconds > 0) {
  window.setTimeout(function () { window.location.reload(); }, seconds * 1000);
}
var clock = document.getElementById("clock");
if (clock) {
  var server = Number(clock.getAttribute("data-server-time"));
  var limit = Number(clock.getAttribute("data-limit"));
  var gap = Math.abs(Date.now() / 1000 - server);
  if (gap > limit) {
    clock.className = "error";
    clock.textContent = "The clock of this browser differs from the clock of the server by " +
      Math.round(gap) + " seconds; the limit of this step is " + limit + " seconds. Set the " +
      "clock before you open the page: the times of your answers are compared with the times of this machine.";
  }
}
})();
"""
"""The one script of the interface. It reloads a page that waits for a job, and
on the page of a review directory it compares the clock of the browser with the clock that the
server wrote into the page, and warns above the limit of the step. It reads two attributes of
the page and writes one warning; it reads no stored answer of a review page, sends nothing and
makes no request."""

SCRIPT_PATH = "/static/ui.js"
STYLE_PATH = "/static/style.css"


class Html(str):
    """Text that is already HTML. A helper of this module makes it; nothing else should."""

    __slots__ = ()


def esc(value: object) -> str:
    """`value` as HTML text, quotes included."""
    return _html.escape(str(value), quote=True)


def cell(value: object) -> str:
    """`value` as the content of a table cell: `Html` as it is, anything else escaped."""
    return value if isinstance(value, Html) else esc(value)


def counted(n: int, noun: str, plural: str | None = None) -> str:
    """A count with its noun in the right number: ``1 run``, ``0 runs``, ``2 runs``."""
    return f"{n} {noun if n == 1 else plural or noun + 's'}"


def link(
    href: str, text: object, *, new_tab: bool = False, kind: str | None = None
) -> Html:
    """A link to a route of the interface; the text is escaped.

    Args:
        href: An address that the server built, such as ``/jobs/<id>``. It must start
            with ``/`` and not with ``//``; anything else is shown as plain text.
        text: The visible text.
        new_tab: Whether it opens in a new tab.

    """
    # a browser drops tabs and line ends from an address before it reads it
    bare = "".join(c for c in href if c >= " " and c != "\x7f")
    if bare != href or not href.startswith("/") or href.startswith(("//", "/\\")):
        return Html(esc(text))
    target = ' target="_blank" rel="noopener"' if new_tab else ""
    look = f' class="badge {_kind(kind)}"' if kind is not None else ""
    return Html(f'<a href="{esc(href)}"{look}{target}>{esc(text)}</a>')


def external(url: str, text: object) -> Html:
    """A link to a page of the documentation of babregen, which opens in a new tab. Only an
    ``https://`` address is a link; anything else is shown as plain text."""
    if not url.startswith("https://") or any(c <= " " or c == "\x7f" for c in url):
        return Html(esc(text))
    return Html(f'<a href="{esc(url)}" target="_blank" rel="noopener">{esc(text)}</a>')


def editor_link(path: Path, line: int | None = None, text: str | None = None) -> Html:
    """A link that opens a file in VS Code, at a line if given.

    The address is built when the page is served from the absolute `path`; it is written
    nowhere.
    """
    where = quote(path.resolve().as_posix(), safe="/:")
    if line:
        where += f":{int(line)}"
    return Html(f'<a href="vscode://file{esc(where)}">{esc(text or path.name)}</a>')


_TAG = re.compile(r"<(/?)([A-Za-z0-9]*)[^>]*>")
_NAMED = re.compile(r"(?<![\w./~+-])([\w./~+-]*[\w~+-])(?::([0-9]+))?")
_NOT_LINKED = frozenset(
    {
        "a",
        "button",
        "label",
        "option",
        "script",
        "style",
        "summary",
        "textarea",
        "title",
    }
)
"""The elements whose text stays as it is: a link, what is pressed or typed, and what is
no text of the page."""


def with_file_links(page: str, root: Path) -> str:
    """A page in which every file of the project that it names opens in the editor.

    A name in the text of the page becomes a link if it is a file below `root`, given
    relative to `root` or in full, and no part of it is ``sealed``. A number after a colon
    is the line that the editor opens. A name that is no file yet stays plain text, and so
    does the text of the elements in `_NOT_LINKED`. The attributes of an element are never
    touched.
    """
    base = root.resolve()
    known: dict[str, Path | None] = {}

    def file_of(name: str) -> Path | None:
        if name not in known:
            known[name] = None
            path = Path(name)
            if ("/" in name or "." in name) and not {"..", "sealed"} & set(path.parts):
                try:
                    full = (base / path).resolve()
                    inside = full.is_relative_to(base) and full.is_file()
                    if inside and "sealed" not in full.relative_to(base).parts:
                        known[name] = full
                except OSError:
                    pass
        return known[name]

    def link(found: re.Match[str]) -> str:
        file = file_of(found[1])
        if file is None:
            return found[0]
        return editor_link(file, int(found[2]) if found[2] else None, text=found[0])

    out: list[str] = []
    at = closed = 0
    for tag in _TAG.finditer(page):
        text = page[at : tag.start()]
        out.append(text if closed else _NAMED.sub(link, text))
        out.append(tag[0])
        at = tag.end()
        if tag[2].lower() in _NOT_LINKED:
            closed = max(0, closed - 1) if tag[1] else closed + 1
    out.append(page[at:])
    return "".join(out)


def _kind(kind: str) -> str:
    return kind if kind in {"ok", "result", "failed", "interrupted", "running"} else ""


def badge(text: str, kind: str = "") -> Html:
    """A small state label; `kind` picks the colour (``ok``, ``result``, ``failed``,
    ``interrupted`` or ``running``)."""
    return Html(f'<span class="badge {_kind(kind)}">{esc(text)}</span>')


class Wide(Html):
    """The content of a table cell that spans the columns to the end of its row."""

    __slots__ = ()


def table(headers: Sequence[object], rows: Iterable[Sequence[object]]) -> Html:
    """A table; a cell that is not `Html` is escaped, and a `Wide` cell, the last of its
    row, spans the columns that are left."""
    head = "".join(f"<th>{esc(h)}</th>" for h in headers)

    def one(row: Sequence[object]) -> str:
        cells = []
        for at, c in enumerate(row):
            span = f' colspan="{len(headers) - at}"' if isinstance(c, Wide) else ""
            cells.append(f"<td{span}>{cell(c)}</td>")
        return "<tr>" + "".join(cells) + "</tr>"

    body = "".join(one(row) for row in rows)
    return Html(f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>")


def select(
    name: str,
    options: Iterable[tuple[str, str]],
    picked: str = "",
    blank: str = "choose",
    optional: bool = False,
    required: bool = False,
) -> Html:
    """A drop-down list; values and texts are escaped.

    Args:
        name: The form field.
        options: Value and text pairs.
        picked: The value that is selected, if it is one of the options.
        blank: The text of the first option, whose value is empty.
        optional: Whether the empty option stays when `picked` is an option: an empty
            value is then an answer. Otherwise the empty option is shown only as long as
            nothing is picked.
        required: Whether the browser refuses to send the form while the empty option is
            the chosen one.

    """
    listed = list(options)
    known = picked in [value for value, _ in listed]
    first = f'<option value="">{esc(blank)}</option>' if optional or not known else ""
    items = "".join(
        f'<option value="{esc(value)}"{" selected" if known and value == picked else ""}>'
        f"{esc(text)}</option>"
        for value, text in listed
    )
    must = " required" if required else ""
    return Html(f'<select name="{esc(name)}"{must}>{first}{items}</select>')


def form(action: str, token: str, inner: str, button: str = "Save") -> Html:
    """A POST form with the hidden token and a submit button.

    Args:
        action: A fixed route of the server.
        token: The token of the session; the server refuses a POST without it.
        inner: The fields, as HTML that the caller built with this module.
        button: The text of the button.

    """
    return Html(
        f'<form method="post" action="{esc(action)}">'
        f'<input type="hidden" name="token" value="{esc(token)}">'
        f'{inner}<p><button type="submit">{esc(button)}</button></p></form>'
    )


def page(
    *,
    title: str,
    project: str,
    counters: Sequence[tuple[str, object]],
    body: str,
    refresh: int = 0,
    nav: bool = True,
    here: str = "",
    aside: str = "",
) -> str:
    """One complete page: the sticky bar with the project name and counters, then ``<main>``.

    Args:
        title: The title of the page; escaped.
        project: The name of the project; escaped.
        counters: Label and value pairs for the right of the bar; both are escaped.
        body: The content of ``<main>``, as HTML built with this module.
        refresh: Seconds after which the page reloads itself; 0 for never.
        nav: Whether the bar links the pages of the interface. A refusal for a browser
            without a session links nothing, because every link would be refused too.
        here: The path of the page; the link of the bar that leads to it is marked.
        aside: A panel beside ``<main>``, as HTML built with this module; on a narrow
            window it follows the page.

    Returns:
        str: The document.

    """
    shown = " &nbsp; ".join(f"{esc(label)}: {esc(value)}" for label, value in counters)
    return (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{esc(title)} - babregen</title>"
        f'<link rel="stylesheet" href="{STYLE_PATH}"></head>'
        f'<body data-refresh="{int(refresh)}">'
        f'<div class="bar"><strong>babregen &middot; {esc(project)}</strong>'
        + (_nav(here) if nav else "")
        + f'<span class="count">{shown}</span></div>'
        + ('<div class="frame">' if aside else "")
        + f"<main><h1>{esc(title)}</h1>\n{body}\n</main>"
        + (f"{aside}</div>" if aside else "")
        + f'<script src="{SCRIPT_PATH}"></script></body></html>\n'
    )


NAV = (
    ("/", "Setup"),
    ("/study", "Study"),
    ("/jobs", "History"),
)
"""The links of the bar: the setup page that shows what the interface found, the study that
says what to do next, and the history of the jobs."""


def _nav(here: str) -> str:
    """The links of the bar; the one that leads to the page `here` is marked."""

    def at(address: str) -> bool:
        if address == "/":
            return here == "/"
        return here == address or here.startswith(address + "/")

    links = "".join(
        f'<a href="{address}"'
        + (' aria-current="page"' if at(address) else "")
        + f">{text}</a>"
        for address, text in NAV
    )
    return f'<nav class="nav">{links}</nav>'


def stylesheet() -> str:
    """The style sheet that ``/static/style.css`` serves."""
    return REVIEW_STYLE + EXTRA_STYLE
