from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import xml.etree.ElementTree as ET

MAX_JUNIT_BYTES = 10 * 1024 * 1024
SKIPPED_MODES = ("warned", "omit")


@dataclass(frozen=True)
class TestResults:
    passed: tuple[str, ...]
    warned: tuple[str, ...]
    failed: tuple[str, ...]
    skipped: tuple[str, ...] = ()
    targets: tuple[str, ...] = ()

    @property
    def result(self) -> str:
        if self.failed:
            return "FAILED"
        if self.warned or self.skipped:
            return "WARNED"
        return "PASSED"


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _case_name(case: ET.Element) -> str:
    name = case.attrib.get("name", "").strip() or "unnamed"
    scope = (
        case.attrib.get("classname", "").strip()
        or case.attrib.get("file", "").strip()
    )
    return f"{scope}::{name}" if scope else name


def _case_targets(case: ET.Element) -> list[str]:
    """Targets recorded on a testcase, as an attribute or a property; multi-DUT joins them with |."""
    values = [case.attrib.get("target", "")]
    for child in case:
        if _local_name(child.tag) != "properties":
            continue
        for prop in child:
            if _local_name(prop.tag) == "property" and prop.attrib.get("name") == "target":
                values.append(prop.attrib.get("value", ""))
    targets = []
    for value in values:
        for target in value.split("|"):
            target = target.strip()
            if target and target.lower() != "auto":
                targets.append(target)
    return targets


def _deduplicate(name: str, counts: dict[str, int]) -> str:
    count = counts.get(name, 0) + 1
    counts[name] = count
    return name if count == 1 else f"{name} [{count}]"


def parse_junit(
    path: Path, skipped_as: str = "warned", only_target: str | None = None
) -> TestResults:
    """Parse a JUnit report; with only_target, keep the testcases that ran on that target."""
    if skipped_as not in SKIPPED_MODES:
        raise ValueError(f"skipped_as must be one of {', '.join(SKIPPED_MODES)}")
    size = path.stat().st_size
    if size > MAX_JUNIT_BYTES:
        raise ValueError(
            f"JUnit file is {size} bytes; the limit is {MAX_JUNIT_BYTES}"
        )

    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as exc:
        raise ValueError(f"invalid JUnit XML: {exc}") from exc

    passed: list[str] = []
    warned: list[str] = []
    failed: list[str] = []
    skipped: list[str] = []
    counts: dict[str, int] = {}
    targets: dict[str, str] = {}

    for case in root.iter():
        if _local_name(case.tag) != "testcase":
            continue

        name = _deduplicate(_case_name(case), counts)
        case_targets = {t.lower(): t for t in _case_targets(case)}
        if only_target is not None:
            if not case_targets:
                raise ValueError(f"testcase {name!r} has no recorded target")
            if len(case_targets) > 1:
                raise ValueError(
                    f"testcase {name!r} ran on several targets "
                    f"({', '.join(sorted(case_targets.values()))}); "
                    "multi-DUT testcases cannot be split by target"
                )
            if only_target.lower() not in case_targets:
                continue
        for key, target in case_targets.items():
            targets.setdefault(key, target)
        outcomes = {_local_name(child.tag) for child in case}
        if "failure" in outcomes or "error" in outcomes:
            failed.append(name)
        elif "skipped" in outcomes:
            skipped.append(name)
            if skipped_as == "warned":
                warned.append(name)
        else:
            passed.append(name)

    if not passed and not skipped and not failed:
        if only_target is not None:
            raise ValueError(f"JUnit XML contains no testcase for target {only_target!r}")
        raise ValueError("JUnit XML contains no testcase elements")

    return TestResults(
        passed=tuple(passed),
        warned=tuple(warned),
        failed=tuple(failed),
        skipped=tuple(skipped),
        targets=tuple(targets.values()),
    )

