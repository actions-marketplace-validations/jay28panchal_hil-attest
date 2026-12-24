import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from hil_attest.attestation import read_statement, verify_statement

try:
    import pytest  # noqa: F401
except ImportError:  # pragma: no cover
    pytest = None

SRC = Path(__file__).resolve().parents[1] / "src"

TESTS = """
import pytest

def test_boot():
    assert True

def test_echo():
    assert True

@pytest.mark.skip(reason="no access point")
def test_wifi():
    pass
"""


@unittest.skipIf(pytest is None, "pytest is not installed")
class PytestPluginTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "test_dut.py").write_text(TESTS, encoding="utf-8")
        (self.root / "firmware.bin").write_bytes(b"firmware")
        (self.root / "uart.log").write_text("READY\n", encoding="utf-8")
        (self.root / "dut.json").write_text(
            json.dumps({"board": "nucleo_f446re", "target": "STM32F446RE"}),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _pytest(self, *args: str) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        return subprocess.run(
            [sys.executable, "-m", "pytest", "-p", "hil_attest.pytest_plugin",
             "-p", "no:cacheprovider", *args],
            cwd=self.root,
            env=env,
            capture_output=True,
            text=True,
        )

    def _common(self) -> list[str]:
        return [
            "--hil-attest-output", "out/attestation.json",
            "--hil-attest-artifact", "firmware.bin",
            "--hil-attest-dut", "dut.json",
            "--hil-attest-evidence", "uart.log",
        ]

    def test_writes_attestation_and_default_junit(self) -> None:
        run = self._pytest(*self._common())
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("hil-attest: wrote", run.stdout)
        junit = self.root / "out" / "attestation.junit.xml"
        self.assertTrue(junit.exists())
        statement = read_statement(self.root / "out" / "attestation.json")
        self.assertEqual(statement["predicate"]["result"], "WARNED")
        issues = verify_statement(
            statement,
            artifacts=[self.root / "firmware.bin"],
            junit=junit,
            dut=self.root / "dut.json",
            evidence=[self.root / "uart.log"],
        )
        self.assertEqual(issues, [])

    def test_uses_explicit_junitxml(self) -> None:
        run = self._pytest(*self._common(), "--junitxml", "reports/results.xml")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertTrue((self.root / "reports" / "results.xml").exists())
        self.assertFalse((self.root / "out" / "attestation.junit.xml").exists())

    def test_skipped_as_omit(self) -> None:
        run = self._pytest(*self._common(), "--hil-attest-skipped-as", "omit")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        predicate = read_statement(self.root / "out" / "attestation.json")["predicate"]
        self.assertEqual(predicate["result"], "WARNED")
        self.assertEqual(predicate["warnedTests"], [])
        for key in ("passedTests", "warnedTests", "failedTests"):
            self.assertNotIn("test_dut::test_wifi", predicate.get(key, []))
        self.assertIn("test_dut::test_boot", predicate["passedTests"])

    def test_failed_test_yields_failed_result(self) -> None:
        (self.root / "test_fail.py").write_text("def test_bad():\n    assert False\n", encoding="utf-8")
        run = self._pytest(*self._common())
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        statement = read_statement(self.root / "out" / "attestation.json")
        self.assertEqual(statement["predicate"]["result"], "FAILED")

    def test_artifact_root(self) -> None:
        for version in ("v1", "v2"):
            (self.root / "build" / version).mkdir(parents=True)
            (self.root / "build" / version / "app.bin").write_bytes(version.encode())
        run = self._pytest(
            "--hil-attest-output", "out/attestation.json",
            "--hil-attest-artifact", "build/v1/app.bin",
            "--hil-attest-artifact", "build/v2/app.bin",
            "--hil-attest-artifact-root", "build",
            "--hil-attest-dut", "dut.json",
        )
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        statement = read_statement(self.root / "out" / "attestation.json")
        self.assertEqual(
            [subject["name"] for subject in statement["subject"]],
            ["v1/app.bin", "v2/app.bin"],
        )

    def test_missing_dut_is_usage_error(self) -> None:
        run = self._pytest("--hil-attest-output", "a.json", "--hil-attest-artifact", "firmware.bin")
        self.assertEqual(run.returncode, 4, run.stdout + run.stderr)
        self.assertIn("--hil-attest-dut", run.stderr)

    def _mark_test_run(self) -> Path:
        # The marker file shows whether the session got as far as running tests.
        (self.root / "test_marker.py").write_text(
            "from pathlib import Path\n\ndef test_marker():\n    Path('ran').touch()\n",
            encoding="utf-8",
        )
        return self.root / "ran"

    def test_existing_output_stops_before_tests(self) -> None:
        ran = self._mark_test_run()
        self.assertEqual(self._pytest(*self._common()).returncode, 0)
        output = self.root / "out" / "attestation.json"
        before = output.read_bytes()
        ran.unlink()
        run = self._pytest(*self._common())
        self.assertEqual(run.returncode, 4, run.stdout + run.stderr)
        self.assertIn("output already exists", run.stderr)
        self.assertIn("--hil-attest-force", run.stderr)
        self.assertFalse(ran.exists())
        self.assertEqual(output.read_bytes(), before)
        self.assertEqual(self._pytest(*self._common(), "--hil-attest-force").returncode, 0)
        self.assertTrue(ran.exists())

    def test_existing_output_with_warn_keeps_test_result(self) -> None:
        ran = self._mark_test_run()
        args = [*self._common(), "--hil-attest-board", "generated-board",
                "--hil-attest-on-error", "warn"]
        args.remove("--hil-attest-dut")
        args.remove("dut.json")
        args += ["--hil-attest-target", "stm32"]
        self.assertEqual(self._pytest(*args).returncode, 0)
        output = self.root / "out" / "attestation.json"
        dut = self.root / "out" / "attestation.dut.json"
        before = output.read_bytes(), dut.read_bytes()
        ran.unlink()
        args[args.index("generated-board")] = "other-board"
        run = self._pytest(*args)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertTrue(ran.exists())
        # Reported once before the tests and once in the summary.
        self.assertEqual(run.stdout.count("output already exists"), 2, run.stdout)
        self.assertIn("WARNING: no attestation written", run.stdout)
        self.assertEqual((output.read_bytes(), dut.read_bytes()), before)

    def test_on_error_controls_exit_status(self) -> None:
        args = self._common()
        args[args.index("uart.log")] = "missing.log"
        run = self._pytest(*args)
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        self.assertIn("FAILED to write attestation", run.stdout)
        run = self._pytest(*args, "--hil-attest-on-error", "fail")
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        run = self._pytest(*args, "--hil-attest-on-error", "warn")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("WARNING: no attestation written", run.stdout)
        self.assertFalse((self.root / "out" / "attestation.json").exists())
        # A failing test still fails the session.
        (self.root / "test_fail.py").write_text("def test_bad():\n    assert False\n", encoding="utf-8")
        run = self._pytest(*args, "--hil-attest-on-error", "warn")
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)

    def test_junit_rewritten_by_another_plugin_is_hashed_after(self) -> None:
        # pytest-embedded rewrites the JUnit report in a trylast pytest_sessionfinish.
        (self.root / "conftest.py").write_text(
            "import pytest\n\n"
            "class Rewriter:\n"
            "    @pytest.hookimpl(trylast=True)\n"
            "    def pytest_sessionfinish(self, session):\n"
            "        path = session.config.option.xmlpath\n"
            "        with open(path, 'a', encoding='utf-8') as stream:\n"
            "            stream.write('<!-- rewritten -->\\n')\n\n"
            "def pytest_configure(config):\n"
            "    config.pluginmanager.register(Rewriter())\n",
            encoding="utf-8",
        )
        run = self._pytest(*self._common())
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("hil-attest: wrote", run.stdout)
        junit = self.root / "out" / "attestation.junit.xml"
        self.assertIn("rewritten", junit.read_text(encoding="utf-8"))
        issues = verify_statement(
            read_statement(self.root / "out" / "attestation.json"),
            junit=junit,
        )
        self.assertEqual(issues, [])

    def test_disabled_without_output_option(self) -> None:
        run = self._pytest()
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertNotIn("hil-attest", run.stdout)


EMBEDDED_CONFTEST = """
import types
import pytest

@pytest.fixture
def embedded_services():
    return {services!r}

@pytest.fixture
def target():
    return {target!r}

@pytest.fixture
def dut(target, embedded_services):
    return types.SimpleNamespace(target={detected!r})
"""

EMBEDDED_TESTS = """
def test_boot(dut):
    assert dut is not None
"""


@unittest.skipIf(pytest is None, "pytest is not installed")
class PytestEmbeddedMetadataTests(unittest.TestCase):
    """Fixtures named like pytest-embedded's stand in for the real plugin."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "test_embedded.py").write_text(EMBEDDED_TESTS, encoding="utf-8")
        (self.root / "firmware.bin").write_bytes(b"firmware")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _conftest(self, services="esp,idf", target="esp32s3", detected=None) -> None:
        (self.root / "conftest.py").write_text(
            EMBEDDED_CONFTEST.format(services=services, target=target, detected=detected),
            encoding="utf-8",
        )

    def _pytest(self, *args: str) -> subprocess.CompletedProcess:
        return PytestPluginTests._pytest(self, "--hil-attest-output", "out/a.json",
                                         "--hil-attest-artifact", "firmware.bin", *args)

    def _dut(self) -> dict:
        return json.loads((self.root / "out" / "a.dut.json").read_text(encoding="utf-8"))

    def _report_targets(self, value: str) -> None:
        # Stands in for pytest-embedded#454: the effective target recorded on each testcase.
        with (self.root / "conftest.py").open("a", encoding="utf-8") as stream:
            stream.write(
                "\n@pytest.fixture(autouse=True)\n"
                "def _record_target(record_xml_attribute):\n"
                f"    record_xml_attribute('target', {value!r})\n"
            )

    def test_reported_target_preferred_over_fixture(self) -> None:
        self._conftest(target="auto", detected=None)
        self._report_targets("esp32c3")
        run = self._pytest("--hil-attest-board", "devkitc", "-o", "junit_family=xunit1")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(self._dut()["target"], "esp32c3")

    def test_reported_target_wins_over_fixture_value(self) -> None:
        self._conftest(target="esp32s3")
        self._report_targets("esp32c3")
        run = self._pytest("--hil-attest-board", "devkitc", "-o", "junit_family=xunit1")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(self._dut()["target"], "esp32c3")

    def test_reported_multi_dut_targets_fail(self) -> None:
        self._conftest(target="esp32|esp32c3")
        self._report_targets("esp32|esp32c3")
        run = self._pytest("--hil-attest-board", "devkitc", "-o", "junit_family=xunit1")
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("several targets (esp32, esp32c3)", run.stdout)

    def test_reported_target_checked_against_dut_file(self) -> None:
        self._conftest(target="auto")
        self._report_targets("esp32c3")
        (self.root / "dut.json").write_text(
            json.dumps({"board": "devkitc", "target": "esp32s3"}), encoding="utf-8"
        )
        run = self._pytest("--hil-attest-dut", "dut.json", "-o", "junit_family=xunit1")
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("pytest-embedded used 'esp32c3'", run.stdout)

    def test_installed_but_unused_pytest_embedded_is_plain_pytest(self) -> None:
        (self.root / "conftest.py").write_text(
            "class Stub:\n    pass\n\n"
            "def pytest_addhooks(pluginmanager):\n"
            "    pluginmanager.register(Stub(), 'pytest_embedded')\n",
            encoding="utf-8",
        )
        (self.root / "test_embedded.py").write_text("def test_ok():\n    pass\n", encoding="utf-8")
        run = self._pytest("--hil-attest-board", "b", "--hil-attest-target", "esp32s3")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(self._dut(), {"board": "b", "target": "esp32s3", "runner": "pytest"})

    def test_generates_dut_metadata_from_fixtures(self) -> None:
        self._conftest()
        run = self._pytest("--hil-attest-board", "esp32-s3-devkitc")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(
            self._dut(),
            {"board": "esp32-s3-devkitc", "target": "esp32s3",
             "runner": "pytest-embedded", "services": ["esp", "idf"]},
        )
        statement = read_statement(self.root / "out" / "a.json")
        issues = verify_statement(
            statement,
            artifacts=[self.root / "firmware.bin"],
            junit=self.root / "out" / "a.junit.xml",
            dut=self.root / "out" / "a.dut.json",
        )
        self.assertEqual(issues, [])

    def test_auto_target_uses_detected_chip(self) -> None:
        self._conftest(target="auto", detected="esp32c6")
        run = self._pytest("--hil-attest-board", "devkit")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(self._dut()["target"], "esp32c6")

    def test_emulated_service_is_marked(self) -> None:
        self._conftest(services="idf,qemu", target="esp32")
        run = self._pytest("--hil-attest-board", "qemu-esp32")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIs(self._dut()["emulated"], True)

    def test_dut_file_target_mismatch_fails(self) -> None:
        self._conftest(target="esp32s3")
        (self.root / "dut.json").write_text(
            json.dumps({"board": "devkitc", "target": "ESP32"}), encoding="utf-8"
        )
        run = self._pytest("--hil-attest-dut", "dut.json")
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        self.assertIn("pytest-embedded used 'esp32s3'", run.stdout)
        (self.root / "dut.json").write_text(
            json.dumps({"board": "devkitc", "target": "ESP32-S3".replace("-", "")}),
            encoding="utf-8",
        )
        self.assertEqual(self._pytest("--hil-attest-dut", "dut.json").returncode, 0)

    def test_target_option_conflict_and_missing_target(self) -> None:
        self._conftest(target="esp32s3")
        run = self._pytest("--hil-attest-board", "b", "--hil-attest-target", "esp32")
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        self.assertIn("--hil-attest-target is 'esp32'", run.stdout)
        (self.root / "conftest.py").unlink()
        (self.root / "test_embedded.py").write_text("def test_ok():\n    pass\n", encoding="utf-8")
        run = self._pytest("--hil-attest-board", "b", "--hil-attest-force")
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        self.assertIn("no target", run.stdout)
        run = self._pytest("--hil-attest-board", "b", "--hil-attest-target", "nRF52832_xxAA",
                           "--hil-attest-force")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(self._dut(), {"board": "b", "target": "nRF52832_xxAA", "runner": "pytest"})



SPLIT_CONFTEST = """
import types
import pytest

@pytest.fixture
def target(request):
    return getattr(request, "param", "esp32")

@pytest.fixture
def dut(target):
    return types.SimpleNamespace(target=target)
"""

SPLIT_TESTS = """
import pytest

@pytest.mark.parametrize("target", ["esp32", "esp32c3"], indirect=True)
def test_boot(dut, target):
    assert target != "esp32c3"
"""

HOST_ONLY_TEST = """
def test_host_only():
    pass
"""


@unittest.skipIf(pytest is None, "pytest is not installed")
class SplitByTargetTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "conftest.py").write_text(SPLIT_CONFTEST, encoding="utf-8")
        (self.root / "test_split.py").write_text(SPLIT_TESTS, encoding="utf-8")
        for name in ("esp32.bin", "esp32c3.bin"):
            (self.root / name).write_bytes(name.encode())

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _pytest(self, *args: str) -> subprocess.CompletedProcess:
        return PytestPluginTests._pytest(
            self, "--hil-attest-output", "out/a.json", "--hil-attest-split-by-target", *args
        )

    def _full(self) -> list[str]:
        return [
            "--hil-attest-artifact", "esp32=esp32.bin",
            "--hil-attest-artifact", "esp32c3=esp32c3.bin",
            "--hil-attest-board", "esp32=devkitc",
            "--hil-attest-board", "esp32c3=devkitm",
        ]

    def test_writes_one_attestation_per_target(self) -> None:
        for family in ("xunit1", "xunit2"):
            with self.subTest(junit_family=family):
                run = self._pytest(*self._full(), "--hil-attest-force", "-o", f"junit_family={family}")
                self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
                self.assertIn("a.esp32.json (PASSED), a.esp32c3.json (FAILED)", run.stdout)
                out = self.root / "out"
                self.assertFalse((out / "a.json").exists())
                for target, board, result in (("esp32", "devkitc", "PASSED"),
                                              ("esp32c3", "devkitm", "FAILED")):
                    statement = read_statement(out / f"a.{target}.json")
                    self.assertEqual(statement["predicate"]["result"], result)
                    self.assertEqual([s["name"] for s in statement["subject"]], [f"{target}.bin"])
                    dut = json.loads((out / f"a.{target}.dut.json").read_text(encoding="utf-8"))
                    self.assertEqual(dut, {"board": board, "target": target,
                                           "runner": "pytest-embedded"})
                    issues = verify_statement(
                        statement,
                        artifacts=[self.root / f"{target}.bin"],
                        junit=out / "a.junit.xml",
                        dut=out / f"a.{target}.dut.json",
                    )
                    self.assertEqual(issues, [])

    def test_target_from_fixture_when_dut_has_none(self) -> None:
        # A plain pytest-embedded Dut has no target attribute; the target fixture names the chip.
        (self.root / "conftest.py").write_text(
            SPLIT_CONFTEST.replace("types.SimpleNamespace(target=target)",
                                   "types.SimpleNamespace(serial=None)"),
            encoding="utf-8",
        )
        run = self._pytest(*self._full())
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("a.esp32.json (PASSED), a.esp32c3.json (FAILED)", run.stdout)

    @unittest.skipIf(importlib.util.find_spec("xdist") is None, "pytest-xdist is not installed")
    def test_xdist_workers_record_targets(self) -> None:
        run = self._pytest(*self._full(), "-p", "xdist.plugin", "-n", "2")
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("a.esp32.json (PASSED), a.esp32c3.json (FAILED)", run.stdout)

    def test_missing_or_extra_artifacts_write_nothing(self) -> None:
        run = self._pytest("--hil-attest-artifact", "esp32=esp32.bin",
                           "--hil-attest-board", "esp32=devkitc",
                           "--hil-attest-board", "esp32c3=devkitm")
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        self.assertIn("no --hil-attest-artifact esp32c3=PATH", run.stdout)
        self.assertFalse((self.root / "out" / "a.esp32.json").exists())
        run = self._pytest(*self._full(), "--hil-attest-artifact", "nrf52=esp32.bin")
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        self.assertIn("given for target 'nrf52', but no test ran on it", run.stdout)

    def test_existing_split_output(self) -> None:
        out = self.root / "out"
        out.mkdir()
        (out / "a.esp32c3.json").write_text("old", encoding="utf-8")
        run = self._pytest(*self._full())
        self.assertEqual(run.returncode, 4, run.stdout + run.stderr)
        self.assertIn("a.esp32c3.json", run.stderr)
        self.assertEqual([p.name for p in out.iterdir()], ["a.esp32c3.json"])
        # With warn the tests run (one fails), and no target is written on its own.
        run = self._pytest(*self._full(), "--hil-attest-on-error", "warn")
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("WARNING: no attestation written", run.stdout)
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["a.esp32c3.json", "a.junit.xml"])
        self.assertEqual((out / "a.esp32c3.json").read_text(encoding="utf-8"), "old")

    def test_split_on_error_warn(self) -> None:
        run = self._pytest(*self._full(), "--hil-attest-artifact", "nrf52=esp32.bin",
                           "--hil-attest-on-error", "warn")
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("given for target 'nrf52', but no test ran on it", run.stdout)

    def test_untagged_test_and_option_errors(self) -> None:
        (self.root / "test_split.py").write_text(SPLIT_TESTS + HOST_ONLY_TEST, encoding="utf-8")
        run = self._pytest(*self._full())
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        self.assertIn("'test_split::test_host_only' has no recorded target", run.stdout)
        (self.root / "test_split.py").write_text(
            SPLIT_TESTS + '\n@pytest.mark.parametrize("target", ["esp32|esp32c3"], indirect=True)\n'
            "def test_pair(dut):\n    pass\n",
            encoding="utf-8",
        )
        (self.root / "conftest.py").write_text(
            SPLIT_CONFTEST.replace("types.SimpleNamespace(target=target)",
                                   "types.SimpleNamespace(serial=None)"),
            encoding="utf-8",
        )
        run = self._pytest(*self._full())
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        self.assertIn("ran on several targets (esp32, esp32c3)", run.stdout)
        self.assertEqual(sorted(p.name for p in (self.root / "out").iterdir()), ["a.junit.xml"])
        run = self._pytest("--hil-attest-artifact", "esp32.bin", "--hil-attest-board", "esp32=b")
        self.assertEqual(run.returncode, 4, run.stdout + run.stderr)
        self.assertIn("must be TARGET=VALUE", run.stderr)
        run = PytestPluginTests._pytest(
            self, "--hil-attest-output", "out/a.json", "--hil-attest-artifact", "esp32.bin",
            "--hil-attest-board", "a", "--hil-attest-board", "b",
        )
        self.assertEqual(run.returncode, 4, run.stdout + run.stderr)
        self.assertIn("or pass --hil-attest-split-by-target", run.stderr)

    def test_several_targets_without_split_suggests_it(self) -> None:
        run = PytestPluginTests._pytest(
            self, "--hil-attest-output", "out/a.json", "--hil-attest-artifact", "esp32.bin",
            "--hil-attest-board", "devkitc",
        )
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        self.assertIn("pass --hil-attest-split-by-target", run.stdout)

if __name__ == "__main__":
    unittest.main()
