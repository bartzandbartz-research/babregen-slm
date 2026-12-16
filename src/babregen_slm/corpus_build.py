# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Build the corpus of the coach: ``python -m babregen_slm.corpus_build`` (``make corpus``).

The corpus is written at development time and shipped as package data
(``src/babregen_slm/data/corpus.json``). Its sources are, in this order:

1. the pages of babregen-slm: ``README.md``, ``index.qmd`` and ``docs/*.qmd``,
2. the pages of babregen: ``README.md``, ``docs/*.qmd`` and ``docs/tutorials/*.qmd``,
3. the ``--help`` text of every command and subcommand of both command lines, taken from
   the argument parsers in this process.

The pages are cut at their headings into chunks, lightly stripped of Quarto markup. A
chunk longer than `MAX_CHARS` is split at the end of a paragraph. The file records the
versions of both packages and the SHA-256 of every source, so that a change of a source
shows. The output is sorted and holds no time, so that a rebuild without a change of a
source gives the same bytes.

No path of a study and no content of a study is a source. A path of this machine in a
source (``/Users/...``, ``/home/...``, ``/private/...``, the home directory) is replaced
by ``<home>`` or ``<tmp>``, and the builder reports each one.

    python -m babregen_slm.corpus_build --babregen-src ../babregen/src
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import sys
from collections.abc import Generator, Iterator, Sequence
from dataclasses import asdict
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import NamedTuple

from babregen_slm import __version__
from babregen_slm.corpus import Chunk

__all__ = [
    "FORMAT",
    "MAX_CHARS",
    "Part",
    "babregen_part",
    "build",
    "chunks_of",
    "help_chunks",
    "main",
    "render",
    "scrub",
    "slm_part",
]

FORMAT = 1
"""The version of the layout of the file."""

MAX_CHARS = 1200
"""The most characters of the text of a chunk; a longer section is split."""

DEFAULT_OUT = Path(__file__).resolve().parent / "data" / "corpus.json"

HELP_COLUMNS = "100"
"""The width of the help text, so that the text does not depend on the terminal."""

_END = r"[^\s'\"`)\]>,;:|]"
_HOME = re.compile(rf"(?:/Users|/home)/{_END}+?(?=/|$|[\s'\"`)\]>,;:|])")
_TEMP = re.compile(rf"(?:/private|/var/folders)/{_END}*")


class Part(NamedTuple):
    """What one package contributes to the corpus.

    Attributes:
        chunks (list[Chunk]): The chunks, pages first and ``--help`` text after them.
        sources (dict[str, str]): The SHA-256 of every source, by name.
        scrubbed (dict[str, int]): For a source, how many paths of this machine were
            replaced in it.
    """

    chunks: list[Chunk]
    sources: dict[str, str]
    scrubbed: dict[str, int]


# --- one page ---------------------------------------------------------------------------


def scrub(text: str) -> tuple[str, int]:
    """Replace every path of this machine in `text`; count them.

    The home directory ``/Users/NAME`` or ``/home/NAME`` becomes ``<home>`` and the rest of
    the path stays. A path below ``/private`` or ``/var/folders`` becomes ``<tmp>``.
    """
    home = str(Path.home())
    text, first = _TEMP.subn("<tmp>", text)
    text, second = _HOME.subn("<home>", text)
    third = 0
    if home and home != "/" and home in text:
        third = text.count(home)
        text = text.replace(home, "<home>")
    return text, first + second + third


_FRONT = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
_FENCE = re.compile(r"^(\s*)(```+|~~~+)(.*)$")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_ATTRS = re.compile(r"\s*\{[^{}]*\}\s*$")
_ID = re.compile(r"\{[^{}]*#([A-Za-z0-9_:.-]+)[^{}]*\}\s*$")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_SPAN_ATTR = re.compile(r"(?<=[\]`)])\{[.#][^{}]*\}")
_SHORTCODE = re.compile(r"\{\{<.*?>\}\}")
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_DIV = re.compile(r"^\s*:{3,}.*$")
_HIDDEN = re.compile(r"^#\|\s*(echo|include):\s*false\s*$", re.MULTILINE)


def _front(text: str) -> tuple[str, str]:
    """The title of a page from its YAML front matter, and the text without it."""
    found = _FRONT.match(text)
    if not found:
        return "", text
    title = ""
    for line in found[1].splitlines():
        if line.startswith("title:"):
            title = line.split(":", 1)[1].strip().strip("\"'")
    return title, text[found.end() :]


def _slug(heading: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", heading.lower()).strip("-")


def _plain_heading(text: str) -> str:
    text = _LINK.sub(r"\1", text)
    return re.sub(r"[`*_]", "", text).strip()


def _lines(text: str) -> Iterator[tuple[str, bool]]:
    """The lines of a page without the markup of Quarto, each with whether it is inside a
    fence of code. A cell whose options hide it is dropped; the other cells become fences
    of their language with their options removed."""
    text = _COMMENT.sub("", text)
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        found = _FENCE.match(lines[i])
        if not found:
            if not _DIV.match(lines[i]):
                yield lines[i], False
            i += 1
            continue
        indent, mark, info = found.groups()
        j = i + 1
        while j < len(lines) and not re.match(
            rf"^\s*{mark[0]}{{{len(mark)},}}\s*$", lines[j]
        ):
            j += 1
        body = lines[i + 1 : j]
        end = lines[j] if j < len(lines) else mark
        cell = re.fullmatch(r"\s*\{(\w+)[^}]*\}\s*", info)
        if cell:
            if _HIDDEN.search("\n".join(body)):
                i = j + 1
                continue
            info = cell[1]
            body = [b for b in body if not b.lstrip().startswith("#|")]
        yield f"{indent}{mark}{info.strip()}", True
        for line in body:
            yield line, True
        yield end, True
        i = j + 1


def _clean(line: str) -> str:
    line = _SHORTCODE.sub("", line)
    line = _LINK.sub(r"\1", line)
    line = _SPAN_ATTR.sub("", line)
    return re.sub(r"\*\*|__", "", line).rstrip()


def _split(block: str) -> list[str]:
    """Cut one block that is longer than `MAX_CHARS` at line ends, and a line longer than
    that at a space."""
    out: list[str] = []
    current = ""
    for line in block.split("\n"):
        while len(line) > MAX_CHARS:
            cut = line.rfind(" ", 0, MAX_CHARS)
            cut = cut if cut > 0 else MAX_CHARS
            line, rest = line[:cut], line[cut:].lstrip()
            if current:
                out.append(current)
                current = ""
            out.append(line)
            line = rest
        if current and len(current) + 1 + len(line) > MAX_CHARS:
            out.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        out.append(current)
    return out


def _pieces(text: str) -> list[str]:
    """The text of a section in pieces of at most `MAX_CHARS`, cut between paragraphs. A
    fence of code is one paragraph, whatever blank lines it holds."""
    blocks: list[str] = []
    current: list[str] = []
    fenced = False
    for line in text.split("\n"):
        if _FENCE.match(line):
            fenced = not fenced
        if not line.strip() and not fenced:
            if current:
                blocks.append("\n".join(current))
                current = []
            continue
        current.append(line)
    if current:
        blocks.append("\n".join(current))
    out: list[str] = []
    room = ""
    for block in blocks:
        for part in _split(block) if len(block) > MAX_CHARS else [block]:
            if room and len(room) + 2 + len(part) > MAX_CHARS:
                out.append(room)
                room = part
            else:
                room = f"{room}\n\n{part}" if room else part
    if room:
        out.append(room)
    return out


def chunks_of(text: str, source: str, fallback_title: str = "") -> list[Chunk]:
    """The chunks of one page: one for each section, or more if a section is long.

    Args:
        text: The page, as Markdown or Quarto.
        source: The name of the source, such as ``babregen docs/commands.qmd``.
        fallback_title: The title of a page without front matter that has no heading
            of the first level.
    """
    title, text = _front(text)
    stack: list[tuple[int, str]] = []
    anchor = ""
    body: list[str] = []
    out: list[Chunk] = []

    def flush() -> None:
        section = "\n".join(body).strip()
        body.clear()
        if not section:
            return
        path = tuple(h for _, h in stack)
        for piece in _pieces(section):
            out.append(
                Chunk(source, "doc", title or fallback_title, path, anchor, piece)
            )

    for line, fenced in _lines(text):
        found = None if fenced else _HEADING.match(line)
        if not found:
            body.append(line if fenced else _clean(line))
            continue
        flush()
        level = len(found[1])
        raw = found[2]
        explicit = _ID.search(raw)
        heading = _plain_heading(_ATTRS.sub("", raw))
        if level == 1 and (not title or heading == title):
            title, anchor = title or heading, ""
            stack.clear()
            continue
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, heading))
        anchor = explicit[1] if explicit else _slug(heading)
    flush()
    return out


# --- the help of a command line ---------------------------------------------------------


def _parsers(
    parser: argparse.ArgumentParser, words: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], argparse.ArgumentParser]]:
    """Every parser of a command line with its command words, depth first."""
    yield words, parser
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            seen: set[int] = set()
            for name, sub in sorted(action.choices.items()):
                if id(sub) not in seen:
                    seen.add(id(sub))
                    yield from _parsers(sub, (*words, name))


@contextlib.contextmanager
def _fixed_terminal() -> Generator[None]:
    saved = {k: os.environ.get(k) for k in ("COLUMNS", "NO_COLOR")}
    os.environ["COLUMNS"], os.environ["NO_COLOR"] = HELP_COLUMNS, "1"
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def help_chunks(
    parser: argparse.ArgumentParser, program: str
) -> tuple[list[Chunk], dict[str, str]]:
    """The chunks and the hashes of the ``--help`` text of a command line.

    Args:
        parser: The argument parser of the program.
        program: Its name, such as ``babregen``.
    """
    chunks: list[Chunk] = []
    sources: dict[str, str] = {}
    with _fixed_terminal():
        for words, one in _parsers(parser):
            name = " ".join((program, *words, "--help"))
            text = one.format_help().strip()
            sources[name] = hashlib.sha256(text.encode()).hexdigest()
            command = " ".join(words)
            path = (command,) if command else ()
            for piece in _pieces(text):
                chunks.append(Chunk(name, "help", name, path, _slug(command), piece))
    return chunks, sources


# --- the sources ------------------------------------------------------------------------


def _pages(root: Path, patterns: Sequence[str]) -> list[Path]:
    found: set[Path] = set()
    for pattern in patterns:
        found.update(p for p in root.glob(pattern) if p.is_file())
    return sorted(found)


def _read_part(
    root: Path, package: str, patterns: Sequence[str]
) -> tuple[list[Chunk], dict[str, str], dict[str, int]]:
    chunks: list[Chunk] = []
    sources: dict[str, str] = {}
    scrubbed: dict[str, int] = {}
    for path in _pages(root, patterns):
        name = f"{package} {path.relative_to(root).as_posix()}"
        raw = path.read_bytes()
        sources[name] = hashlib.sha256(raw).hexdigest()
        text, found = scrub(raw.decode("utf-8"))
        if found:
            scrubbed[name] = found
        chunks.extend(chunks_of(text, name, path.stem))
    return chunks, sources, scrubbed


def slm_part(root: Path) -> Part:
    """The chunks of babregen-slm: its pages, then its ``--help`` text.

    Args:
        root: The root of the checkout of babregen-slm.
    """
    from babregen_slm.cli import build_parser

    chunks, sources, scrubbed = _read_part(
        root, "babregen-slm", ["README.md", "index.qmd", "docs/*.qmd"]
    )
    more, hashes = help_chunks(build_parser(), "babregen-slm")
    return Part([*chunks, *more], {**sources, **hashes}, scrubbed)


def babregen_part(root: Path) -> Part:
    """The chunks of babregen: its pages, then its ``--help`` text.

    Args:
        root: The root of the checkout of babregen, which holds ``README.md`` and
            ``docs/``. Not ``docs/reference``, ``docs/adr`` or ``_freeze``.
    """
    from babregen.cli import build_parser

    chunks, sources, scrubbed = _read_part(
        root, "babregen", ["README.md", "docs/*.qmd", "docs/tutorials/*.qmd"]
    )
    more, hashes = help_chunks(build_parser(), "babregen")
    return Part([*chunks, *more], {**sources, **hashes}, scrubbed)


def babregen_root(given: str | Path) -> Path:
    """The checkout of babregen from the directory that the person names: its root, or
    its ``src`` (which ``BABREGEN_SRC`` of the Makefile names).

    Raises:
        FileNotFoundError: If neither holds the pages of babregen.
    """
    base = Path(given).resolve()
    for root in (base, base.parent):
        if (root / "docs").is_dir() and (root / "README.md").is_file():
            return root
    raise FileNotFoundError(f"{given} holds no checkout of babregen (README.md, docs/)")


def build(slm_root: Path, babregen_dir: Path) -> tuple[dict, dict[str, int]]:
    """The corpus as a dictionary, and what the scrubber replaced, by source.

    Args:
        slm_root: The root of the checkout of babregen-slm.
        babregen_dir: The checkout of babregen, or its ``src``.
    """
    slm = slm_part(slm_root)
    core = babregen_part(babregen_root(babregen_dir))
    try:
        core_version = version("babregen")
    except PackageNotFoundError:  # pragma: no cover - babregen is a dependency
        core_version = "0+unknown"
    scrubbed = {**slm.scrubbed, **core.scrubbed}
    data = {
        "format": FORMAT,
        "packages": {"babregen": core_version, "babregen-slm": __version__},
        "sources": dict(sorted({**slm.sources, **core.sources}.items())),
        "scrubbed": dict(sorted(scrubbed.items())),
        "chunks": [asdict(c) for c in [*slm.chunks, *core.chunks]],
    }
    return data, scrubbed


def render(data: dict) -> str:
    """The file as text: the header, then one chunk on each line. Deterministic."""
    head = {k: v for k, v in data.items() if k != "chunks"}
    lines = [json.dumps(c, ensure_ascii=False, sort_keys=True) for c in data["chunks"]]
    first = json.dumps(head, ensure_ascii=False, sort_keys=True, indent=1)
    return first[:-2] + ',\n "chunks": [\n' + ",\n".join(lines) + "\n]\n}\n"


def main(argv: Sequence[str] | None = None) -> int:
    """Write the corpus; print what the scrubber replaced."""
    parser = argparse.ArgumentParser(
        prog="python -m babregen_slm.corpus_build", description=__doc__.split("\n")[0]
    )
    parser.add_argument(
        "--babregen-src",
        required=True,
        help="the checkout of babregen, or its src directory (BABREGEN_SRC)",
    )
    parser.add_argument(
        "--slm-root",
        default=str(Path(__file__).resolve().parents[2]),
        help="the checkout of babregen-slm (default: the one of this module)",
    )
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="the file to write")
    args = parser.parse_args(argv)
    try:
        data, scrubbed = build(Path(args.slm_root), Path(args.babregen_src))
    except FileNotFoundError as exc:
        print(f"corpus_build: {exc}", file=sys.stderr)
        return 2
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    text = render(data)
    out.write_text(text, encoding="utf-8")
    for name, count in scrubbed.items():
        print(f"scrubbed {count} path(s) of this machine in {name}")
    print(
        f"{len(data['chunks'])} chunks of {len(data['sources'])} sources, "
        f"{len(text.encode())} bytes: {out}"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
