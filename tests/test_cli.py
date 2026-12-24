from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from hil_attest.cli import main


class CliTests(unittest.TestCase):
    def test_paired_firmware_verifies_roles_and_shared_evidence(self) -> None:
        fixture = Path(__file__).resolve().parents[1] / "examples" / "paired-firmware"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pair = root / "images"
            shutil.copytree(fixture, pair)
            sensor = pair / "sensor/zephyr.bin"
            collector = pair / "collector/zephyr.bin"
            events = pair / "events.jsonl"
            inputs = [
                "--artifact-root", str(pair),
                "--artifact", str(sensor), "--artifact", str(collector),
                "--junit", str(pair / "results.xml"), "--dut", str(pair / "dut.json"),
                "--evidence", str(events),
            ]
            statement = root / "pair.json"
            self.assertEqual(main(["create", *inputs, "--output", str(statement)]), 0)
            doc = json.loads(statement.read_text(encoding="utf-8"))
            self.assertEqual([s["name"] for s in doc["subject"]],
                             ["sensor/zephyr.bin", "collector/zephyr.bin"])
            verify = ["verify", str(statement), *inputs, "--require-result", "PASSED",
                      "--require-board", "simulated-pair", "--require-target", "sensor-collector",
                      "--require-passed-test", "synthetic::retry_after_lost_response"]
            self.assertEqual(main(verify), 0)
            original = sensor.read_bytes(), collector.read_bytes()
            sensor.write_bytes(original[1])
            collector.write_bytes(original[0])
            with redirect_stderr(io.StringIO()) as err:
                self.assertEqual(main(verify), 1)
            self.assertEqual(err.getvalue().count("artifact digest mismatch"), 2)
            sensor.write_bytes(original[0])
            collector.write_bytes(original[1])
            events.write_text("{}\n", encoding="utf-8")
            with redirect_stderr(io.StringIO()) as err:
                self.assertEqual(main(verify), 1)
            self.assertIn(f"configuration digest mismatch: {events}", err.getvalue())

    def test_create_verify_and_inspect(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifact = root / "firmware.bin"
            junit = root / "results.xml"
            dut = root / "dut.json"
            output = root / "attestation.json"

            artifact.write_bytes(b"firmware")
            junit.write_text(
                '<testsuite><testcase name="boots"/></testsuite>',
                encoding="utf-8",
            )
            dut.write_text(
                json.dumps({"board": "qemu-test", "target": "cortex-m"}),
                encoding="utf-8",
            )

            self.assertEqual(
                main(
                    [
                        "create",
                        "--artifact",
                        str(artifact),
                        "--junit",
                        str(junit),
                        "--dut",
                        str(dut),
                        "--output",
                        str(output),
                    ]
                ),
                0,
            )
            self.assertTrue(output.is_file())
            self.assertEqual(
                main(
                    [
                        "verify",
                        str(output),
                        "--artifact",
                        str(artifact),
                        "--junit",
                        str(junit),
                        "--dut",
                        str(dut),
                        "--require-result",
                        "PASSED",
                        "--require-board",
                        "qemu-test",
                        "--require-target",
                        "cortex-m",
                        "--require-passed-test",
                        "boots",
                    ]
                ),
                0,
            )
            predicate_output = root / "predicate.json"
            self.assertEqual(
                main(
                    [
                        "export-predicate",
                        str(output),
                        "--output",
                        str(predicate_output),
                    ]
                ),
                0,
            )
            statement = json.loads(output.read_text(encoding="utf-8"))
            predicate = json.loads(predicate_output.read_text(encoding="utf-8"))
            self.assertEqual(predicate, statement["predicate"])
            self.assertNotIn("_type", predicate)
            self.assertEqual(main(["inspect", str(output)]), 0)

    def test_create_with_skipped_as_omit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifact = root / "firmware.bin"
            junit = root / "results.xml"
            dut = root / "dut.json"
            output = root / "attestation.json"
            artifact.write_bytes(b"firmware")
            junit.write_text(
                '<testsuite><testcase name="boots"/>'
                '<testcase name="wifi"><skipped/></testcase></testsuite>',
                encoding="utf-8",
            )
            dut.write_text(
                json.dumps({"board": "qemu-test", "target": "cortex-m"}),
                encoding="utf-8",
            )
            args = ["create", "--artifact", str(artifact), "--junit", str(junit),
                    "--dut", str(dut), "--output", str(output), "--skipped-as", "omit"]
            self.assertEqual(main(args), 0)
            predicate = json.loads(output.read_text(encoding="utf-8"))["predicate"]
            self.assertEqual(predicate["result"], "WARNED")
            self.assertEqual(predicate["warnedTests"], [])
            self.assertEqual(
                main(["verify", str(output), "--require-passed-test", "wifi"]), 1
            )

    def test_inspect_handles_malformed_untrusted_fields(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            attestation = Path(directory) / "malformed.json"
            attestation.write_text(
                json.dumps(
                    {
                        "subject": [{"name": "firmware.bin", "digest": None}],
                        "predicate": {"passedTests": "not-a-list"},
                    }
                ),
                encoding="utf-8",
            )

            self.assertEqual(main(["inspect", str(attestation)]), 0)



    def test_artifact_root(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            images = []
            for suite in ("gpio", "uart"):
                image = root / "out" / suite / "zephyr.elf"
                image.parent.mkdir(parents=True)
                image.write_bytes(suite.encode())
                images.append(str(image))
            junit = root / "results.xml"
            junit.write_text('<testsuite><testcase name="boots"/></testsuite>', encoding="utf-8")
            dut = root / "dut.json"
            dut.write_text(json.dumps({"board": "b", "target": "t"}), encoding="utf-8")
            output = root / "attestation.json"
            files = [arg for image in images for arg in ("--artifact", image)]
            files += ["--junit", str(junit), "--dut", str(dut)]
            with self.assertRaises(SystemExit) as raised, redirect_stderr(io.StringIO()) as err:
                main(["create", *files, "--output", str(output)])
            self.assertEqual(raised.exception.code, 2)
            self.assertIn("pass --artifact-root", err.getvalue())
            rooted = [*files, "--artifact-root", str(root / "out")]
            self.assertEqual(main(["create", *rooted, "--output", str(output)]), 0)
            subjects = json.loads(output.read_text(encoding="utf-8"))["subject"]
            self.assertEqual(
                [subject["name"] for subject in subjects],
                ["gpio/zephyr.elf", "uart/zephyr.elf"],
            )
            self.assertEqual(main(["verify", str(output), *rooted]), 0)

    def test_only_target(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            junit = root / "results.xml"
            junit.write_text(
                '<testsuite><testcase name="boot" target="esp32"/>'
                '<testcase name="boot" target="esp32c3"><failure/></testcase></testsuite>',
                encoding="utf-8",
            )
            image = root / "c3.bin"
            image.write_bytes(b"c3")
            dut = root / "dut.json"
            dut.write_text(json.dumps({"board": "devkitm", "target": "esp32c3"}), encoding="utf-8")
            output = root / "c3.json"
            args = ["create", "--artifact", str(image), "--junit", str(junit), "--dut", str(dut),
                    "--output", str(output)]
            self.assertEqual(main([*args, "--only-target", "esp32c3"]), 0)
            predicate = json.loads(output.read_text(encoding="utf-8"))["predicate"]
            self.assertEqual(predicate["failedTests"], ["boot [2]"])
            self.assertEqual(predicate["passedTests"], [])
            self.assertEqual(main(["verify", str(output), "--junit", str(junit),
                                   "--require-target", "esp32c3"]), 0)
            with self.assertRaises(SystemExit) as raised, redirect_stderr(io.StringIO()) as err:
                main([*args, "--only-target", "esp32", "--force"])
            self.assertEqual(raised.exception.code, 2)
            self.assertIn("DUT metadata says target 'esp32c3'", err.getvalue())


if __name__ == "__main__":
    unittest.main()
