# babregen-slm

The graphical interface of [babregen](https://advm1.gm.fh-koeln.de/~bartz/babregen/) in the
browser, with a small local language model as coach.

With babregen 4.0 the interface is part of babregen: type `babregen` in the project, or
`babregen page` for the page in the browser. This package stays for babregen 3.

The package is on PyPI and needs Python 3.13 or newer:

```bash
uv pip install babregen-slm
```

## Roles

babregen is the core. It is a command line tool for studies of regenerative software. It
decides and checks, in a terminal.

babregen-slm is the add-on. The interface shows a study as pages in a browser and runs the
steps of babregen by a button. The coach, a small language model on this machine, explains
the next action. babregen-slm drives babregen and never replaces its checks.

## Install

The package needs Python 3.13 or newer. It has one runtime dependency, `babregen>=3.1.0,<4`.
Everything else is the standard library.

```bash
git clone https://github.com/bartzandbartz-research/babregen-slm.git
cd babregen-slm
```

With a checkout of babregen 3 beside it, the package runs from the two source directories:

```bash
PYTHONPATH=src:../babregen/src ../babregen/.venv/bin/python -m babregen_slm --version
```

## Start

The interface belongs to one project, a directory that holds `regen/architecture.toml`
inside a git repository. Start it there:

```bash
cd my-project
babregen-slm start
```

This is the one command for the interface. It checks git, uv, babregen, and the project,
one line each, and names the command that fixes what is missing. If the project has no
`.venv`, it shows `uv sync` and asks `Run it now? [y/N]`. If `regen/agents.toml` has commands
that are not approved, it shows each one and asks for the approval on this terminal. Then it
serves `127.0.0.1`, opens the setup page in the browser, and prints its address. Ctrl-C stops
it. With `--mock-model` the coach answers with a fixed text and asks no model server.

Without a project, `babregen-slm start --example` shows the commands that clone the examples
of babregen at the tag of the installed version, `babregen-v3.1.0` for babregen 3.1.0, or the newest state of the examples for that version,
such as `babregen-v3.1.0-1`, and
create the environment of `mathregen`. It asks `Run them? [y/N]`, runs them, and starts that
project.

## A study in the browser

The setup page shows what the interface found and freezes the study by presses. The page
"Study" then shows nine parts: Prepare, Calibrate, Run, Reproduce, Gate, Coding, Change, Report, and Improve.
The part Change exists only if the plan names changes after the runs. The report is written
once, after the last change. A change that the
project holds as a patch, `templates/study/changes/<name>.patch`, is made by the press.
The part Improve is optional: it leads from the findings of the study to committed
suggestions and to the next study.
One press does a part. The sentence beside the press names what it runs and which commit
and push it ends with. The rating of the gate and the answers of the coding are the steps of
the person.

## Commands

| command | what it does |
|:--|:--|
| `start [--port N] [--no-browser] [--check] [--mock-model] [--example [DIR]]` | the interface: the checks, the environment, the approval of the agents, then the pages of the study |
| `ask QUESTION` | ask the coach about the next action of the study |
| `diagnose [FILE]` | let the coach explain the output of a failed command |
| `suggest UNIT [--count N] [--write]` | ask the local model for intent items of one unit; babregen writes each as a suggestion record, which a person accepts or rejects |
| `export-otel RUN [-o FILE] [--endpoint URL] [--remote]` | write the events of a run as an OpenTelemetry trace |

`--root DIR` before the command names the project. A problem of the input is printed as
`babregen-slm: <message>` with exit code 2. No command runs a step of a study. The
interface does that by a button. Babregen does it in a terminal.

## Safety rules

1. The server binds `127.0.0.1` only and refuses a request whose `Host` is not its own address.
2. The browser gets in by a launch token that is valid once. Every later request needs the session cookie. Every POST needs the own `Origin` and a form token.
3. The route table is fixed. Commands run as argument lists, never through a shell. No request carries a path or a command line.
4. A command of `regen/agents.toml` runs only after a person approved it on the terminal of `babregen-slm start`. No page, flag, or variable approves.
5. The coach is given the words of the page "Study", what the person types, and excerpts of the documentation of both packages from a fixed file of the package. It opens no file of a study. No page shows a file below `sealed/` or `proposals/`.
6. A record is written only through babregen and after a press that names it. A record that exists is never replaced.

## Documentation

The Quarto site is built from `index.qmd` and `docs/*.qmd`: getting started
(`docs/getting-started.qmd`), the tutorial (`docs/tutorial.qmd`), the study of an own
project (`docs/study.qmd`), the reference of the interface (`docs/interface.qmd`), the coach
(`docs/coach.qmd`), the reference of the command line (`docs/reference.qmd`), the
architecture (`docs/architecture.qmd`), hosting (`docs/releasing.qmd`), and how to cite
(`docs/cite.qmd`). The target address is
<https://advm1.gm.fh-koeln.de/~bartz/babregen-slm/>.

## How to cite

A publication that uses babregen-slm cites the article that introduces the tool:

> Bartz-Beielstein, T., Klimm, M. S., and Hinterleitner, A. (2026). Regenerative Coding: Deleting Code Without Losing Knowledge? A Case Study with babregen and Local Small Language Models. arXiv:2610.17197. <https://doi.org/10.48550/arXiv.2610.17197>

The entry for BibTeX is the file
[CITATION.bib](https://github.com/bartzandbartz-research/babregen-slm/raw/main/CITATION.bib) of the repository, to copy or to download:

```bibtex
@misc{bart26x,
  author        = {Bartz-Beielstein, Thomas and Klimm, Marcel Samuel and Hinterleitner, Alexander},
  title         = {Regenerative Coding: Deleting Code Without Losing Knowledge? {A} Case Study with {babregen} and Local Small Language Models},
  year          = {2026},
  eprint        = {2610.17197},
  archivePrefix = {arXiv},
  primaryClass  = {cs.SE},
  doi           = {10.48550/arXiv.2610.17197},
  url           = {https://arxiv.org/abs/2610.17197}
}
```

[How to cite](https://advm1.gm.fh-koeln.de/~bartz/babregen-slm/docs/cite.html) of the documentation shows the same entry;
`CITATION.cff` holds it in the Citation File Format.

## Development

`make verify` checks the dependency, the syntax, the lint, the records, the tests, the
site, and its links. `make test-fast` runs the tests without the slow end-to-end ones.
`make doc-preview` serves the site locally.

```bash
make verify
make test-fast
make doc-preview
```

Against a checkout of babregen that is not released yet:

```bash
make verify BABREGEN_SRC=../babregen/src PY=../babregen/.venv/bin/python
```

No test loads a model. A fake server and a mock client answer. See
[CHANGELOG.md](CHANGELOG.md) for the history.

## Licence

AGPL-3.0-or-later, see [LICENSE](LICENSE).
