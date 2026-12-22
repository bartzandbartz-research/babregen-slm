# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""``babregen-slm start``: the checks, the environment, the examples and the approval.

No test clones, syncs or serves: the tools are fake executables on a temporary PATH or an
injected runner, the person is an injected ``ask``, and the server is a function that records
that it was called.
"""

from __future__ import annotations

import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from babregen import make_sample_repo
from babregen._tools import ConfigurationError
from babregen.spec import toml_string
from conftest import git
from freeze_project import (
    add_templates,
    browsing,
    hash_the_model,
    highlighted,
    job_of,
    main_of,
    press,
    text,
)

from babregen_slm import start as start_module
from babregen_slm import ui
from babregen_slm.cli import build_parser, main
from babregen_slm.start import EXAMPLES_URL, Console, start
from babregen_slm.ui import agents


class Person:
    """A console that records what it printed, asked and ran."""

    def __init__(self, answer="y", terminal=True, code=0, after=None):
        self.answer, self.terminal, self.code, self.after = (
            answer,
            terminal,
            code,
            after,
        )
        self.lines: list[str] = []
        self.asked: list[str] = []
        self.ran: list[tuple[list[str], Path]] = []

    def run(self, argv, cwd):
        self.ran.append((list(argv), cwd))
        if self.after is not None:
            self.after(list(argv), cwd)
        return self.code

    def ask(self, question):
        self.asked.append(question)
        return self.answer

    @property
    def console(self):
        return Console(
            ask=self.ask,
            out=self.lines.append,
            is_terminal=lambda: self.terminal,
            run=self.run,
        )

    @property
    def said(self):
        return "\n".join(self.lines)


@pytest.fixture
def served(monkeypatch):
    """``ui.serve`` replaced by a recorder: nothing is served."""
    calls: list[tuple] = []
    monkeypatch.setattr(
        ui,
        "serve",
        lambda root, port, open_browser=True, mock_model=False: calls.append(
            (root, port, open_browser, mock_model)
        ),
    )
    return calls


@pytest.fixture
def config_home(tmp_path, monkeypatch):
    home = tmp_path / "config-home"
    home.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    return home


def write_agent(root: Path) -> None:
    argv = [sys.executable, "-c", "pass", "{pass}", "{dir}"]
    (root / "regen" / "agents.toml").write_text(
        'format = 1\n\n[[agent]]\nrole = "gate-propose"\nargv = ['
        + ", ".join(toml_string(a) for a in argv)
        + "]\ntimeout_s = 60\n",
        encoding="utf-8",
    )


# -- 1. the checks, in order, each with its remedy


def test_each_check_prints_one_ok_line_in_order(git_repo, served):
    person = Person()
    assert start(git_repo, console=person.console) == 0
    kinds = [line.split(":")[0] for line in person.lines]
    assert kinds[:4] == ["ok git", "ok uv", "ok babregen", "ok project"]
    assert served == [(git_repo, None, True, False)]


def test_one_line_says_where_pi_was_found_and_it_is_never_started(
    git_repo, served, monkeypatch, tmp_path
):
    ran = tmp_path / "ran"
    exe = tmp_path / "pi"
    exe.write_text(f"#!/bin/sh\necho started > {ran}\n")
    exe.chmod(0o755)
    real = start_module.shutil.which
    monkeypatch.setattr(
        start_module.shutil, "which", lambda n: str(exe) if n == "pi" else real(n)
    )
    monkeypatch.setattr(start_module.pi, "sandbox", lambda: "sandbox-exec")
    person = Person()
    assert start(git_repo, console=person.console) == 0
    assert f"ok pi: found at {exe}, sandbox: sandbox-exec" in person.lines
    assert not ran.exists()  # not even to ask for its version


def test_pi_found_without_a_sandbox_is_said_to_propose_no_changes(
    git_repo, served, monkeypatch, tmp_path
):
    exe = tmp_path / "pi"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    real = start_module.shutil.which
    monkeypatch.setattr(
        start_module.shutil, "which", lambda n: str(exe) if n == "pi" else real(n)
    )
    monkeypatch.setattr(start_module.pi, "sandbox", lambda: "none")
    person = Person()
    assert start(git_repo, console=person.console) == 0
    assert (
        "absent pi: found, but no sandbox on this system: the coach proposes no changes"
        in person.lines
    )
    assert served


def test_without_pi_one_line_says_that_the_coach_proposes_no_changes(
    git_repo, served, monkeypatch
):
    real = start_module.shutil.which
    monkeypatch.setattr(
        start_module.shutil, "which", lambda n: None if n == "pi" else real(n)
    )
    person = Person()
    assert start(git_repo, console=person.console) == 0
    assert (
        "absent pi: not installed, so the coach explains but proposes no changes"
        in person.lines
    )
    assert served  # everything else works: the interface is served


def test_a_missing_git_is_the_first_remedy_and_a_missing_uv_the_second(
    git_repo, served, monkeypatch, capsys
):
    real = start_module.shutil.which
    monkeypatch.setattr(
        start_module.shutil, "which", lambda n: None if n in ("git", "uv") else real(n)
    )
    assert main(["--root", str(git_repo), "start"]) == 2
    err = capsys.readouterr().err
    assert "git is not on PATH" in err and "xcode-select" in err and "uv" not in err
    monkeypatch.setattr(
        start_module.shutil, "which", lambda n: None if n == "uv" else real(n)
    )
    assert main(["--root", str(git_repo), "start"]) == 2
    err = capsys.readouterr().err
    assert "uv is not on PATH" in err and "astral.sh/uv/install.sh" in err
    assert served == []


def test_a_babregen_that_is_too_old_is_the_third_remedy(
    git_repo, served, monkeypatch, capsys
):
    import babregen.review.vocab

    monkeypatch.delattr(babregen.review.vocab, "PLANT_PROBABILITY")
    assert main(["--root", str(git_repo), "start"]) == 2
    io = capsys.readouterr()
    assert "needs babregen >=1.0.0" in io.err and "ok uv" in io.out
    assert served == []


def test_a_directory_that_is_no_project_in_a_work_tree_is_refused_with_the_remedy(
    tmp_path, repo, served, capsys
):
    assert main(["--root", str(repo), "start"]) == 2  # a project, but no git work tree
    assert "not inside a git work tree" in capsys.readouterr().err
    bare = tmp_path / "bare"
    bare.mkdir()
    git(bare, "init", "-q")
    assert main(["--root", str(bare), "start"]) == 2  # a work tree, but no project
    err = capsys.readouterr().err
    assert "no babregen project" in err and "--example" in err
    assert served == []


# -- 2. the environment of the project


def project_with_pyproject(git_repo: Path) -> Path:
    (git_repo / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    return git_repo


def test_a_project_without_an_environment_syncs_after_a_yes(git_repo, served):
    root = project_with_pyproject(git_repo)
    person = Person("y")
    assert start(root, console=person.console) == 0
    assert person.ran == [(["uv", "sync"], root)]
    assert person.asked == ["Run it now? [y/N] "]
    assert "uv sync" in person.said
    assert len(served) == 1  # after the sync, it goes on


def test_a_no_stops_with_the_command_and_serves_nothing(git_repo, served, capsys):
    root = project_with_pyproject(git_repo)
    person = Person("n")
    with pytest.raises(ConfigurationError, match="run the command above yourself"):
        start(root, console=person.console)
    assert person.ran == [] and served == []


def test_without_a_terminal_nothing_is_run_and_the_command_is_named(
    git_repo, served, monkeypatch, capsys
):
    root = project_with_pyproject(git_repo)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert main(["--root", str(root), "start"]) == 2
    io = capsys.readouterr()
    assert "uv sync" in io.out and "not a terminal" in io.err and served == []


def test_a_failed_sync_stops_before_the_server(git_repo, served):
    root = project_with_pyproject(git_repo)
    person = Person("y", code=1)
    with pytest.raises(ConfigurationError, match="exit code 1"):
        start(root, console=person.console)
    assert served == []


def test_an_existing_environment_asks_nothing(git_repo, served):
    root = project_with_pyproject(git_repo)
    (root / ".venv" / "bin").mkdir(parents=True)
    (root / ".venv" / "bin" / "python").write_text("")
    person = Person()
    assert start(root, console=person.console) == 0
    assert person.asked == [] and person.ran == []


def test_the_sync_runs_as_an_argument_list_with_the_tool_on_the_path(
    git_repo, served, tmp_path, monkeypatch
):
    """A fake uv records how it was called: no shell, the root as working directory."""
    root = project_with_pyproject(git_repo)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    record = tmp_path / "uv-called.txt"
    fake = bin_dir / "uv"
    fake.write_text(f'#!/bin/sh\necho "$@" > {record}\npwd >> {record}\n')
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin:/opt/homebrew/bin")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    assert main(["--root", str(root), "start"]) == 0
    called = record.read_text().splitlines()
    assert called[0] == "sync" and Path(called[1]).resolve() == root.resolve()


# -- 3. the examples


REAL_TAG = start_module.example_tag


@pytest.fixture(autouse=True)
def no_remote(monkeypatch):
    """No test asks the repository of the examples: the tag is the one of the release."""
    monkeypatch.setattr(start_module, "example_tag", lambda v: f"babregen-v{v}")


def test_the_newest_revision_of_the_examples_of_a_release_is_taken(
    tmp_path, monkeypatch
):
    remote = tmp_path / "remote"
    remote.mkdir()
    git(remote, "init", "-q")
    git(remote, "commit", "-q", "--allow-empty", "-m", "first")
    monkeypatch.setattr(start_module, "EXAMPLES_URL", str(remote))
    assert REAL_TAG("1.2.3") == "babregen-v1.2.3"
    for tag in ("babregen-v1.2.3", "babregen-v1.2.3-1", "babregen-v1.2.3-10"):
        git(remote, "tag", tag)
    git(remote, "tag", "babregen-v1.2.30-4")  # another release
    assert REAL_TAG("1.2.3") == "babregen-v1.2.3-10"
    assert REAL_TAG("9.9.9") == "babregen-v9.9.9"
    monkeypatch.setattr(start_module, "EXAMPLES_URL", str(tmp_path / "nothing"))
    assert REAL_TAG("1.2.3") == "babregen-v1.2.3"


def fake_clone(argv, cwd):
    if argv[0] == "git":
        target = Path(argv[-1])
        make_sample_repo(target / "mathregen")
        git(target, "init", "-q")


def test_example_prints_both_commands_and_runs_them_after_a_yes(
    tmp_path, served, monkeypatch
):
    monkeypatch.setattr(start_module, "require_babregen", lambda: "1.2.3")
    target = tmp_path / "examples"
    person = Person("y", after=fake_clone)
    assert start(Path("."), example=target, console=person.console) == 0
    assert person.ran == [
        (
            [
                *["git", "clone", "--branch", "babregen-v1.2.3", "--"],
                EXAMPLES_URL,
                str(target),
            ],
            Path.cwd(),
        ),
        (["uv", "sync"], target / "mathregen"),
    ]
    assert "git clone --branch babregen-v1.2.3 -- " + EXAMPLES_URL in person.said
    assert person.asked == ["Run them? [y/N] "]
    assert served[0][0] == (target / "mathregen").resolve()


def test_the_address_of_the_examples_is_the_one_of_the_tutorials():
    assert EXAMPLES_URL == (
        "https://gitlab.git.nrw/thomas.bartz-beielstein/babregen-examples.git"
    )
    docs = Path(__file__).parent.parent / "docs" / "tutorial.qmd"
    assert EXAMPLES_URL in docs.read_text(encoding="utf-8")


def test_example_never_overwrites_a_directory(tmp_path, served, capsys, monkeypatch):
    target = tmp_path / "examples"
    target.mkdir()
    (target / "mine.txt").write_text("keep\n")
    monkeypatch.chdir(tmp_path)
    assert main(["start", "--example", str(target)]) == 2
    assert "exists already" in capsys.readouterr().err
    assert (target / "mine.txt").read_text() == "keep\n" and served == []


def test_example_without_a_terminal_names_the_commands_and_runs_none(
    tmp_path, served, monkeypatch, capsys
):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    target = tmp_path / "examples"
    assert main(["--root", str(tmp_path), "start", "--example", str(target)]) == 2
    io = capsys.readouterr()
    assert "git clone --branch babregen-v" in io.out and "uv sync" in io.out
    assert "not a terminal" in io.err and not target.exists() and served == []


def test_the_commands_that_the_example_names_are_ones_the_parser_takes(
    tmp_path, served, monkeypatch, capsys
):
    """``--root`` stands before the command. A message that puts it after ``start`` names
    a command that the parser refuses."""
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    target = tmp_path / "examples"
    assert main(["--root", str(tmp_path), "start", "--example", str(target)]) == 2
    io = capsys.readouterr()
    said = io.out + io.err
    assert "start --root" not in said
    assert f"babregen-slm --root {target / 'mathregen'} start" in said
    args = build_parser().parse_args(["--root", str(target / "mathregen"), "start"])
    assert args.root == str(target / "mathregen")
    target.mkdir()
    assert main(["start", "--example", str(target)]) == 2
    again = capsys.readouterr().err
    assert "babregen-slm --root DIR start" in again and served == []


def test_example_defaults_to_the_directory_babregen_examples():
    args = build_parser().parse_args(["start", "--example"])
    assert args.example == "babregen-examples"
    assert build_parser().parse_args(["start"]).example is None


# -- 4. the approval of the agents


def test_an_answer_other_than_yes_approves_nothing_and_the_interface_still_starts(
    git_repo, served, config_home
):
    write_agent(git_repo)
    person = Person("n")
    assert start(git_repo, console=person.console) == 0
    (agent,) = agents.load_agents(git_repo)
    assert not agents.is_approved(git_repo, agent) and len(served) == 1


def test_an_approved_agent_is_not_asked_again(git_repo, served, config_home):
    write_agent(git_repo)
    start(git_repo, console=Person("y").console)
    again = Person("y")
    start(git_repo, console=again.console)
    assert again.asked == []


def test_the_check_option_prepares_and_asks_nothing(git_repo, served, config_home):
    root = project_with_pyproject(git_repo)
    write_agent(root)
    person = Person("y")
    assert start(root, check=True, console=person.console) == 0
    assert person.asked == [] and person.ran == [] and served == []
    assert person.lines[-1].startswith("http://127.0.0.1:")


# -- the sentence after the freeze and in the gate part


def test_the_result_of_a_freeze_that_copied_agents_says_how_to_approve_them(
    git_repo, config_home
):
    add_templates(git_repo, commit=False)
    folder = git_repo / "templates" / "study"
    argv = [sys.executable, "-c", "pass", "{pass}", "{dir}"]
    (folder / "agents.toml").write_text(
        'format = 1\n\n[[agent]]\nrole = "gate-propose"\nargv = ['
        + ", ".join(toml_string(a) for a in argv)
        + "]\ntimeout_s = 60\n",
        encoding="utf-8",
    )
    git(git_repo, "add", ".")
    git(git_repo, "commit", "-q", "-m", "the templates of the study")
    hash_the_model(git_repo)
    with browsing(git_repo) as web:
        done = job_of(web, press(web))
    assert "Next: approve the agents" in done
    # The block is a warning: the person must leave the browser, and it says where to type.
    assert '<div class="lead stop" id="approve-agents">' in done
    assert "Warning: leave the browser now." in text(done)
    assert f"cd {git_repo}" in text(done) or f"cd {git_repo.resolve()}" in text(done)
    assert text(done).count(agents.RESTART_SENTENCE) == 1
    assert agents.RESTART_SENTENCE == (
        "Stop the interface with Ctrl-C and run babregen-slm start again: it asks you "
        "to approve the agents of regen/agents.toml on the terminal."
    )


def templates_with_agents(root: Path, *, count: int = 1) -> None:
    """The templates of the study with `count` commands in agents.toml, committed."""
    add_templates(root, commit=False)
    argv = [sys.executable, "-c", "pass"]
    roles = ["gate-propose", "coding-propose"][:count]
    entries = "".join(
        f'\n[[agent]]\nrole = "{role}"\nargv = ['
        + ", ".join(toml_string(a) for a in argv)
        + "]\ntimeout_s = 60\n"
        for role in roles
    )
    (root / "templates" / "study" / "agents.toml").write_text(
        "format = 1\n" + entries, encoding="utf-8"
    )
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "the templates of the study")
    hash_the_model(root)


def notice(count: int) -> str:
    waits = "One command waits" if count == 1 else f"{count} commands wait"
    return f"{waits} for your approval in regen/agents.toml. {agents.RESTART_SENTENCE}"


def three_pages(web, done: str) -> dict[str, str]:
    """The push result, the setup page and the Study page after a freeze."""
    action = re.search(r'action="(/push/[^"]+)"', done).group(1)
    fields = dict(re.findall(r'name="(head|url|first)" value="([^"]*)"', done))
    pushed = web.post(action, fields).headers["location"]
    return {
        "push result": web.get(pushed + "?stay=1").body,
        "setup page": web.get("/").body,
        "study page": web.get("/study").body,
    }


@pytest.fixture
def bare(git_repo, tmp_path):
    folder = tmp_path / "upstream.git"
    subprocess.run(["git", "init", "-q", "--bare", str(folder)], check=True)
    git(git_repo, "remote", "add", "origin", str(folder))
    return folder


@pytest.mark.parametrize("count", [1, 2])
def test_the_notice_of_the_agents_stays_on_the_pages_after_the_freeze_until_they_are_approved(
    git_repo, bare, config_home, count
):
    templates_with_agents(git_repo, count=count)
    with browsing(git_repo) as web:
        done = job_of(web, press(web))
        assert "Next: approve the agents" in done
        waiting = three_pages(web, done)
        for name, page in waiting.items():
            assert text(main_of(page)).count(notice(count)) == 1, name
            assert len(highlighted(page)) == 1, (name, highlighted(page))
            assert 'style="' not in page and "<script>" not in page, name
            # a notice and no second filled control, no stop
            assert 'class="lead stop"' not in page, name
        assert "Prepare" in text(waiting["study page"])
        given = agents.approve(
            git_repo, ask=lambda q: "y", out=lambda s: None, is_terminal=lambda: True
        )
        assert given == count
        for name, page in {
            "setup page": web.get("/").body,
            "study page": web.get("/study").body,
        }.items():
            assert agents.RESTART_SENTENCE not in text(page), name
            assert "wait for your approval" not in text(page), name
            assert "waits for your approval" not in text(page), name
            assert len(highlighted(page)) == 1, name


def test_the_result_of_a_freeze_leads_with_the_approval_and_offers_the_push_quietly(
    git_repo, bare, config_home
):
    """The freeze result showed two highlighted blocks, the push and the approval. The lead
    is the approval on the terminal, which has no button. The push is a quiet block."""
    templates_with_agents(git_repo)
    with browsing(git_repo) as web:
        done = job_of(web, press(web))
    assert done.count('<div class="lead') == 1
    assert "Next: approve the agents" in done
    assert highlighted(done) == []
    quiet = done.split('<div class="about optional">')[1].split("</div>")[0]
    assert "Optional: publish the branch" in text(quiet)
    assert "<button" in quiet and "Nothing waits for it" in text(quiet)
    assert done.index("Next: approve the agents") < done.index("Optional: publish")


def test_no_notice_before_the_freeze_without_agents_and_with_a_broken_file(
    git_repo, bare, config_home
):
    templates_with_agents(git_repo)
    with browsing(git_repo) as web:
        before = web.get("/").body
        assert agents.RESTART_SENTENCE not in text(before)  # nothing is frozen yet
        done = job_of(web, press(web))
        (git_repo / "regen" / "agents.toml").write_text(
            "format = 7\n", encoding="utf-8"
        )
        for page in three_pages(web, done).values():
            assert agents.RESTART_SENTENCE not in text(main_of(page))
            assert len(highlighted(page)) == 1


def test_no_notice_when_the_freeze_copied_no_agent(git_repo, bare, config_home):
    add_templates(git_repo)
    hash_the_model(git_repo)
    with browsing(git_repo) as web:
        done = job_of(web, press(web))
        for page in three_pages(web, done).values():
            assert "approval" not in text(main_of(page))


def test_the_result_of_a_freeze_without_agents_has_no_such_block(git_repo, config_home):
    add_templates(git_repo)
    hash_the_model(git_repo)
    with browsing(git_repo) as web:
        done = job_of(web, press(web))
    assert "approve the agents" not in done


def test_the_server_prints_start_and_never_web_in_its_messages():
    source = Path(ui.__file__).read_text(encoding="utf-8")
    assert "babregen-slm start:" in source and "babregen-slm web" not in source
