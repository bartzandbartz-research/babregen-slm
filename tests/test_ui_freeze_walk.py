# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The walk from the setup page through the freeze to the first step of the study.

The walk of a whole study (`tests/test_ui_whole_study.py`) starts from a project that is frozen
already, and its terminal path and its browser path are compared file by file, so it is not
started from the press. This walk takes the browser path from the unfrozen project: the setup
page, the one press, the result, and the page Study, whose next action is the first step of
the study.
"""

from __future__ import annotations

import html as _html
import re

from freeze_project import (
    RECORD,
    TAG,
    add_templates,
    browsing,
    hash_the_model,
    highlighted,
    main_of,
    text,
)


def form_of(page: str, action: str) -> dict[str, str]:
    """The hidden fields of the form that posts to `action`, as a browser would send them."""
    form = re.search(
        rf'<form method="post" action="{action}">(.*?)</form>', page, re.DOTALL
    )
    assert form, action
    return {
        k: _html.unescape(v)
        for k, v in re.findall(
            r'<input type="hidden" name="([^"]+)" value="([^"]*)"', form[1]
        )
    }


def test_from_the_setup_page_through_the_freeze_to_the_first_step_of_the_study(
    git_repo,
):
    add_templates(git_repo)
    hash_the_model(git_repo)
    with browsing(git_repo) as web:
        setup = web.get("/").body
        assert highlighted(setup) == ["button Freeze the study as t"]
        study = web.get("/study").body
        assert highlighted(study) == ["/#freeze"]
        assert "Freeze the study" in text(main_of(study))

        sent = form_of(setup, "/freeze")
        done = web.get(web.post("/freeze", sent).headers["location"]).body
        assert f"froze the study: {RECORD}, tag {TAG}" in text(done)
        assert 'href="/study"' in done

        after = web.get("/study").body
        lead = re.search(r'<div class="lead[^"]*"><h2>(.*?)</h2>', after).group(1)
        assert "Freeze" not in lead, lead
        assert (
            lead == "Next: write the setup file pytest.log"
        )  # the hash is there already
        again = web.get("/").body
        assert "Freeze the study as" not in again and TAG in text(main_of(again))
