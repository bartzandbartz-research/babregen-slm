"""Verify the rendered Quarto website under `_site/`.

Checks:
1. All expected top-level and guide HTML pages exist.
2. No unrendered Quarto shortcodes (`{{< ... >}}`) remain in rendered HTML.
3. No broken internal `.html` links exist across the site.
"""

from __future__ import annotations

import pathlib
import sys
import urllib.parse
from html.parser import HTMLParser

EXPECTED_PAGES: tuple[str, ...] = (
    "index.html",
    "docs/getting-started.html",
    "docs/tutorial.html",
    "docs/study.html",
    "docs/interface.html",
    "docs/coach.html",
    "docs/reference.html",
    "docs/architecture.html",
    "docs/releasing.html",
    "docs/cite.html",
)


class _LinkFinder(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            for key, val in attrs:
                if key == "href" and val:
                    self.hrefs.append(val)


def main(site_dir: pathlib.Path) -> int:
    missing = [rel for rel in EXPECTED_PAGES if not (site_dir / rel).is_file()]
    if missing:
        print(f"FAILED: missing rendered page(s): {missing}", file=sys.stderr)
        return 1

    unrendered: list[str] = []
    broken: list[tuple[str, str]] = []
    for html_path in sorted(site_dir.rglob("*.html")):
        text = html_path.read_text(encoding="utf-8")
        if "{{<" in text or ">}}" in text:
            unrendered.append(str(html_path))
        finder = _LinkFinder()
        finder.feed(text)
        for href in finder.hrefs:
            if href.startswith(("http://", "https://", "mailto:", "#", "javascript:")):
                continue
            clean = urllib.parse.urlparse(href).path
            if not clean:
                continue
            if not (html_path.parent / clean).resolve().exists():
                broken.append((str(html_path), href))

    if unrendered:
        print(f"FAILED: unrendered Quarto shortcodes in: {unrendered}", file=sys.stderr)
        return 1
    if broken:
        print(f"FAILED: broken internal link(s): {broken}", file=sys.stderr)
        return 1

    print(
        f"  OK: {len(EXPECTED_PAGES)} pages verified, "
        "0 unrendered shortcodes, 0 broken internal links"
    )
    return 0


if __name__ == "__main__":
    target = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path("_site")
    raise SystemExit(main(target))
