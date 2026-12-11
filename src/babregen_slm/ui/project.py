# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The project of the interface: its git directory, its state directory and its pilots.

A project is a directory with a ``regen/`` tree inside a git repository. The server keeps
everything it writes for this clone below the git directory, in
``<git-dir>/babregen-ui/<key>/``, where git never tracks it. The package directories that
the person may choose as pilots are listed by the server itself; a request never names a
path, it names one of these.
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import babregen._git as _git  # noqa: PLR0402 - the check reads "from babregen import" as the root package
from babregen._tools import ConfigurationError
from babregen.spec import RegenSpec, SpecError, load_spec

__all__ = ["Loaded", "Package", "Project", "load", "packages", "pilot_modules"]


@dataclass(frozen=True)
class Project:
    """A project inside a git repository.

    Attributes:
        root (Path): The project root, the directory that holds ``regen/``.
        git_dir (Path): The absolute git directory of the clone.
        prefix (str): The path of the project inside its repository, with a trailing slash;
            ``""`` at the top.
        key (str): A stable name of the project inside the repository, different for every
            position (a readable part and a hash of the position).

    """

    root: Path
    git_dir: Path
    key: str
    prefix: str = ""

    @property
    def name(self) -> str:
        return self.root.name

    @property
    def state_dir(self) -> Path:
        return self.git_dir / "babregen-ui" / self.key

    @classmethod
    def open(cls, root: Path) -> Project:
        """The project at `root`.

        Raises:
            ConfigurationError: If `root` is not inside a git repository, or git is
                missing.
        """
        root = root.resolve()
        done = _git.run(root, "rev-parse", "--absolute-git-dir")
        if done.returncode != 0:
            raise ConfigurationError(
                f"babregen-slm web needs a git repository: {root} is not inside one"
            )
        git_dir = Path(done.stdout.strip())
        shown = _git.prefix(root).strip("/")
        # A readable name, and a hash of the position so that ``a/b`` and ``a-b`` never share
        # a state directory; the top of the repository is ``root``, which no position takes.
        slug = re.sub(r"[^A-Za-z0-9._-]", "_", shown.replace("/", "-"))
        digest = hashlib.sha256(shown.encode("utf-8")).hexdigest()[:8]
        key = f"{slug}-{digest}" if shown else "root"
        return cls(root, git_dir, key, _git.prefix(root))


def below_project(rel: object) -> bool:
    """Whether `rel` is a plain relative path below the project.

    A value read from a file of the project (a report, a run record, a job record) must not
    become a path outside it, or an option of a command that it is passed to.
    """
    if not isinstance(rel, str) or not rel or "\0" in rel or "\n" in rel:
        return False
    path = PurePosixPath(rel)
    return not path.is_absolute() and ".." not in path.parts


def plain(text: object, *places: Path) -> str:
    """`text` without the absolute path of any of `places` (the project, its git directory):
    what a page shows of a message of the engine names files below the project, not the
    disk of this machine."""
    out = str(text)
    for place in places:
        for form in dict.fromkeys((str(place), str(place.resolve()))):
            out = out.replace(form + "/", "").replace(form, ".")
    return out


def read_toml(path: Path) -> dict:
    """Read a TOML file of the project as a table.

    Raises:
        OSError: If the file cannot be read.
        UnicodeDecodeError: If it is not UTF-8 text.
        tomllib.TOMLDecodeError: If it is not valid TOML.
    """
    return tomllib.loads(path.read_text(encoding="utf-8"))


def unit_stem(spec: RegenSpec, module: str) -> str:
    """The name of a unit without the package, which names its results: ``fibonacci`` for
    ``mathregen.fibonacci``."""
    return module.removeprefix(spec.architecture.package + ".")


@dataclass(frozen=True)
class Package:
    """A package directory that can be a pilot.

    Attributes:
        name (str): The dotted name, for example ``mathregen`` or ``mathregen.core``.
        path (str): The POSIX path below the project root.
        modules (tuple[str, ...]): The dotted names of the modules directly in it; each
            is a unit that can be recorded.
        recorded (tuple[str, ...]): The modules of `modules` that have a unit record.

    """

    name: str
    path: str
    modules: tuple[str, ...]
    recorded: tuple[str, ...]


@dataclass(frozen=True)
class Loaded:
    """The records of a project, or the reason they could not be read.

    Attributes:
        spec (RegenSpec | None): The records; ``None`` if they did not load.
        problem (str): Why not; empty if they did.
        missing (bool): Whether the reason is that ``regen/architecture.toml`` does not
            exist.

    """

    spec: RegenSpec | None
    problem: str = ""
    missing: bool = False


def load(root: Path) -> Loaded:
    """Load the records of the project at `root` without raising.

    Examples:
        ```{python}
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from babregen import make_sample_repo
        from babregen_slm.ui.project import load

        with TemporaryDirectory() as tmp:
            print(load(make_sample_repo(Path(tmp) / "demo")).problem == "")
            print(load(Path(tmp)).missing)
        ```

    """
    try:
        return Loaded(load_spec(root))
    except FileNotFoundError:
        return Loaded(None, "regen/architecture.toml was not found", missing=True)
    except SpecError as exc:
        return Loaded(None, str(exc))


def packages(spec: RegenSpec) -> tuple[Package, ...]:
    """The package of the architecture record and its subpackages, in path order.

    A subpackage is a directory with an ``__init__.py`` whose name is an identifier.
    Links to directories are not followed.

    Args:
        spec: The loaded records.

    Returns:
        tuple[Package, ...]: One entry per package directory; none if the directory of
        the package does not exist.

    """
    architecture = spec.architecture
    base = (spec.root / architecture.source_dir / architecture.package).resolve()
    top = spec.root.resolve()
    if top not in base.parents or not base.is_dir():
        return ()
    directories = [base]
    directories += sorted(
        found.parent
        for found in base.rglob("__init__.py")
        if found.parent != base
        and all(part.isidentifier() for part in found.parent.relative_to(base).parts)
    )
    found_packages = []
    for directory in directories:
        parts = (architecture.package, *directory.relative_to(base).parts)
        modules = tuple(
            ".".join((*parts, path.stem))
            for path in sorted(directory.glob("*.py"))
            if path.is_file() and path.stem.isidentifier() and path.stem != "__init__"
        )
        found_packages.append(
            Package(
                ".".join(parts),
                directory.relative_to(top).as_posix(),
                modules,
                tuple(name for name in modules if name in spec.units),
            )
        )
    return tuple(found_packages)


def pilot_modules(spec: RegenSpec, pilots: tuple[str, ...]) -> tuple[str, ...]:
    """The modules of the chosen pilots, each package listed once, in the order chosen.

    A pilot that is no longer a package directory contributes nothing.
    """
    by_name = {package.name: package for package in packages(spec)}
    return tuple(
        module
        for pilot in dict.fromkeys(pilots)
        if pilot in by_name
        for module in by_name[pilot].modules
    )
