# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The checks before a study: the tools, the version of babregen and the model server.

The version of babregen is checked here and at every start of the command line
(`require_babregen`, which ``babregen-slm start`` calls),
because this package calls modules of babregen and a version before the first supported
one lacks them.
"""

from __future__ import annotations

import importlib.util
import re
import tomllib
from importlib import metadata
from pathlib import Path

from babregen.studyplan import StudyPlan

from babregen_slm.lmstudio import LmStudioClient, LmStudioError, NoLoadedList

__all__ = [
    "MINIMUM_BABREGEN",
    "UnsupportedBabregen",
    "generator_gap",
    "pinned_babregen",
    "ready",
    "require_babregen",
    "require_pinned_babregen",
    "scan_home_leaks",
    "setup_hash",
    "setup_hash_gap",
]

MINIMUM_BABREGEN = (0, 31, 0)
"""The first version of babregen that this package supports. There is no upper bound: a
later babregen is accepted, as the dependency in ``pyproject.toml`` says."""

NOT_OPENED = ("sealed", "proposals")
"""The directories of a gate and a coding that no check of this package opens."""


GENERATOR_MISSING = (
    "regen/ui.toml has no table [plan.generator]. It names the model, its SHA-256, the "
    "context length, the template and the reasoning mode of the runs, and the "
    "interface takes them from there. Write it with babregen plan FILE, where FILE is "
    "a TOML file with the tables [plan] and [plan.generator] (babregen plan alone shows "
    "the plan that regen/ui.toml has)."
)
"""What a run lacks if the plan has no generator."""

_GENERATOR_FIELDS = ("model", "model_sha256", "context_length", "template", "reasoning")
_HASH = re.compile(r"[0-9a-fA-F]{64}(?=\s|$)")


def generator_gap(plan: StudyPlan | None) -> str:
    """Why the plan does not name the generator of a run, or ``""`` if it does.

    A run takes its model, the hash of the model file, the context length, the template
    and the reasoning mode from the table ``[plan.generator]`` of ``regen/ui.toml`` and
    from nowhere else.

    Args:
        plan: The plan of the study; ``None`` if ``regen/ui.toml`` has none.

    Returns:
        str: The sentence that names the missing table, or the keys it leaves open.
    """
    made = plan.generator if plan is not None else None
    if made is None:
        return GENERATOR_MISSING
    open_ = [key for key in _GENERATOR_FIELDS if getattr(made, key) in ("", None)]
    if open_:
        return (
            f"[plan.generator] in regen/ui.toml leaves {', '.join(open_)} open. A run "
            "needs all five values of the generator, and no other source gives them. "
            "Write them with babregen plan FILE."
        )
    return ""


def setup_hash(root: Path, study: str) -> str:
    """The hash that the setup wrote to ``<study>/setup/model-sha256.txt``, in lower case.

    The file is read and nothing is computed.

    Returns:
        str: The 64 digits; ``""`` if the study is not named, the file is not there or
            cannot be read, or it does not start with a SHA-256.
    """
    if not study:
        return ""
    try:
        text = (root / study / "setup" / "model-sha256.txt").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return ""
    found = _HASH.match(text)
    return found[0].lower() if found else ""


def setup_hash_gap(root: Path, study: str, plan: StudyPlan | None) -> str:
    """Whether the hash that the setup wrote differs from the hash of the plan.

    The setup computes the SHA-256 of the model file and writes it to
    ``<study>/setup/model-sha256.txt``. A run is made with the model that the plan
    names, so the two hashes must be one.

    Args:
        root: The project root.
        study: The study directory below `root`; ``""`` without a study.
        plan: The plan of the study.

    Returns:
        str: A sentence that names both values and both sources; ``""`` if the file is
            not there yet, the plan names no hash, or the two are equal.
    """
    made = plan.generator if plan is not None else None
    if made is None or not made.model_sha256 or not study:
        return ""
    rel = f"{study}/setup/model-sha256.txt"
    try:
        text = (root / rel).read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    except (OSError, ValueError) as exc:
        return f"{rel} cannot be read ({exc}), so its hash cannot be compared with the plan."
    found = _HASH.match(text)
    have = found[0].lower() if found else ""
    if have == made.model_sha256.lower():
        return ""
    return (
        f"The hash of the model file in {rel}, which the setup wrote, is "
        f"{have or 'not a SHA-256 (the file starts with ' + repr(text[:20]) + ')'}. "
        f"The plan names {made.model_sha256} in [plan.generator] of regen/ui.toml. A run "
        "must be made with the model of the plan. If the plan is right, remove the "
        f"setup file in a terminal (rm {rel}) and write it again from the model file "
        "of the plan. If the file is right, correct the hash of the plan with "
        "babregen plan FILE."
    )


class UnsupportedBabregen(RuntimeError):
    """babregen is not installed, or lacks a module that this package calls."""


def _range() -> str:
    return ">=" + ".".join(map(str, MINIMUM_BABREGEN))


def require_babregen() -> str:
    """The version of the installed babregen, if this package supports it.

    There is no upper bound. The lower bound is what this package calls: the modules
    ``babregen.studyplan`` and ``babregen.studyfacts``, which exist from 0.12.0 on, and the
    generator of a plan and ``add-deviation``, which exist from 0.13.0 on, and the
    sampling of that generator, which exists from 0.15.0 on, and the name of the rater in a
    page and ``strip_rater``, which exist from 0.16.0 on, and the module
    ``babregen.redraft``, whose comparison the report of a study holds from 0.19.0 on, and
    ``read_deviations`` in ``babregen.studyfacts``, which the report that checks the hashes of
    the archive against the plan uses from 0.20.0 on, and the writer of a suggestion
    record, ``add_suggestion`` in ``babregen.write``, from 0.28.0 on, and the changes after
    the runs in the plan of a study, ``Change`` in ``babregen.studyplan``, from 0.29.0 on,
    and an evidence record without an intent item, which the command ``live`` writes, from
    0.31.0 on. The
    check looks at what is there and not at the number, so that a checkout of babregen
    before its release is accepted too.

    Raises:
        UnsupportedBabregen: If babregen is not installed or lacks a module.
    """
    try:
        text = metadata.version("babregen")
    except metadata.PackageNotFoundError:
        # a source tree on the path has no package data: its own version is taken
        try:
            import babregen
        except ImportError as exc:
            raise UnsupportedBabregen(
                f"babregen is not installed. This package needs babregen {_range()}."
            ) from exc
        text = str(getattr(babregen, "__version__", "of a source tree"))
    try:
        import babregen.commands.add_deviation  # from 0.13.0 on
        import babregen.studyfacts
        import babregen.studyplan
    except ImportError as exc:
        raise UnsupportedBabregen(
            f"babregen {text} is installed, and it has no module {exc.name}. This "
            f"package needs babregen {_range()}."
        ) from exc
    if not hasattr(babregen.studyplan.Generator, "options"):  # from 0.15.0 on
        raise UnsupportedBabregen(
            f"babregen {text} is installed, and the generator of its plan names no "
            f"sampling. This package needs babregen {_range()}."
        )
    import babregen.review.page

    if not hasattr(babregen.review.page, "strip_rater"):  # from 0.16.0 on
        raise UnsupportedBabregen(
            f"babregen {text} is installed, and its pages take no name of the rater. "
            f"This package needs babregen {_range()}."
        )
    if importlib.util.find_spec("babregen.redraft") is None:  # from 0.19.0 on
        raise UnsupportedBabregen(
            f"babregen {text} is installed, and its report compares no draft of a unit "
            f"record. This package needs babregen {_range()}."
        )
    import babregen.studyfacts

    if not hasattr(babregen.studyfacts, "read_deviations"):  # from 0.20.0 on
        raise UnsupportedBabregen(
            f"babregen {text} is installed, and its report checks no hash of the "
            f"archive. This package needs babregen {_range()}."
        )
    import babregen.write

    if not hasattr(babregen.write, "add_suggestion"):  # from 0.28.0 on
        raise UnsupportedBabregen(
            f"babregen {text} is installed, and it writes no suggestion record. "
            f"This package needs babregen {_range()}."
        )
    if not hasattr(babregen.studyplan, "Change"):  # from 0.29.0 on
        raise UnsupportedBabregen(
            f"babregen {text} is installed, and the plan of its studies names no change "
            f"after the runs. This package needs babregen {_range()}."
        )
    import babregen.spec

    if any(  # from 0.31.0 on the key is optional
        entry.key == "intent" and entry.required
        for entry in babregen.spec.FIELDS["evidence"]
    ):
        raise UnsupportedBabregen(
            f"babregen {text} is installed, and its evidence records need an intent "
            f"item. This package needs babregen {_range()}."
        )
    return text


def pinned_babregen(root: Path) -> str | None:
    """The version of babregen that ``uv.lock`` of the project at `root` pins.

    ``None`` if the project has no such file, if the file cannot be read, or if it does not
    name babregen.
    """
    try:
        lock = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None
    for package in lock.get("package", ()):
        if isinstance(package, dict) and package.get("name") == "babregen":
            version = package.get("version")
            return version if isinstance(version, str) else None
    return None


def require_pinned_babregen(root: Path) -> str:
    """The version of the running babregen, if it is the one that the project pins.

    A step of the interface runs babregen with the Python that runs the interface. A study
    names ``uv.lock`` in its protocol record as the pin of the tool, so an interface that
    is started from another environment would judge with another babregen than the study
    states. A project without ``uv.lock``, or whose file does not name babregen, has no
    pin, and every supported babregen is accepted.

    Raises:
        UnsupportedBabregen: If ``uv.lock`` of the project pins another version than the
            one that runs.
    """
    running = require_babregen()
    pinned = pinned_babregen(root)
    if pinned is not None and pinned != running:
        raise UnsupportedBabregen(
            f"this interface runs babregen {running}, and uv.lock of the project pins "
            f"babregen {pinned}. A step would judge with another babregen than the "
            "project states. Start the interface in the environment of the project: "
            "`uv run babregen-slm start` in the project root, with babregen-slm among its "
            "dependencies."
        )
    return running


def ready(
    model: str, context_length: int, endpoint: str, client: LmStudioClient | None = None
) -> tuple[str, ...]:
    """Why a run must not start now: what the model server says against the plan.

    A run that starts against a server that is down, or that has another model loaded,
    is recorded as aborted and costs a try of the study. This question is asked first.
    It is a list of models and no prompt.

    Args:
        model: The model of the plan (``[plan.generator]``).
        context_length: The context length of the plan.
        endpoint: The address of the model server.
        client: A client to ask in the place of one for `endpoint`.

    Returns:
        tuple[str, ...]: One sentence for each difference; empty if the run may start. A
            server without a list of loaded models is asked which models it offers, and
            its context length cannot be compared.
    """
    try:
        client = client or LmStudioClient(endpoint, timeout=3.0)
        try:
            loaded = client.loaded_models()
        except NoLoadedList:
            if model in client.list_models():
                return ()
            return (
                f"The model server at {endpoint} does not offer the model {model}.",
            )
    except (LmStudioError, ValueError) as exc:
        return (f"The model server at {endpoint} did not answer: {exc}",)
    if not loaded:
        return (
            (
                f"The model server at {endpoint} has no model loaded. Load {model} "
                f"with the context length {context_length}."
            ),
        )
    if len(loaded) > 1:
        names = ", ".join(name for name, _ in loaded)
        return (
            (
                f"The model server has {len(loaded)} models loaded ({names}). Unload "
                f"all but {model}: a run must not share the server."
            ),
        )
    name, length = loaded[0]
    if name != model:
        return (
            (
                f"The model server has {name} loaded, and the plan names {model}. "
                "Load the model of the plan, or correct the plan."
            ),
        )
    if length != context_length:
        return (
            (
                f"{model} is loaded with the context length {length}, and the "
                f"plan names {context_length}. Load it again with the context "
                "length of the plan, or correct the plan."
            ),
        )
    return ()


def scan_home_leaks(study_dir: Path, home: str | None = None) -> tuple[str, ...]:
    """The files below `study_dir` that hold the path of the home directory.

    The scan reads and changes nothing: most files of a study are bound to a hash, and a
    changed byte breaks the chain. Nothing below ``sealed/`` or ``proposals/`` is
    opened, a symbolic link is not followed, and a binary file is skipped.

    Returns:
        tuple[str, ...]: Paths below `study_dir`, sorted.
    """
    needle = (home if home is not None else str(Path.home())).encode()
    if not needle or not study_dir.is_dir():
        return ()
    found = []
    for path in sorted(study_dir.rglob("*")):
        parts = path.relative_to(study_dir).parts
        if set(parts) & set(NOT_OPENED) or path.is_symlink() or not path.is_file():
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if b"\x00" not in raw and needle in raw:
            found.append(path.relative_to(study_dir).as_posix())
    return tuple(found)
