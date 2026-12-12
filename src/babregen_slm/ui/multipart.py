# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The one upload of the interface: an answers file chosen in a file chooser.

A review page that the interface serves submits its answers by its own form. This upload is
the fallback for a page that was opened as a file and can only download: the person gives the
downloaded file to the interface unchanged. The upload is a ``multipart/form-data`` POST with exactly two
parts, the form token and the file, and this parser accepts nothing else. It is strict on
purpose: the standard library has no parser that refuses what it does not need, and an upload
is the one request whose body the server does not choose. Refused are: a boundary that is not
exactly one token of the characters that RFC 2046 allows, a body that does not start with the
first delimiter or end with the closing one, text after the closing delimiter, a part without
a header block, a header other than ``Content-Disposition`` (and ``Content-Type`` of the file),
a header twice, a ``Content-Transfer-Encoding``, a nested ``multipart``, a part name other
than ``token`` and ``answers``, a part twice or missing, a token with a file name, a file
without one, a file that is empty or larger than `MAX_UPLOAD`, and anything that is not
ASCII or UTF-8 in the headers. The bytes of the file are returned as they are; their meaning
is for ``intake`` alone.
"""

from __future__ import annotations

import re

__all__ = ["MAX_UPLOAD", "Upload", "boundary_of", "parse"]

MAX_UPLOAD = 1024 * 1024
"""The largest body of an upload, in bytes. An answers file of a gate or a coding is a few
kilobytes; a megabyte leaves room for long reasons and nothing else."""

BOUNDARY = re.compile(r"[0-9A-Za-z'()+_,\-./:=?]{1,70}")
"""A boundary: RFC 2046 characters without the space, 1 to 70 of them."""

_TYPE = re.compile(
    r'multipart/form-data;\s*boundary=(?:"([^"]*)"|([^";\s]*))', re.IGNORECASE
)
_DISPOSITION = re.compile(
    r'form-data; name="([A-Za-z0-9_]{1,32})"(?:; filename="([^"\\\r\n\x00-\x1f\x7f]{0,255})")?'
)
_HEADER = re.compile(r"([A-Za-z][A-Za-z0-9-]{0,63}):[ \t]*(.{0,300})")
_PART_TYPE = re.compile(
    r"[A-Za-z0-9!#$&^_.+-]{1,127}/[A-Za-z0-9!#$&^_.+-]{1,127}(?:;.{0,100})?"
)


class Upload:
    """What a valid upload holds.

    Attributes:
        token (str): The form token that the page carried.
        data (bytes): The bytes of the chosen file, exactly as sent.
    """

    def __init__(self, token: str, data: bytes) -> None:
        self.token = token
        self.data = data


def boundary_of(content_type: str) -> str:
    """The boundary of a ``multipart/form-data`` content type.

    Raises:
        ValueError: If the type is not exactly ``multipart/form-data`` with one boundary of
            the allowed characters.
    """
    found = _TYPE.fullmatch(content_type.strip())
    if found is None:
        raise ValueError("The upload must be multipart/form-data with one boundary.")
    boundary = found.group(1) if found.group(1) is not None else found.group(2)
    if not BOUNDARY.fullmatch(boundary):
        raise ValueError("The boundary of the upload is not valid.")
    return boundary


def _split(body: bytes, boundary: str) -> list[bytes]:
    delimiter = b"--" + boundary.encode("ascii")
    if not body.startswith(delimiter + b"\r\n"):
        raise ValueError("The upload does not start with its first delimiter.")
    rest = body[len(delimiter) + 2 :]
    parts: list[bytes] = []
    while True:
        end = rest.find(b"\r\n" + delimiter)
        if end < 0:
            raise ValueError("The upload has no closing delimiter.")
        parts.append(rest[:end])
        after = rest[end + 2 + len(delimiter) :]
        if after.startswith(b"--"):
            if after[2:] not in (b"", b"\r\n"):
                raise ValueError("There is data after the closing delimiter.")
            return parts
        if not after.startswith(b"\r\n"):
            raise ValueError("A delimiter of the upload is not followed by a line end.")
        rest = after[2:]
        if len(parts) > 2:
            raise ValueError("The upload has more than two parts.")


def _headers(block: bytes) -> dict[str, str]:
    try:
        text = block.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("A header of the upload is not UTF-8.") from None
    seen: dict[str, str] = {}
    for line in text.split("\r\n"):
        found = _HEADER.fullmatch(line)
        if found is None or any(ord(c) < 32 or ord(c) == 127 for c in line):
            raise ValueError("A header of the upload is malformed.")
        name = found.group(1).lower()
        if name in seen:
            raise ValueError(f"The header {name} occurs twice in a part.")
        seen[name] = found.group(2)
    return seen


def parse(body: bytes, content_type: str) -> Upload:
    """Parse an upload: one ``token`` field and one file in the field ``answers``.

    Args:
        body: The body of the request.
        content_type: The ``Content-Type`` header of the request.

    Returns:
        Upload: The token and the bytes of the file.

    Raises:
        ValueError: With the reason, for everything that the module docstring lists.
    """
    if len(body) > MAX_UPLOAD:
        raise ValueError(f"The upload is larger than {MAX_UPLOAD} bytes.")
    parts = _split(body, boundary_of(content_type))
    found: dict[str, tuple[bytes, str | None]] = {}
    for part in parts:
        block, divider, content = part.partition(b"\r\n\r\n")
        if not divider or not block:
            raise ValueError("A part of the upload has no header block.")
        headers = _headers(block)
        given = set(headers) - {"content-disposition", "content-type"}
        if given or "content-disposition" not in headers:
            raise ValueError("A part of the upload has a header that is not accepted.")
        disposition = _DISPOSITION.fullmatch(headers["content-disposition"])
        if disposition is None and "\\" in headers["content-disposition"]:
            raise ValueError(
                "The name of the chosen file holds a backslash, which is not accepted. "
                "Rename the file and choose it again."
            )
        if disposition is None:
            raise ValueError("A part of the upload is not a form-data field.")
        name, filename = disposition.group(1), disposition.group(2)
        kind = headers.get("content-type")
        if kind is not None and (
            kind.lower().startswith("multipart/") or not _PART_TYPE.fullmatch(kind)
        ):
            raise ValueError(
                "A part of the upload has a content type that is not accepted."
            )
        if name not in ("token", "answers") or name in found:
            raise ValueError(f"The part {name!r} is not accepted or occurs twice.")
        if (name == "token") != (filename is None) or (
            name == "token" and kind is not None
        ):
            raise ValueError("The token is no file, and the answers are one.")
        found[name] = (content, filename)
    if set(found) != {"token", "answers"}:
        raise ValueError("The upload needs the token and the answers file.")
    token, answers = found["token"][0], found["answers"]
    if not answers[0]:
        raise ValueError("No file was chosen, or it is empty.")
    if len(token) > 200 or not token.isascii():
        raise ValueError("The token is not valid.")
    return Upload(token.decode("ascii"), answers[0])
