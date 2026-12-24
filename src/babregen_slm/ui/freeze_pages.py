# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The freeze of a study as it is shown and pressed: the block of the setup page and the
presses behind it.

The block shows, before any press, the record as babregen will write it, the generator table
of the plan and the files, and its one control says in its label and in the sentence beside
it everything that it does. The presses are ``POST /freeze`` (the freeze), ``POST
/freeze/hash`` (hash the model file, which the freeze waits for), ``POST /freeze/branch``
(``git switch -c study`` for a detached head) and, on the result page of the freeze, ``POST
/push/<job>`` (push the branch and the tag). A request carries the digest of what the page
showed, never a name, a path or a value: `babregen_slm.ui.freeze` builds everything from the
project. The page of the next study (`next_block`) shows the same block for the study after
a finished one, and its press sends the field ``next`` with it.

The one value that a person enters is the context length of the plan (``POST
/freeze/context``). It is a positive whole number, kept in the file ``context-length`` of the
state directory, which is below the git directory and is never committed. The preview is
built with it, so the press of the freeze still carries only the digest.

On the page of the next study the person also chooses the units and the seeds of its plan
(``POST /study/next/choice``). The choice is kept in the file ``next-study`` of the state
directory, with the name of the study that it follows. The preview is built with it too.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from babregen import studyplan
from babregen._tools import ConfigurationError

from babregen_slm.lmstudio import DEFAULT_CONTEXT_LENGTH, EARLIER_CONTEXT_LENGTH
from babregen_slm.preflight import setup_hash
from babregen_slm.ui import (
    agents,
    commit,
    config,
    detected,
    freeze,
    guide,
    html,
    improve,
    prose,
    state,
)
from babregen_slm.ui.jobs import Job
from babregen_slm.ui.web import (
    App,
    Request,
    Response,
    Route,
    problem,
    redirect,
    start,
)

__all__ = [
    "FREEZE_TITLE",
    "NEXT_TITLE",
    "ROUTES",
    "TUTORIAL",
    "approval_lead",
    "approval_notice",
    "block",
    "choice_press",
    "chosen_context",
    "context_press",
    "hash_press",
    "last_press",
    "leads_back",
    "next_block",
    "offer",
    "press",
    "push_option",
    "push_press",
]

FREEZE_TITLE = "Freeze the study"
NEXT_TITLE = "The next study"
BRANCH_TITLE = "Create the branch study"
HASH_PRESS = "Hash the model file"

TUTORIAL = (
    "https://advm1.gm.fh-koeln.de/~bartz/babregen/docs/tutorials/"
    "full-workflow-setup.html#sec-fw-freeze"
)
"""The section of the tutorial of babregen that freezes a study in a terminal."""

HASH_TITLE = "write model-sha256.txt"
"""The title of the job that hashes the model file: the setup page names a running job by
this file."""


def leads_back(job: Job) -> bool:
    """Whether `job` is a press of the freeze block that ended ``ok``: the page of its
    result has nothing to say that the setup page does not, so the browser goes back there
    (`last_press` says what the press did). A press that failed stays on its page."""
    if job.exit_class != "ok":
        return False
    return job.kind == "freeze-branch" or (
        job.kind == "setup" and job.inputs.get("press") == "freeze"
    )


def last_press(app: App) -> str:
    """The line of the setup page on what the last press of the freeze block did; ``""`` if
    the newest job is no such press (`leads_back`)."""
    jobs = app.store.all()
    if not jobs or not leads_back(jobs[0]):
        return ""
    job = jobs[0]
    said = job.summary
    if job.kind == "setup":
        digest = setup_hash(app.project.root, f"regen/runs/{freeze.STUDY}")
        said += f", hash {digest[:8]}\u2026" if digest else ""
    return f'<p class="note" id="last-press">Last press: {html.esc(said)}.</p>'


CONTEXT_FILE = "context-length"
"""The file of the state directory that keeps the context length that the person chose."""

CONTEXT_TITLE = "The context length"

CONTEXT_MEANING = (
    "The request and the reply of the model share the context length. A larger value "
    "gives a reasoning model room and costs memory and time, and a study at another value "
    "is not directly comparable with an older study."
)
"""The one sentence pair of the setup page on what the context length means."""


def chosen_context(app: App) -> int:
    """The context length of the plan of a new study: what the person entered on the setup
    page, or `babregen_slm.lmstudio.DEFAULT_CONTEXT_LENGTH` if they entered nothing."""
    try:
        text = (app.project.state_dir / CONTEXT_FILE).read_text(encoding="utf-8")
    except (OSError, ValueError):  # no file, or one that is no text
        return DEFAULT_CONTEXT_LENGTH
    return _whole(text) or DEFAULT_CONTEXT_LENGTH


def _whole(text: str) -> int:
    """`text` as a positive whole number in decimal digits, or 0 if it is none."""
    text = text.strip()
    if not (text.isascii() and text.isdigit()) or len(text) > 9:
        return 0
    return int(text)


def offer(app: App) -> freeze.Offer:
    """What the setup page may offer now (`babregen_slm.ui.freeze.look`), for the context
    length that the person chose (`chosen_context`)."""
    machine, _ = detected.read_machine(app)
    endpoint = machine.local.endpoint or config.DEFAULT_ENDPOINT
    return freeze.look(app.project.root, endpoint, chosen_context(app))


@dataclass(frozen=True)
class Before:
    """The finished study that a next one follows.

    Attributes:
        ui (studyplan.UiConfig): ``regen/ui.toml`` of the finished study, or that of the
            next study if its freeze stopped before its tag.
        follows (studyplan.Follows): What the plan of the next study says of it.
        touched (tuple[str, ...]): The units of the suggestions that were applied.
        stopped (bool): Whether the freeze of the next study stopped before its tag. Its
            units and seeds are then those that it wrote.
    """

    ui: studyplan.UiConfig
    follows: studyplan.Follows
    touched: tuple[str, ...] = ()
    stopped: bool = False

    @property
    def seeds(self) -> tuple[int, ...]:
        """The seeds of the plan of `ui`."""
        return self.ui.plan.seeds if self.ui.plan else ()


def _before(request: Request) -> Before | str:
    """The finished study that a next one follows, or why there is no next study now: the
    study is not finished, or its suggestions wait. A freeze that stopped midway goes on
    with what it wrote."""
    left = freeze.unfinished_next(request.app.project.root)
    if left is not None and left.plan is not None and left.plan.follows is not None:
        return Before(left, left.plan.follows, stopped=True)
    st = state.of_request(request)
    if st is None or not st.finished or st.improve is None:
        return (
            "The study of this project is not finished, so no study can follow it yet."
        )
    if st.improve.action is not None and st.improve.step != "prepare":
        return (
            "The suggestions of the finished study wait. The page Study says for what."
        )
    done = {item for item, _, _ in st.improve.commits}
    touched = dict.fromkeys(a.unit for a in st.improve.accepted if a.item in done)
    return Before(st.ui, improve.follows(st.ui, st.improve), tuple(touched))


CHOICE_FILE = "next-study"
"""The file of the state directory that keeps the units and the seeds that the person
chose for the next study, with the name of the study that it follows."""

CHOICE_TITLE = "The units and the seeds"
CHOICE_HREF = "/study/next/choice"
NEW, SAME = "new", "same"
"""The two values of the field ``seeds``: the next block of seeds, or those of the study
before."""


def _kept_choice(app: App, before: Before) -> tuple[tuple[str, ...], str] | None:
    """The units and the value of ``seeds`` that the person chose for the study after
    `before`; ``None`` if they chose nothing for it or the file cannot be read."""
    try:
        kept = json.loads((app.project.state_dir / CHOICE_FILE).read_text("utf-8"))
        units, seeds = kept["units"], kept["seeds"]
        if kept["follows"] != before.follows.study or seeds not in (NEW, SAME):
            return None
        if not isinstance(units, list) or not all(isinstance(u, str) for u in units):
            return None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return tuple(units), seeds


def _choice(app: App, before: Before) -> freeze.Choice:
    """The units and the seeds of the next study: those of a freeze that stopped, else what
    the person chose, else the units that an applied suggestion touched and new seeds.
    """
    if before.stopped and before.ui.plan is not None:
        return freeze.Choice(before.ui.plan.units, before.seeds)
    units, seeds = _kept_choice(app, before) or (before.touched, NEW)
    return freeze.Choice(
        units, freeze.new_seeds(before.seeds) if seeds == NEW else before.seeds
    )


def next_offer(request: Request, before: Before) -> freeze.Offer:
    """What the page of the next study may offer. The context length is the one that the
    person chose, or that of the study before if they chose none. The units and the seeds
    are those of `_choice`."""
    app = request.app
    machine, _ = detected.read_machine(app)
    made = before.ui.plan.generator if before.ui.plan else None
    kept = (app.project.state_dir / CONTEXT_FILE).is_file()
    length = made.context_length if made is not None and not kept else 0
    return freeze.look(
        app.project.root,
        machine.local.endpoint or config.DEFAULT_ENDPOINT,
        length or chosen_context(app),
        (before.ui, before.follows),
        _choice(app, before),
    )


UNCHOSEN = (
    "The controls, the mutation analysis and the runs are planned for the chosen units "
    "only. A unit that is not chosen is not regenerated. It is taken as it is in the "
    "project, also where a chosen unit builds on it."
)
"""What the page of the next study says of a unit that is not chosen."""

NEW_MEANING = (
    "No run has a seed of the study before. The two studies are then two separate "
    "samples, and a difference of their counts can come from the changes between them "
    "or from the seeds."
)
SAME_MEANING = (
    "Each run pairs with the run of the same seed in the study before. A pair differs in "
    "what was changed between the studies and not in the seed. The report compares the "
    "counts of each unit and lists no pairs."
)
"""What each choice of the seeds means for the comparison with the study before."""


def _choice_block(request: Request, before: Before, t: freeze.Template) -> str:
    """The block that shows the units and the seeds of the plan and takes others. It is no
    lead, like the block of the context length."""
    chosen = t.choice or freeze.Choice()
    if before.stopped:
        return (
            f'<section id="next-choice"><h2>{CHOICE_TITLE}</h2><p>The freeze of this '
            "study stopped before its tag. It goes on with the units and the seeds that "
            f"it wrote: {html.esc(', '.join(chosen.units))}, with the seeds "
            f"{html.esc(freeze.seed_words(chosen.seeds))}.</p></section>"
        )
    if _kept_choice(request.app, before) is not None:
        why = "The marked units are those that you chose."
    elif set(before.touched) & set(t.offered):
        why = (
            "The marked units are those that an applied suggestion of "
            f"regen/runs/{before.follows.improve} touched."
        )
    else:
        why = (
            "All units are marked, because no applied suggestion of the study before "
            "names a unit of the template."
        )
    boxes = "".join(
        f'<label><input type="checkbox" name="unit" value="{html.esc(unit)}"'
        f"{' checked' if unit in chosen.units else ''}> {html.esc(unit)}</label><br>"
        for unit in t.offered
    )
    fields = (
        f"<fieldset><legend>Units</legend>{boxes}"
        f'<span class="note">{html.esc(why)} {html.esc(UNCHOSEN)}</span></fieldset>'
    )
    if before.seeds:
        new = chosen.seeds != before.seeds
        options = (
            (NEW, new, "New seeds", freeze.new_seeds(before.seeds), NEW_MEANING),
            (SAME, not new, "The same seeds as the study before", before.seeds,
             SAME_MEANING),
        )  # fmt: skip
        fields += (
            "<fieldset><legend>Seeds</legend>"
            + "".join(
                f'<label><input type="radio" name="seeds" value="{value}"'
                f"{' checked' if on else ''}> {words}, "
                f"{html.esc(freeze.seed_words(seeds))}</label>"
                f'<span class="note">{html.esc(meaning)}</span>'
                for value, on, words, seeds, meaning in options
            )
            + (
                '<span class="note">The new seeds are the next block of the same size after '
                "the largest seed of the study before. A repetition of the template is kept "
                "if its unit is chosen. With new seeds it moves to the first of them.</span>"
                "</fieldset>"
            )
        )
    else:
        fields += (
            '<p class="note">The plan of the study before names no seeds, so the seeds '
            "are those of the template.</p>"
        )
    said = (
        f"<p>The plan of this study gets the units {html.esc(', '.join(chosen.units))} "
        f"and the seeds {html.esc(freeze.seed_words(chosen.seeds))}. To accept them, go "
        "on with the freeze below. To change them, mark the units and the seeds and "
        "press the button. Nothing is written into the project before the freeze.</p>"
    )
    form = html.form(CHOICE_HREF, request.token, fields, "Use these units and seeds")
    return f'<section id="next-choice"><h2>{CHOICE_TITLE}</h2>{said}{form}</section>'


def next_block(request: Request) -> str:
    """The body of the page of the next study: the names that it gets, the block of its
    units and seeds, and the block of the freeze with everything that the press writes.
    """
    before = _before(request)
    back = f"<p>{html.link('/study', 'Back to the study')}</p>"
    if isinstance(before, str):
        return f"<p>{html.esc(before)}</p>{back}"
    found = next_offer(request, before)
    if found.template is None or found.template.follows is None:
        why = found.why or (
            "This project has no templates/study/protocol.toml and plan.toml, so the "
            "interface cannot prepare a next study."
        )
        return f"<p>{html.esc(why)}</p>{back}"
    t = found.template
    said = (
        f"<p>The next study is regen/runs/{html.esc(t.study)}, with the protocol record "
        f"{html.esc(t.id)} and the tag {html.esc(t.tag)}. Its plan is that of the template "
        f'with the units and the seeds of the block "{CHOICE_TITLE}" below, '
        f"and says that it follows regen/runs/{html.esc(before.follows.study)}"
        + (
            f", after the suggestions of regen/runs/{html.esc(before.follows.improve)}"
            if before.follows.improve
            else ""
        )
        + ". The changes after the runs that a template names are left out. The press "
        "starts no run, and the files of the finished study do not change.</p>"
    )
    choice = "" if found.state == "frozen" else _choice_block(request, before, t)
    return said + choice + block(request, found, ())[0] + back


def _pre(text: str) -> str:
    return f'<pre class="log">{html.esc(text)}</pre>'


def _items(values: tuple[str, ...]) -> str:
    return "<ul>" + "".join(f"<li>{html.esc(v)}</li>" for v in values) + "</ul>"


def _sentence(fz: freeze.Freeze) -> str:
    """The words beside the press: everything that it does, with the real names."""
    folder = f"regen/runs/{fz.template.study}/"
    copied = ", ".join(t for _, t, _ in fz.copies) or "no file"
    where = (
        f"{fz.branch}, which has the upstream {fz.upstream}"
        if fz.upstream
        else fz.branch
    )
    return (
        f"The press copies these template files: {copied}. It writes the record {fz.record} "
        f"with babregen add decision, approved by {fz.approver}"
        f"{', and cites it in regen/architecture.toml' if fz.template.cite else ''}. It "
        f"writes the plan into regen/ui.toml with babregen plan, with the study directory "
        f"{folder}. It runs babregen check --strict and stops before the commit on any "
        f"error or warning{', except that a unit is stale' if fz.template.follows else ''}. "
        f"It makes one commit on the branch {where}, with the message "
        f"{fz.message}, which holds exactly {', '.join(fz.files)}. It sets the annotated "
        f"tag {fz.template.tag} on that commit. It pushes nothing: the page of the result "
        "offers the push."
    )


def _preview(fz: freeze.Freeze, root: Path) -> str:
    t = fz.template
    facts = [
        ("id", t.id),
        ("tag", t.tag),
        ("title", t.title),
        ("driver", t.driver),
        ("approved by", fz.approver),
        ("date", fz.decided_on.isoformat()),
        ("model", fz.model),
        (
            "model SHA-256",
            f"{fz.sha256}{f' (file {fz.hash_name})' if fz.hash_name else ''}",
        ),
        ("branch", fz.branch),
    ]
    dl = "".join(f"<dt>{html.esc(k)}</dt><dd>{html.esc(v)}</dd>" for k, v in facts)
    return (
        f"<h3>The record {html.esc(fz.record)}</h3>"
        f'<dl class="facts">{dl}</dl>'
        f"<p>It assumes:</p>{_items(fz.assumes)}"
        f"<p>Its evidence:</p>{_items(t.evidence)}"
        "<details open><summary>The decision text that you approve</summary>"
        f'<section class="prose">{prose.render(fz.decision)}</section>'
        '<p class="note">The page formats this text for reading. The record holds it as '
        'written: see "The record as babregen writes it" below.</p></details>'
        "<h3>The generator in the plan</h3>"
        "<p>Model and hash are the values that the model server and the setup gave. "
        'The context length is the one of the block "The context length" above. '
        "The other values are those of the template.</p>"
        f"{_pre(fz.generator_text)}"
        f"<details><summary>The record as babregen writes it</summary>{_pre(fz.record_text)}"
        "</details>"
        f"<details><summary>regen/ui.toml as it is written</summary>{_pre(fz.ui_text)}"
        "</details>"
        "<h3>The files of the commit</h3>"
        '<p class="note">The paths are relative to the project. After the freeze the '
        f"files are all below <code>{html.esc(str(root))}</code>. A file that is there "
        "already is a link that opens it in the editor. The freeze writes the others, "
        "and the page of the result links them all.</p>"
        f"{_items(fz.files)}"
    )


STEPS = (
    "A step of the freeze: the branch, then the hash of the model file, then the "
    "freeze itself."
)
"""The line below the heading of a press of the freeze. It is true in every state: the
branch is a press only for a detached head, and the hash is a press only while it is not
computed, so the page cannot count the steps of this project."""


def _wrap(
    inner: str, lead: bool, press: str = FREEZE_TITLE, steps: bool = False
) -> str:
    """The block: a lead named after the press that it offers, or a plain section that the
    page Study links to as well. With `steps` the line `STEPS` stands below the heading.
    """
    if lead:
        line = f'<p class="note">{html.esc(STEPS)}</p>' if steps else ""
        return (
            f'<div class="lead" id="freeze"><h2>Next: {html.esc(press)}</h2>{line}'
            f'<p class="note">{html.esc(guide.WHO["browser"])}</p>{inner}</div>'
        )
    return f'<section id="freeze"><h2>Freeze the study</h2>{inner}</section>'


def _hash_form(request: Request, files: tuple[Path, ...]) -> str:
    if not files:
        return (
            "<p>LM Studio holds no model file on this machine, so the page has nothing "
            "to hash. Hash the file in a terminal as the tutorial does, and write the "
            f"line to {html.esc(freeze.STUDY)}.</p>"
        )
    options = "".join(
        f'<label><input type="radio" name="file" value="{html.esc(p)}"'
        f"{' checked' if len(files) == 1 else ''}> "
        f"{html.esc(p.parent.name)}/{html.esc(p.name)}</label><br>"
        for p in files
    )
    return str(
        html.form(
            "/freeze/hash", request.token, options,
            "Hash the model file and write model-sha256.txt",
        )
    )  # fmt: skip


def _next_field(template: freeze.Template | None) -> str:
    """The hidden field that tells a press that it is one of the page of the next study."""
    following = template is not None and template.follows is not None
    return '<input type="hidden" name="next" value="on">' if following else ""


def _context(request: Request, found: freeze.Offer) -> str:
    """The block that shows the context length of the plan and takes another one. It is no
    lead: the page has one highlighted press, and accepting the value needs none."""
    n = found.wanted
    if not n:
        return ""
    if n == DEFAULT_CONTEXT_LENGTH:
        named = "the proposal for a new study"
    elif n == EARLIER_CONTEXT_LENGTH:
        named = "as studies before babregen 3.0"
    else:
        named = "the value that you entered"
    said = (
        f"<p>The plan of this study gets the context length {n} tokens, {named}. "
        f"{html.esc(CONTEXT_MEANING)} To accept {n}, go on with the freeze below. "
        "To change it, enter a positive whole number.</p>"
    )
    if "{context_length}" not in (found.template.decision if found.template else ""):
        said += (
            '<p class="note">The decision text of templates/study/protocol.toml does not '
            "hold the placeholder {context_length}, so the record does not take the value "
            "from here. Check that the text below names the same context length as the "
            "plan.</p>"
        )
    following = _next_field(found.template)
    field = following + (
        "<p><label>Context length in tokens "
        f'<input type="text" name="context_length" inputmode="numeric" value="{n}">'
        "</label></p>"
    )
    forms = str(
        html.form("/freeze/context", request.token, field, "Use this context length")
    )
    for value, words in (
        (EARLIER_CONTEXT_LENGTH, "as studies before babregen 3.0"),
        (DEFAULT_CONTEXT_LENGTH, "the proposal for a new study"),
    ):
        if value != n:
            hidden = f'{following}<input type="hidden" name="context_length" value="{value}">'
            forms += str(
                html.form(
                    "/freeze/context", request.token, hidden, f"Use {value}, {words}"
                )
            )
    return (
        f'<section id="context-length"><h2>{CONTEXT_TITLE}</h2>{said}{forms}</section>'
    )


def block(
    request: Request, found: freeze.Offer, files: tuple[Path, ...]
) -> tuple[str, bool]:
    """The block of the setup page for the freeze with the block of the context length
    before it (`_freeze_block`)."""
    inner, lead = _freeze_block(request, found, files)
    return _context(request, found) + inner, lead


def _freeze_block(
    request: Request, found: freeze.Offer, files: tuple[Path, ...]
) -> tuple[str, bool]:
    """The block of the setup page for the freeze, and whether it is the lead of the page.

    Args:
        request: The request, for the token.
        found: `offer` of the project.
        files: The model files of this machine, for the press that hashes one.

    Returns:
        tuple[str, bool]: The HTML, which is empty if nothing is to say, and whether it is
            the one block of the next action.
    """
    state, why = found.state, found.why
    if state == "absent":
        link = html.external(
            TUTORIAL, "the section of the tutorial that freezes a study"
        )
        said = (
            '<p class="note">This project has no templates/study/protocol.toml and '
            "plan.toml, so the interface offers no press for the freeze. A project "
            f"without templates is frozen in a terminal, as {link} describes.</p>"
        )
        return said, False
    if state == "frozen":
        assert found.template is not None  # the offer "frozen" has read the templates
        said = (
            f"<p>The study is frozen: the record of {html.esc(found.template.id)} is "
            f"committed at {html.esc(found.commit[:10])}, and the tag "
            f"{html.esc(', '.join(found.tags))} points at that commit.</p>"
        )
        return said, False
    if state == "person":
        return _wrap(f"<p>{html.esc(why)}</p>", False), False
    if state == "broken":
        return _wrap(f'<p class="error">{html.esc(why)}</p>', True), True
    if state in ("git", "model"):
        head = (
            "The freeze waits for git"
            if state == "git"
            else ("The freeze waits for the model server")
        )
        return _wrap(f"<p>{head}: {html.esc(why)}</p>", True), True
    if state == "detached":
        fields = f'<input type="hidden" name="head" value="{html.esc(found.commit)}">'
        inner = (
            f"<p>{html.esc(why)} The press runs <code>git switch -c {freeze.BRANCH}</code> "
            f"at the commit {html.esc(found.commit[:10])} and writes nothing else.</p>"
            + str(
                html.form(
                    "/freeze/branch", request.token, fields, "Create the branch study"
                )
            )
        )
        return _wrap(inner, True, BRANCH_TITLE, True), True
    if state == "hash":
        inner = (
            f"<p>The model server has {html.esc(found.model)} loaded, with the context "
            f"length {found.context}. The freeze waits for the hash of its file, which "
            "is not computed yet. The press reads the whole file, which takes a while "
            "for a file of many gigabytes, and writes its SHA-256 and its name to "
            f"regen/runs/{html.esc(freeze.STUDY)}/setup/model-sha256.txt. It writes "
            "nothing else. Choose the file of the loaded model.</p>"
            + _hash_form(request, files)
        )
        return _wrap(inner, True, HASH_PRESS, True), True
    fz = found.freeze
    assert fz is not None
    inner = f"<p>{html.esc(_sentence(fz))}</p>" + _preview(fz, request.app.project.root)
    if state == "blocked":
        return _wrap(f'<p class="error">{html.esc(why)}</p>' + inner, True), True
    field = f'<input type="hidden" name="digest" value="{fz.digest}">'
    field += _next_field(fz.template)
    label = f"Freeze the study as {fz.approver}"
    return (
        _wrap(
            inner + str(html.form("/freeze", request.token, field, label)),
            True,
            steps=True,
        ),
        True,
    )


# --- the presses -----------------------------------------------------------------------


def _pressed(request: Request) -> freeze.Offer | str:
    """The offer that a press of the block belongs to: that of the page of the next study
    if the field ``next`` says so, or why there is none now."""
    if request.one("next") != "on":
        return offer(request.app)
    before = _before(request)
    return before if isinstance(before, str) else next_offer(request, before)


def press(request: Request) -> Response:
    """``POST /freeze``: the freeze as one job, if the digest is the one of the page now."""
    app = request.app
    root = app.project.root
    found = _pressed(request)
    if isinstance(found, str):
        return problem(request, 409, NEXT_TITLE, found)
    if found.state == "frozen":
        template = found.template
        assert template is not None  # the offer "frozen" has read the templates
        return start(
            request, "freeze", FREEZE_TITLE, {"tag": template.tag},
            lambda: freeze.already(root, template), True,
        )  # fmt: skip
    if found.freeze is None:
        return problem(
            request,
            409,
            FREEZE_TITLE,
            found.why
            or "The freeze is not offered in this project. Nothing was written.",
        )
    fz = found.freeze
    if request.one("digest") != fz.digest:
        return problem(
            request,
            409,
            FREEZE_TITLE,
            "The page that you pressed on is not what the freeze would write now: the "
            "model, its hash, the templates, the branch or the name of the person changed. "
            "Nothing was written. Open the page again and read the new preview.",
        )
    return start(
        request, "freeze", FREEZE_TITLE, {"tag": fz.template.tag, "record": fz.template.id},
        lambda: freeze.run(root, fz), True,
    )  # fmt: skip


def context_press(request: Request) -> Response:
    """``POST /freeze/context``: keep the context length that the person entered, for the
    plan that the freeze writes. A value that is no positive whole number, and a press in
    a project whose study is frozen or has no templates, are refused with 409 and change
    nothing."""
    app = request.app
    found = _pressed(request)
    if isinstance(found, str) or not found.pending:
        return problem(
            request,
            409,
            CONTEXT_TITLE,
            "The context length is chosen before the freeze, in a project with the "
            "templates of a study. After the freeze it is the value of the plan in "
            "regen/ui.toml.",
        )
    entered = request.one("context_length")
    value = _whole(entered)
    if not value:
        return problem(
            request,
            409,
            CONTEXT_TITLE,
            f"{entered.strip()[:40]!r} is no context length. Enter a positive whole "
            f"number of tokens in digits, such as {DEFAULT_CONTEXT_LENGTH} or "
            f"{EARLIER_CONTEXT_LENGTH}.",
        )
    app.project.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    (app.project.state_dir / CONTEXT_FILE).write_text(f"{value}\n", encoding="utf-8")
    page = freeze.NEXT_HREF if request.one("next") == "on" else "/"
    return redirect(f"{page}#context-length")


def choice_press(request: Request) -> Response:
    """``POST /study/next/choice``: keep the units and the seeds that the person chose for
    the plan of the next study. A press without a unit of the template, with a unit that
    the template does not name or with another value of the seeds, and a press when no
    next study can be frozen, are refused with 409 and change nothing."""
    app = request.app
    before = _before(request)
    if isinstance(before, str):
        return problem(request, 409, CHOICE_TITLE, before)
    found = next_offer(request, before)
    t = found.template
    if before.stopped or t is None or t.follows is None or found.state == "frozen":
        return problem(
            request,
            409,
            CHOICE_TITLE,
            "The units and the seeds are chosen before the freeze of the next study "
            "starts. After that they are those of the plan in regen/ui.toml.",
        )
    units = request.form.get("unit", [])
    seeds = request.one("seeds") or NEW
    if not units or set(units) - set(t.offered) or seeds not in (NEW, SAME):
        return problem(
            request,
            409,
            CHOICE_TITLE,
            "Mark at least one unit of the plan of the template "
            f"({', '.join(t.offered)}) and one choice of the seeds. Nothing was changed.",
        )
    kept = {
        "follows": before.follows.study,
        "units": [u for u in t.offered if u in units],
        "seeds": seeds,
    }
    app.project.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    (app.project.state_dir / CHOICE_FILE).write_text(
        json.dumps(kept) + "\n", encoding="utf-8"
    )
    return redirect(f"{freeze.NEXT_HREF}#next-choice")


def hash_press(
    request: Request, files: tuple[Path, ...], digest_of: Callable[[Path], str]
) -> Response:
    """``POST /freeze/hash``: hash one of the model files that the page listed and write
    the hash where the setup of the study writes it. The file is chosen from `files`, never
    from a path of the request."""
    app = request.app
    root = app.project.root
    found = offer(app)
    if found.state != "hash":
        return problem(
            request,
            409,
            FREEZE_TITLE,
            "The freeze does not wait for a hash now. Nothing was written. Open the setup "
            "page again.",
        )
    chosen = request.one("file")
    path = next((p for p in files if str(p) == chosen), None)
    if path is None:
        return problem(
            request,
            400,
            FREEZE_TITLE,
            "Choose one of the model files that the page lists.",
        )
    rel = f"regen/runs/{freeze.STUDY}/setup/model-sha256.txt"
    back = (
        {"text": "Back to the freeze", "href": "/#freeze", "lead": freeze.BACK_LEAD},
    )
    return start(
        request, "setup", HASH_TITLE, {"file": path.name, "press": "freeze"},
        lambda: freeze.write_model_hash(
            digest_of(path), path, root / rel, rel, "", back, back
        ),
        True,
    )  # fmt: skip


def branch_press(request: Request) -> Response:
    """``POST /freeze/branch``: ``git switch -c study`` at the detached head that the page
    showed."""
    root = request.app.project.root
    head = request.one("head")
    return start(
        request, "freeze-branch", f"Create the branch {freeze.BRANCH}", {},
        lambda: freeze.create_branch(root, head), True,
    )  # fmt: skip


# --- the push after the freeze -------------------------------------------------------------


def _remote_of(root: Path) -> tuple[str, dict[str, str]] | None:
    """The remote that the push goes to and the hidden fields of its form; ``None`` if
    there is nothing to push to."""
    try:
        plan = commit.plan_push(root)
    except ConfigurationError:
        try:
            first = commit.plan_first_push(root)
        except ConfigurationError:
            return None
        return first.remote, {"first": "on", "head": first.head, "url": first.url}
    return plan.remote, {"head": plan.head}


def _restart() -> str:
    """`agents.RESTART_SENTENCE`, escaped, with the command in ``code``."""
    return html.esc(agents.RESTART_SENTENCE).replace(
        agents.APPROVE_COMMAND, f"<code>{agents.APPROVE_COMMAND}</code>"
    )


def approval_lead(request: Request, job: Job) -> str:
    """The block "Approve the agents" of the result of a freeze: the press copied
    ``regen/agents.toml`` from the template, and the interface that runs asked for no
    approval of it, because it asks at its start only. ``""`` if the job is no freeze that
    ended ``ok``, or no agent waits for an approval."""
    if job.kind != "freeze" or job.exit_class != "ok":
        return ""
    try:
        waiting = agents.unapproved(request.app.project.root)
    except ConfigurationError:
        return ""
    if not waiting:
        return ""
    roles = ", ".join(a.role for a in waiting)
    root = html.esc(str(request.app.project.root))
    return (
        '<div class="lead stop" id="approve-agents"><h2>Next: approve the agents</h2>'
        '<p class="warning">Warning: leave the browser now. The approval is asked on the '
        "terminal, and no page of the browser can give it.</p>"
        f"<p>The commands of regen/agents.toml wait for your approval: {html.esc(roles)}. "
        f"{_restart()}</p>"
        "<ol><li>Go to the terminal that runs the interface and press Ctrl-C.</li>"
        "<li>Start the interface again in the way in which you started it: with your "
        f"start script if you used one, and otherwise with <code>cd {root}</code> and "
        f"then <code>{agents.APPROVE_COMMAND}</code>.</li>"
        "<li>Answer the question of the terminal for each command.</li>"
        "<li>Come back to the browser and open the page that the terminal names.</li></ol>"
        '<p class="note">Prepare, Calibrate, Run and Reproduce need no agent. The Gate and '
        "the Coding do not start without the approval.</p></div>"
    )


def approval_notice(root: Path) -> str:
    """The notice that stays on the pages of a frozen study while commands of
    ``regen/agents.toml`` wait for an approval: one sentence with their number and
    `agents.RESTART_SENTENCE`, a note and no control. Prepare, Calibrate, Run and Reproduce
    need no agent, so the notice stops nothing. ``""`` if the study is not frozen, no
    command waits, or ``regen/agents.toml`` or ``regen/ui.toml`` does not load."""
    try:
        protocol = studyplan.load_ui(root).protocol
        if not protocol or not freeze.record_tags(root, protocol)[0]:
            return ""
        waiting = len(agents.unapproved(root))
    except ConfigurationError:
        return ""
    if not waiting:
        return ""
    waits = "One command waits" if waiting == 1 else f"{waiting} commands wait"
    return (
        f'<div class="about" id="agents-waiting"><p>{waits} for your approval in '
        f"regen/agents.toml. {_restart()}</p></div>"
    )


def push_option(request: Request, job: Job) -> str:
    """The quiet block "Optional" of the result of a freeze: the push of the branch and the
    tag, with its button, which is not the highlighted control of the page. Nothing waits
    for it. ``""`` if the job did not end ``ok`` or there is nothing to push to."""
    if job.kind != "freeze" or job.exit_class != "ok":
        return ""
    root = request.app.project.root
    tag = str(job.inputs.get("tag", ""))
    if not tag or not freeze.tag_commit(root, tag):
        return ""
    found = _remote_of(root)
    if found is None:
        return ""
    remote, fields = found
    hidden = "".join(
        f'<input type="hidden" name="{name}" value="{html.esc(value)}">'
        for name, value in fields.items()
    )
    label = f"Push the branch and the tag {tag} to {remote}"
    first = "first" in fields
    where = (
        f"The branch has no upstream, so the press publishes it as a new branch of {remote} "
        "first (git push -u, after asking the remote whether the name is free) and then "
        f"pushes the tag {tag}."
        if first
        else f"The press runs git push of the branch to {remote} and then git push of "
        f"refs/tags/{tag}."
    )
    waits = (
        "Nothing waits for it: the study goes on without an upstream. If you publish the "
        "branch, the later commits of the parts are pushed too."
        if first
        else "Nothing waits for it: the study goes on without it. The parts push the later "
        "commits of the branch by themselves, and only this press pushes the tag."
    )
    heading = "publish the branch" if first else "push the branch and the tag"
    return (
        f'<div class="about optional"><h2>Optional: {heading}</h2>'
        f"<p>The freeze is committed and tagged here, and {html.esc(remote)} does not "
        f"hold it yet. {html.esc(waits)}</p>"
        f"<p>{html.esc(where)} Nothing is forced.</p>"
        + str(html.form(f"/push/{job.id}", request.token, hidden, label))
        + "</div>"
    )


def push_press(request: Request, job: Job) -> Response:
    """``POST /push/<job>`` for a freeze job: push the branch, then the tag."""
    root = request.app.project.root
    tag = str(job.inputs.get("tag", ""))
    head = request.one("head")
    first = (head, request.one("url")) if request.one("first") == "on" else None
    return start(
        request, "push", f"Push the branch and the tag {tag} after {job.id}", {"job": job.id},
        lambda: freeze.publish(root, head, tag, first), True,
    )  # fmt: skip


ROUTES: tuple[Route, ...] = (
    Route("POST", re.compile(r"/freeze"), press),
    Route("POST", re.compile(r"/freeze/branch"), branch_press),
    Route("POST", re.compile(r"/freeze/context"), context_press),
    Route("POST", re.compile(r"/study/next/choice"), choice_press),
)
"""The routes of the presses that need no model file; `POST /freeze/hash` is in the table
of `babregen_slm.ui.routes`, which knows the model files."""
