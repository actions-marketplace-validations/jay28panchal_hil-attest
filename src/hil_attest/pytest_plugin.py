"""pytest plugin that writes a hil-attest statement when the test session ends."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from .attestation import create_statement, load_dut_metadata, write_statement
from .junit import SKIPPED_MODES, parse_junit

_SETTINGS = pytest.StashKey[dict]()
_SUMMARY = pytest.StashKey[str]()
_EARLY_WARNING = pytest.StashKey[str]()
_OBSERVED = pytest.StashKey[dict]()
_TAGGED = pytest.StashKey[bool]()
_TARGET_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")

# pytest-embedded services that run the firmware without a physical board.
_EMULATED_SERVICES = {"qemu", "wokwi", "espemu"}


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("hil-attest", "hardware-in-the-loop test attestation")
    group.addoption(
        "--hil-attest-output",
        metavar="PATH",
        help="write an in-toto attestation here when the session ends (enables the plugin)",
    )
    group.addoption(
        "--hil-attest-artifact",
        action="append",
        default=[],
        metavar="PATH",
        help="firmware file that was tested; repeatable (TARGET=PATH with --hil-attest-split-by-target)",
    )
    group.addoption(
        "--hil-attest-artifact-root",
        metavar="DIR",
        help="name artifacts by their path under DIR instead of their basename",
    )
    group.addoption(
        "--hil-attest-dut",
        action="append",
        default=[],
        metavar="PATH",
        help="DUT metadata JSON file (TARGET=PATH, repeatable, with --hil-attest-split-by-target)",
    )
    group.addoption(
        "--hil-attest-board",
        action="append",
        default=[],
        metavar="NAME",
        help=(
            "board name; with it, DUT metadata is generated and --hil-attest-dut is not needed "
            "(TARGET=NAME, repeatable, with --hil-attest-split-by-target)"
        ),
    )
    group.addoption(
        "--hil-attest-split-by-target",
        action="store_true",
        help=(
            "write one attestation per target, named OUTPUT.TARGET.json, each with only the "
            "testcases and artifacts of that target"
        ),
    )
    group.addoption(
        "--hil-attest-target",
        metavar="NAME",
        help="target chip for generated DUT metadata (default: pytest-embedded's target)",
    )
    group.addoption(
        "--hil-attest-evidence",
        action="append",
        default=[],
        metavar="PATH",
        help="log or other evidence file to bind; repeatable",
    )
    group.addoption("--hil-attest-run-url", metavar="URL", help="CI or lab run link")
    group.addoption(
        "--hil-attest-skipped-as",
        choices=SKIPPED_MODES,
        default="warned",
        help="list skipped tests in warnedTests (default) or omit them from all lists",
    )
    group.addoption(
        "--hil-attest-force",
        action="store_true",
        help="replace an existing attestation file",
    )
    group.addoption(
        "--hil-attest-on-error",
        choices=("fail", "warn"),
        default="fail",
        help=(
            "when the attestation cannot be written, fail the session (default) or "
            "print a warning and keep pytest's own exit status"
        ),
    )


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    output = config.getoption("hil_attest_output")
    if not output:
        return
    if hasattr(config, "workerinput"):
        # pytest-xdist worker: only record test targets; the controller writes the attestations.
        if config.getoption("hil_attest_split_by_target"):
            config.stash[_SETTINGS] = {"per_target": {}, "worker": True}
        return

    base = config.invocation_params.dir
    split = config.getoption("hil_attest_split_by_target")
    raw_artifacts = config.getoption("hil_attest_artifact")
    root = config.getoption("hil_attest_artifact_root")
    duts = config.getoption("hil_attest_dut")
    boards = config.getoption("hil_attest_board")
    if not raw_artifacts:
        raise pytest.UsageError("--hil-attest-output requires at least one --hil-attest-artifact")
    if not duts and not boards:
        raise pytest.UsageError(
            "--hil-attest-output requires --hil-attest-dut or --hil-attest-board"
        )
    if split:
        if config.getoption("hil_attest_target"):
            raise pytest.UsageError(
                "--hil-attest-target cannot be used with --hil-attest-split-by-target"
            )
        artifacts = None
        per_target = {
            "artifacts": _by_target(raw_artifacts, "--hil-attest-artifact", base, multiple=True),
            "duts": _by_target(duts, "--hil-attest-dut", base),
            "boards": _by_target(boards, "--hil-attest-board"),
        }
        dut = board = None
    else:
        if len(duts) > 1 or len(boards) > 1:
            raise pytest.UsageError(
                "give --hil-attest-dut and --hil-attest-board once, "
                "or pass --hil-attest-split-by-target"
            )
        artifacts = [base / p for p in raw_artifacts]
        per_target = None
        dut = duts[0] if duts else None
        board = boards[0] if boards else None

    output_path = (base / output).resolve()
    force = config.getoption("hil_attest_force")
    on_error = config.getoption("hil_attest_on_error")
    if split:
        planned = [_target_path(output_path, t) for t, _ in per_target["artifacts"].values()]
    else:
        planned = [output_path]
    try:
        _check_outputs(planned, force)
    except ValueError as error:
        # Say so before the tests: a hardware run is long, and its result would not be recorded.
        if on_error == "fail":
            raise pytest.UsageError(f"hil-attest: {error}") from None
        config.stash[_EARLY_WARNING] = _failure_message(on_error, error)

    # The attestation is built from JUnit XML, so produce it next to the output when not requested.
    if not config.option.xmlpath:
        config.option.xmlpath = str(output_path.with_suffix(".junit.xml"))

    config.stash[_SETTINGS] = {
        "output": output_path,
        "artifacts": artifacts,
        "artifact_root": base / root if root else None,
        "dut": base / dut if dut else None,
        "board": board,
        "target": config.getoption("hil_attest_target"),
        "evidence": [base / p for p in config.getoption("hil_attest_evidence")],
        "junit": (base / config.option.xmlpath).resolve(),
        "run_url": config.getoption("hil_attest_run_url"),
        "force": force,
        "on_error": on_error,
        "skipped_as": config.getoption("hil_attest_skipped_as"),
        "per_target": per_target,
    }
    config.stash[_OBSERVED] = {
        "targets": set(),
        "services": set(),
    }


def pytest_report_header(config: pytest.Config) -> str | None:
    return config.stash.get(_EARLY_WARNING, None)


def _target_path(output: Path, target: str) -> Path:
    return output.with_name(f"{output.stem}.{target}{output.suffix}")


def _check_outputs(paths, force: bool) -> None:
    existing = [str(path) for path in paths if path.exists()]
    if existing and not force:
        raise ValueError(
            f"output already exists: {', '.join(existing)}; pass --hil-attest-force to replace it"
        )


def _failure_message(on_error: str, error: Exception) -> str:
    if on_error == "warn":
        return f"hil-attest: WARNING: no attestation written: {error}"
    return f"hil-attest: FAILED to write attestation: {error}"


def _by_target(values, option, base=None, multiple=False) -> dict:
    """Parse TARGET=VALUE options into {target_lower: (target, value or [values])}."""
    result: dict = {}
    for raw in values:
        target, sep, value = raw.partition("=")
        target = target.strip()
        if not sep or not value or not _TARGET_NAME.fullmatch(target):
            raise pytest.UsageError(
                f"{option} must be TARGET=VALUE with --hil-attest-split-by-target, got {raw!r}"
            )
        value = base / value if base is not None else value
        key = target.lower()
        if multiple:
            result.setdefault(key, (target, []))[1].append(value)
        elif key in result:
            raise pytest.UsageError(f"{option} is given twice for target {target!r}")
        else:
            result[key] = (target, value)
    return result


def _values(value):
    return value if isinstance(value, (list, tuple)) else (value,)


def _known(value) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() not in ("", "auto") else None


def _dut_target(dut) -> str | None:
    # A plain pytest-embedded Dut has no target; serial and app services carry the detected chip.
    for owner in (dut, getattr(dut, "serial", None), getattr(dut, "app", None)):
        target = _known(getattr(owner, "target", None))
        if target:
            return target
    return None


def _item_targets(item) -> list[str]:
    """Targets a test ran on, one per DUT: the DUT's own, else the target fixture's."""
    funcargs = getattr(item, "funcargs", {})
    fixture = [t.strip() for v in _values(funcargs.get("target")) if isinstance(v, str)
               for t in v.split("|")]
    duts = _values(funcargs["dut"]) if "dut" in funcargs else ()
    if not duts:
        return [t for t in map(_known, fixture) if t]
    targets = []
    for index, dut in enumerate(duts):
        target = _dut_target(dut)
        if target is None and fixture:
            if len(fixture) == len(duts):
                target = _known(fixture[index])
            elif len(fixture) == 1:
                target = _known(fixture[0])
            else:
                # Ambiguous: record every fixture target rather than guess which DUT ran which.
                targets.extend(t for t in map(_known, fixture) if t)
                continue
        if target:
            targets.append(target)
    return targets


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    # Record each test's target in the JUnit report, so a split can be checked from the report alone.
    settings = item.config.stash.get(_SETTINGS, None)
    if settings is not None and settings["per_target"] is not None and not item.stash.get(_TAGGED, False):
        targets = _item_targets(item)
        if targets:
            item.user_properties.append(("target", "|".join(targets)))
            item.stash[_TAGGED] = True
    yield


@pytest.hookimpl(hookwrapper=True)
def pytest_fixture_setup(fixturedef, request):
    outcome = yield
    observed = request.config.stash.get(_OBSERVED, None)
    if observed is None or fixturedef.argname not in ("target", "dut", "embedded_services"):
        return
    try:
        result = outcome.get_result()
    except BaseException:
        return
    for value in _values(result):
        if fixturedef.argname == "dut":
            value = getattr(value, "target", None)
        if not isinstance(value, str) or not value or value == "auto":
            continue
        if fixturedef.argname == "embedded_services":
            observed["services"].update(v.strip() for v in value.split(",") if v.strip())
        else:
            observed["targets"].add(value)


def _reported_targets(settings: dict) -> tuple[str, ...]:
    try:
        return parse_junit(settings["junit"]).targets
    except (OSError, ValueError):
        return ()


def _dut_file(settings: dict, observed: dict) -> Path:
    """Return the DUT metadata file, generating it when only a board name was given."""
    # A target the report records per testcase is the effective one; fixtures are the fallback.
    reported = _reported_targets(settings)
    targets = {t.lower(): t for t in (reported or observed["targets"])}
    if len(targets) > 1:
        raise ValueError(
            "the session used several targets (" + ", ".join(sorted(targets.values())) + "); "
            "pass --hil-attest-split-by-target for one attestation per target"
        )
    seen = next(iter(targets.values()), None)

    if settings["dut"] is not None:
        declared = str(load_dut_metadata(settings["dut"]).get("target", ""))
        if seen and declared.lower() != seen.lower():
            raise ValueError(
                f"DUT metadata says target {declared!r} but pytest-embedded used {seen!r}"
            )
        return settings["dut"]

    target = settings["target"] or seen
    if not target:
        raise ValueError(
            "no target: pass --hil-attest-target, or run pytest-embedded with --target"
        )
    if settings["target"] and seen and settings["target"].lower() != seen.lower():
        raise ValueError(
            f"--hil-attest-target is {settings['target']!r} but pytest-embedded used {seen!r}"
        )
    return _write_dut(
        settings["output"].with_suffix(".dut.json"),
        settings["board"],
        target,
        observed,
        bool(observed["targets"] or reported),
    )


def _write_dut(path: Path, board: str, target: str, observed: dict, saw_targets: bool) -> Path:
    metadata = {"board": board, "target": target}
    services = sorted(observed["services"])
    # Installed is not enough: only a run that used its fixtures counts as pytest-embedded.
    used = services or saw_targets
    metadata["runner"] = "pytest-embedded" if used else "pytest"
    if services:
        metadata["services"] = services
        if _EMULATED_SERVICES.intersection(services):
            metadata["emulated"] = True
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def _split_statements(settings: dict, observed: dict) -> list[tuple[str, Path, dict]]:
    """Build one statement per target the report records; nothing is written on any error."""
    reported = {t.lower(): t for t in parse_junit(settings["junit"]).targets}
    if not reported:
        raise ValueError("the JUnit report records no target for any testcase")
    for key, (target, _) in settings["per_target"]["artifacts"].items():
        if key not in reported:
            raise ValueError(f"artifacts were given for target {target!r}, but no test ran on it")
    _check_outputs([_target_path(settings["output"], t) for t in reported.values()], settings["force"])

    generated: list[Path] = []
    try:
        return _build_split(settings, observed, reported, generated)
    except Exception:
        # Leave nothing behind when the split fails part-way.
        for path in generated:
            path.unlink(missing_ok=True)
        raise


def _build_split(settings: dict, observed: dict, reported: dict, generated: list) -> list:
    """Build the per-target statements, noting each generated DUT file in generated."""
    per_target = settings["per_target"]
    output = settings["output"]
    statements = []
    for key, target in sorted(reported.items()):
        if not _TARGET_NAME.fullmatch(target):
            raise ValueError(f"target name {target!r} cannot be used in a file name")
        if key not in per_target["artifacts"]:
            raise ValueError(f"no --hil-attest-artifact {target}=PATH was given")
        if key in per_target["duts"]:
            dut = per_target["duts"][key][1]
        elif key in per_target["boards"]:
            dut = _write_dut(
                output.with_name(f"{output.stem}.{target}.dut.json"),
                per_target["boards"][key][1],
                target,
                observed,
                True,
            )
            generated.append(dut)
        else:
            raise ValueError(f"no --hil-attest-board or --hil-attest-dut for target {target!r}")
        statement = create_statement(
            artifacts=per_target["artifacts"][key][1],
            junit=settings["junit"],
            dut=dut,
            evidence=settings["evidence"],
            run_url=settings["run_url"],
            skipped_as=settings["skipped_as"],
            artifact_root=settings["artifact_root"],
            only_target=target,
        )
        statements.append((target, _target_path(output, target), statement))
    return statements


# A wrapper runs after every plain pytest_sessionfinish, including trylast ones that
# rewrite the JUnit report (pytest-embedded does), so the final file is hashed.
@pytest.hookimpl(hookwrapper=True, trylast=True)
def pytest_sessionfinish(session: pytest.Session):
    yield
    settings = session.config.stash.get(_SETTINGS, None)
    if settings is None or settings.get("worker"):
        return
    try:
        if settings["per_target"] is not None:
            written = _write_split(settings, session.config.stash[_OBSERVED])
        else:
            written = _write_single(settings, session.config.stash[_OBSERVED])
    except (OSError, ValueError) as error:
        session.config.stash[_SUMMARY] = _failure_message(settings["on_error"], error)
        if settings["on_error"] == "fail":
            session.exitstatus = pytest.ExitCode.INTERNAL_ERROR
        return
    session.config.stash[_SUMMARY] = f"hil-attest: wrote {written}"


def _write_split(settings: dict, observed: dict) -> str:
    statements = _split_statements(settings, observed)
    for _, path, statement in statements:
        write_statement(path, statement, force=settings["force"])
    return ", ".join(
        f"{path.name} ({statement['predicate']['result']})" for _, path, statement in statements
    )


def _write_single(settings: dict, observed: dict) -> str:
    # Checked before _dut_file, which would replace the DUT file an existing attestation binds.
    _check_outputs([settings["output"]], settings["force"])
    statement = create_statement(
        artifacts=settings["artifacts"],
        junit=settings["junit"],
        dut=_dut_file(settings, observed),
        evidence=settings["evidence"],
        run_url=settings["run_url"],
        skipped_as=settings["skipped_as"],
        artifact_root=settings["artifact_root"],
    )
    write_statement(settings["output"], statement, force=settings["force"])
    return f"{settings['output']} (result: {statement['predicate']['result']})"


def pytest_terminal_summary(terminalreporter, config: pytest.Config) -> None:
    message = config.stash.get(_SUMMARY, None)
    if message:
        terminalreporter.write_sep("-", message)
