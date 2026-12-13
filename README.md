# babregen-slm

The graphical interface of [babregen](https://advm1.gm.fh-koeln.de/~bartz/babregen/) in the
browser, with a small local language model as coach.

The repository is private and the package is not on PyPI. The classifier
`Private :: Do Not Upload` in `pyproject.toml` guards against an upload.

## Roles

babregen is the core. It is a command line tool for studies of regenerative software, and it
decides and checks, in a terminal.

babregen-slm is the add-on. The interface shows a study as pages in a browser and runs the
steps of babregen by a button. The coach, a small language model on this machine, explains
the next action. babregen-slm drives babregen and never replaces its checks.

The interface was the command `babregen ui` up to babregen 0.11.1. Since 0.2.0 it is part
of this package as `babregen-slm start`.

## Install

The package needs Python 3.13 or newer. It has one runtime dependency, `babregen>=0.15.0`.
Everything else is the standard library.

```bash
git clone git@maans04.gm.fh-koeln.de:bartzbeielstein/babregen-slm.git
cd babregen-slm
```

With a checkout of babregen beside it, the package runs from the two source directories:

```bash
PYTHONPATH=src:../babregen/src ../babregen/.venv/bin/python -m babregen_slm --version
```

## Start

```bash
cd my-project          # the directory that holds regen/, inside a git repository
babregen-slm start
```

One command. It checks git, uv, babregen and the project, one line each, and names the
command that fixes what is missing. If the project has no `.venv`, it offers `uv sync` and
asks `Run it now? [y/N]`. If `regen/agents.toml` has commands that are not approved, it shows
each and asks for the approval on this terminal. Then it serves `127.0.0.1`, opens the setup
page in the browser and prints its address. Ctrl-C stops it. `babregen-slm start --mock-model`
is a trial without a model: the coach answers with a fixed text.

Without a project, `babregen-slm start --example` shows the commands that clone the examples
of babregen at the tag of the installed version and create the environment of `mathregen`,
asks `Run them? [y/N]`, runs them and starts that project.

## Commands

| command | what it does |
|:--|:--|
| `start [--port N] [--no-browser] [--check] [--mock-model] [--example [DIR]]` | the interface: checks, environment, approval of the agents, then the study, its steps, the gate and the coding |
| `ask QUESTION` | ask the coach about the next action of the study |
| `diagnose [FILE]` | let the coach explain the output of a failed command |
| `draft-deviation --clause N --text T [--id ID]` | print an entry of `deviations.toml` from your words |
| `draft-intent UNIT --goal T [--notes T] [--write] [--dry-run] [--yes]` | draft intent items for a unit |
| `draft-decision ID --title T --driver T --decision T --approved-by NAME [--write] [--dry-run] [--yes]` | draft a decision record |
| `suggest-evals UNIT` | outline evaluations for a unit |

`--root DIR` before the command names the project. A problem of the input is printed as
`babregen-slm: <message>` with exit code 2. No command runs a step of a study: the
interface does that by a button, and babregen does it in a terminal.

## Safety rules

1. The server binds `127.0.0.1` only and refuses a request whose `Host` is not its own address.
2. The browser gets in by a launch token that is valid once. Every later request needs the session cookie, and every POST needs the own `Origin` and a form token.
3. The route table is fixed, and commands run as argument lists, never through a shell. No request carries a path or a command line.
4. The coach is given the words of the page "Study" and what the person types. It opens no file, and no page shows a file below `sealed/` or `proposals/`.
5. A record is written only through babregen and after a yes. A record that exists is never replaced.

## Documentation

The Quarto site is built from `index.qmd` and `docs/*.qmd`: getting started
(`docs/getting-started.qmd`), the guide of the interface (`docs/interface.qmd`), the coach
and the drafts (`docs/coach.qmd`), the reference (`docs/reference.qmd`), the architecture
(`docs/architecture.qmd`), and hosting (`docs/releasing.qmd`). The target address is
<https://advm1.gm.fh-koeln.de/~bartz/babregen-slm/>.

## Development

```bash
make verify        # the dependency, syntax, lint, the records, the tests, the site and its links
make test-fast     # the tests without the slow end-to-end ones
make doc-preview   # serve the site locally
```

Against a checkout of babregen that is not released yet:

```bash
make verify BABREGEN_SRC=../babregen/src PY=../babregen/.venv/bin/python
```

No test loads a model: a fake server and a mock client answer. See
[CHANGELOG.md](CHANGELOG.md) for the history.

## Licence

AGPL-3.0-or-later, see [LICENSE](LICENSE).
