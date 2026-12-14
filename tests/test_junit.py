from pathlib import Path
import tempfile
import unittest

from hil_attest.junit import parse_junit


class ParseJunitTests(unittest.TestCase):
    def test_parses_nested_suites_and_outcomes(self) -> None:
        xml = """<?xml version="1.0"?>
<testsuites>
  <testsuite name="suite-a">
    <testcase classname="boot" name="starts"/>
    <testcase classname="radio" name="connects"><skipped/></testcase>
  </testsuite>
  <testsuite name="suite-b">
    <testcase classname="uart" name="echo"><failure>bad data</failure></testcase>
  </testsuite>
</testsuites>
"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "results.xml"
            path.write_text(xml, encoding="utf-8")
            results = parse_junit(path)

        self.assertEqual(results.passed, ("boot::starts",))
        self.assertEqual(results.warned, ("radio::connects",))
        self.assertEqual(results.skipped, ("radio::connects",))
        self.assertEqual(results.failed, ("uart::echo",))
        self.assertEqual(results.result, "FAILED")

    def test_collects_per_testcase_targets(self) -> None:
        xml = """<testsuite>
  <testcase name="a" target="esp32s3"/>
  <testcase name="b" target="ESP32S3|esp32c3"/>
  <testcase name="c"><properties><property name="target" value="esp32c6"/></properties></testcase>
  <testcase name="d" target="auto"/>
  <testcase name="e"/>
</testsuite>"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "results.xml"
            path.write_text(xml, encoding="utf-8")
            results = parse_junit(path)

        self.assertEqual(results.targets, ("esp32s3", "esp32c3", "esp32c6"))
        self.assertEqual(len(results.passed), 5)

    def test_no_targets_recorded(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "results.xml"
            path.write_text('<testsuite><testcase name="a"/></testsuite>', encoding="utf-8")
            self.assertEqual(parse_junit(path).targets, ())

    def _parse(self, xml: str, **kwargs):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "results.xml"
            path.write_text(xml, encoding="utf-8")
            return parse_junit(path, **kwargs)

    def test_only_target_keeps_that_targets_testcases(self) -> None:
        xml = """<testsuite>
  <testcase classname="t" name="boot" target="esp32"/>
  <testcase classname="t" name="boot" target="ESP32C3"><failure>no</failure></testcase>
  <testcase classname="t" name="echo">
    <properties><property name="target" value="esp32c3"/></properties>
  </testcase>
  <testcase classname="t" name="pair" target="esp32|esp32"/>
</testsuite>"""
        esp32 = self._parse(xml, only_target="ESP32")
        self.assertEqual(esp32.passed, ("t::boot", "t::pair"))
        self.assertEqual(esp32.failed, ())
        self.assertEqual(esp32.result, "PASSED")
        self.assertEqual(esp32.targets, ("esp32",))
        c3 = self._parse(xml, only_target="esp32c3")
        self.assertEqual(c3.passed, ("t::echo",))
        self.assertEqual(c3.failed, ("t::boot [2]",))
        self.assertEqual(c3.result, "FAILED")

    def test_only_target_rejects_unsplittable_reports(self) -> None:
        cases = (
            ('<testcase name="a" target="esp32"/><testcase name="b"/>', "esp32",
             "has no recorded target"),
            ('<testcase name="a" target="esp32|esp32c3"/>', "esp32", "ran on several targets"),
            ('<testcase name="a" target="esp32"/>', "nrf52", "no testcase for target 'nrf52'"),
        )
        for body, target, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self._parse(f"<testsuite>{body}</testsuite>", only_target=target)

    def test_omits_skipped_tests_but_still_warns(self) -> None:
        xml = """<testsuite>
  <testcase classname="boot" name="starts"/>
  <testcase classname="radio" name="connects"><skipped/></testcase>
</testsuite>"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "results.xml"
            path.write_text(xml, encoding="utf-8")
            results = parse_junit(path, skipped_as="omit")
            only_skipped = Path(directory) / "skipped.xml"
            only_skipped.write_text(
                '<testsuite><testcase name="x"><skipped/></testcase></testsuite>',
                encoding="utf-8",
            )
            skipped_only = parse_junit(only_skipped, skipped_as="omit")
            with self.assertRaisesRegex(ValueError, "skipped_as"):
                parse_junit(path, skipped_as="passed")

        self.assertEqual(results.passed, ("boot::starts",))
        self.assertEqual(results.warned, ())
        self.assertEqual(results.skipped, ("radio::connects",))
        self.assertEqual(results.result, "WARNED")
        self.assertEqual(skipped_only.result, "WARNED")

    def test_pytest_xfail_counts_as_skipped(self) -> None:
        xml = """<testsuite>
  <testcase classname="test_dut" name="test_ok"/>
  <testcase classname="test_dut" name="test_skip"><skipped type="pytest.skip"/></testcase>
  <testcase classname="test_dut" name="test_xfail"><skipped type="pytest.xfail"/></testcase>
  <testcase classname="test_dut" name="test_xpass"/>
</testsuite>"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "results.xml"
            path.write_text(xml, encoding="utf-8")
            warned = parse_junit(path)
            omitted = parse_junit(path, skipped_as="omit")

        skipped = ("test_dut::test_skip", "test_dut::test_xfail")
        self.assertEqual(warned.skipped, skipped)
        self.assertEqual(warned.warned, skipped)
        self.assertEqual(omitted.warned, ())
        # A non-strict xpass carries no marker in JUnit, so it reads as passed.
        self.assertEqual(warned.passed, ("test_dut::test_ok", "test_dut::test_xpass"))
        self.assertEqual(omitted.passed, warned.passed)
        self.assertEqual(omitted.result, "WARNED")

    def test_rejects_empty_report(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "results.xml"
            path.write_text("<testsuite/>", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "no testcase"):
                parse_junit(path)

    def test_preserves_duplicate_test_names(self) -> None:
        xml = """<testsuite>
  <testcase classname="device" name="boots"/>
  <testcase classname="device" name="boots"/>
</testsuite>"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "results.xml"
            path.write_text(xml, encoding="utf-8")
            results = parse_junit(path)

        self.assertEqual(results.passed, ("device::boots", "device::boots [2]"))


if __name__ == "__main__":
    unittest.main()

