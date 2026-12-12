# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The checks before a study: they read, report and change nothing."""

from __future__ import annotations

import pytest

from babregen_slm import preflight

PS = "IDENTIFIER          CONTEXT  PARALLEL  STATUS\n"


def ids(results):
    return {r.check_id: r for r in results}


def test_a_babregen_that_is_missing_or_lacks_a_module_is_refused(monkeypatch):
    assert preflight.require_babregen()  # the babregen of this environment
    # there is no upper bound: a later babregen is accepted
    monkeypatch.setattr(preflight.metadata, "version", lambda name: "7.1.0")
    assert preflight.require_babregen() == "7.1.0"
    import sys

    monkeypatch.setitem(sys.modules, "babregen.studyplan", None)
    monkeypatch.setattr(preflight.metadata, "version", lambda name: "0.11.1")
    with pytest.raises(
        preflight.UnsupportedBabregen, match=r"needs babregen >=0\.15\.0"
    ):
        preflight.require_babregen()
    monkeypatch.undo()
    # a babregen before 0.15.0 has every module and no sampling in the plan
    import babregen.studyplan

    monkeypatch.delattr(babregen.studyplan.Generator, "options")
    monkeypatch.setattr(preflight.metadata, "version", lambda name: "0.14.0")
    with pytest.raises(
        preflight.UnsupportedBabregen, match=r"0\.14\.0 .* needs babregen >=0\.15\.0"
    ):
        preflight.require_babregen()
    monkeypatch.undo()

    def missing(name):
        raise preflight.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(preflight.metadata, "version", missing)
    # a source tree on the path has no package data and is accepted with its own version
    import babregen

    assert preflight.require_babregen() == babregen.__version__
    monkeypatch.setitem(sys.modules, "babregen", None)
    with pytest.raises(preflight.UnsupportedBabregen, match="not installed"):
        preflight.require_babregen()


def test_lms_ps_is_read_for_a_second_copy_a_missing_model_and_the_context_length():
    twice = PS + "m-35b   32768  1  IDLE\nm-35b:2 32768  1  IDLE\n"
    found = ids(preflight.check_lms_loaded("m-35b", 32768, twice))
    assert found["LMS_DUPLICATE"].status == "fail" and "LMS_LOADED" in found
    assert "lms unload m-35b:2" in found["LMS_DUPLICATE"].remediation
    small = ids(
        preflight.check_lms_loaded("m-35b", 32768, PS + "m-35b  4096  1  IDLE\n")
    )
    assert small["LMS_CONTEXT_MISMATCH"].status == "fail"
    other = ids(
        preflight.check_lms_loaded("m-35b", 32768, PS + "other  4096  1  IDLE\n")
    )
    assert other["LMS_NOT_LOADED"].status == "warn"


def test_the_scan_for_the_home_path_reads_only_and_opens_nothing_that_is_sealed(
    tmp_path,
):
    study = tmp_path / "study"
    home = "/Users/somebody"
    files = {
        "run-1/session.log": f"cwd {home}/x\n",
        "gate/sealed/first.toml": f"path {home}\n",
        "coding/proposals/a.toml": f"path {home}\n",
        "run-1/clean.txt": "nothing\n",
        "figures/plot.bin": b"\x00" + home.encode(),
    }
    for rel, content in files.items():
        path = study / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
    (study / "link.log").symlink_to(study / "gate/sealed/first.toml")
    before = {p: p.read_bytes() for p in study.rglob("*") if p.is_file()}
    assert preflight.scan_home_leaks(study, home) == ("run-1/session.log",)
    assert {p: p.read_bytes() for p in study.rglob("*") if p.is_file()} == before
    assert preflight.scan_home_leaks(tmp_path / "none", home) == ()


def test_the_preflight_reports_a_project_without_records_and_no_model(tmp_path):
    found = ids(preflight.run_preflight(tmp_path, None, None, None))
    assert found["PROJECT_NO_RECORDS"].status == "fail"
    assert found["MODEL_NOT_SET"].status == "warn"
    assert found["BABREGEN_VERSION_OK"].status == "ok"


def lock(root, version):
    (root / "uv.lock").write_text(
        f'version = 1\n\n[[package]]\nname = "other"\nversion = "9"\n\n'
        f'[[package]]\nname = "babregen"\nversion = "{version}"\n'
    )


def test_the_interface_runs_the_babregen_that_the_project_pins(tmp_path):
    running = preflight.require_babregen()
    assert preflight.pinned_babregen(tmp_path) is None  # no uv.lock: no pin
    assert preflight.require_pinned_babregen(tmp_path) == running
    (tmp_path / "uv.lock").write_text("not toml [")
    assert preflight.pinned_babregen(tmp_path) is None
    lock(tmp_path, running)
    assert preflight.require_pinned_babregen(tmp_path) == running
    assert (
        ids(preflight.run_preflight(tmp_path, None, None, None))[
            "BABREGEN_PIN_OK"
        ].status
        == "ok"
    )
    lock(tmp_path, "0.0.1")
    with pytest.raises(preflight.UnsupportedBabregen, match=r"pins babregen 0\.0\.1"):
        preflight.require_pinned_babregen(tmp_path)
    assert (
        ids(preflight.run_preflight(tmp_path, None, None, None))["BABREGEN_PIN"].status
        == "fail"
    )


# -- the question to the model server before a run starts


class Server:
    """A client that answers as a test says."""

    def __init__(self, loaded=None, offered=(), fails=None):
        self.loaded, self.offered, self.fails = loaded, offered, fails

    def loaded_models(self):
        if self.fails:
            raise self.fails
        return self.loaded

    def list_models(self):
        return list(self.offered)


def held(**answer) -> str:
    return " ".join(
        preflight.ready("m", 4096, "http://127.0.0.1:1", client=Server(**answer))
    )


def test_a_run_may_start_if_the_one_loaded_model_is_the_model_of_the_plan():
    assert held(loaded=[("m", 4096)]) == ""


def test_the_server_is_asked_before_a_run_and_every_difference_is_named():
    from babregen_slm.lmstudio import LmStudioError

    assert "did not answer: refused" in held(fails=LmStudioError("refused"))
    assert "has no model loaded. Load m with the context length 4096" in held(loaded=[])
    two = held(loaded=[("m", 4096), ("other", 4096)])
    assert "has 2 models loaded (m, other)" in two and "must not share" in two
    assert "has other loaded, and the plan names m" in held(loaded=[("other", 4096)])
    length = held(loaded=[("m", 8192)])
    assert "context length 8192, and the plan names 4096" in length


def test_a_server_without_a_list_of_loaded_models_is_asked_what_it_offers():
    from babregen_slm.lmstudio import NoLoadedList

    assert held(fails=NoLoadedList("no list"), offered=("m",)) == ""
    assert "does not offer the model m" in held(fails=NoLoadedList("no list"))


def test_an_endpoint_that_is_not_of_this_machine_is_a_reason_and_no_error():
    assert "did not answer" in " ".join(preflight.ready("m", 1, "http://example.org"))
