# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.7.0] - 2026-12-24

### Added

- pytest plugin: `--hil-attest-on-error warn` keeps pytest's own exit status
  when the attestation cannot be written, and prints a warning. The default,
  `fail`, still exits with status 3.
- Example with two firmware images in one test result: a sensor and a collector
  that both build a `zephyr.bin` (`examples/paired-firmware`).

### Changed

- pytest plugin: an attestation file that already exists now stops pytest
  with status 4 before any test runs, unless `--hil-attest-force` or
  `--hil-attest-on-error warn` is given. It used to fail with status 3 after
  the tests.

### Fixed

- pytest plugin: a run that refuses to replace an existing attestation no
  longer overwrites the generated DUT file next to it. With
  `--hil-attest-split-by-target`, it no longer writes only some of the targets.

## [0.6.1] - 2026-12-14

### Added

- GitHub Action: `artifacts` and `evidence` accept glob patterns, including
  `**` (for example `build/**/zephyr.elf`). A path that exists is used as
  written, matches are sorted, and a pattern that matches no file fails the
  step.

### Changed

- Package metadata declares the license as the SPDX expression `MIT`
  (setuptools 77 or newer is needed to build). The license itself is
  unchanged.

## [0.6.0] - 2026-12-14

### Added

- The pytest plugin reads a target recorded on each JUnit testcase (a `target`
  attribute or a `<property name="target">`, with `|` between multi-DUT
  targets) and prefers it over the `target` fixture. This prepares for
  pytest-embedded recording the effective target per testcase
  (espressif/pytest-embedded#454). Attestations from reports without it are
  unchanged.
- Attest a session that ran on several targets, one attestation per target:
  - `hil-attest create --only-target NAME` keeps only the testcases the JUnit
    report records for that target; the DUT file must name the same target.
    The GitHub Action takes it as the `only-target` input.
  - The pytest plugin's `--hil-attest-split-by-target` writes
    `OUTPUT.TARGET.json` for each target. Give artifacts and boards (or DUT
    files) as `TARGET=VALUE`; each test's target is recorded in the JUnit
    report as a `target` property.
  - A testcase without a recorded target, a multi-DUT testcase on different
    targets, or an artifact for a target that did not run is an error, and no
    attestation is written. Single-target runs are unchanged.
  - Works with pytest-xdist: workers record each test's target and the
    controller writes the attestations.

### Documentation

- README "Try it in one minute": a no-hardware walkthrough with the STM32
  sample (create, verify, then a changed firmware file is rejected) and an
  animated terminal SVG.

## [0.5.1] - 2026-12-10

### Fixed

- The pytest plugin recorded `runner: pytest-embedded` in generated DUT
  metadata whenever pytest-embedded was installed, even for runs that never
  used it (for example labgrid tests on a machine that also has
  pytest-embedded). It now says `pytest-embedded` only when its fixtures were
  used.

## [0.5.0] - 2026-12-10

### Added

- `--artifact-root DIR` (`create`, `verify`), `--hil-attest-artifact-root` and
  the action's `artifact-root` input name artifacts by their path under `DIR`,
  so a run that tested several files with the same name (one `zephyr.elf` per
  Twister suite, the same `app.bin` from two builds) can be attested. Without
  it, same-named artifacts are still rejected; the error now suggests the
  option.

- GitHub Action (`uses: jay28panchal/hil-attest@v0`): creates the
  attestation, applies the `verify` release gates (result, board, target,
  named tests, build ID in a log), exports the predicate and, with
  `sign: true`, signs it with `actions/attest` only when the gate passes.
  Runs on Linux, Windows and macOS runners; the Zephyr QEMU example uses it.

- `examples/nrf52-uart/`: `HIL_WDT_CMD` makes the harness wait until the
  previous firmware's watchdog has stopped before resetting the board, so a
  watchdog reset cannot land in the soak test (`HIL_WDT_WAIT_S`, default
  60 s; `wdt.jlink` reads `WDT.RUNSTATUS`). Bench-checked on an nRF52832.

### Changed

- The release workflow now runs only for full version tags (`v1.2.3`), so a
  moving major tag such as `v0` does not start a release.
- The action's description is shorter (under 125 characters) so it fits a
  GitHub Marketplace listing.
- When the action's gate rejects a run, the error points at the `verify`
  reasons above it instead of reading as if the test result were the cause.
- `--require-build-id-in-log` messages name the ELF by the path given, so
  same-named ELFs can be told apart.

### Documentation

- `examples/nrf52-uart/`: the 2026-12-07 mid-soak reset is explained. It was
  the previous firmware's watchdog, which survives flashing on the nRF52, not
  the example's UART error handler; register reads and a 40-run loop are
  recorded, with the bench fix.

## [0.4.0] - 2026-12-08

### Fixed

- pytest plugin: the attestation is now written after every other
  `pytest_sessionfinish` hook. pytest-embedded rewrites the JUnit report in a
  late hook, so with pytest-embedded the recorded JUnit digest never matched
  the final file and `verify --junit` failed.

### Added

- pytest plugin: `--hil-attest-board` (and optional `--hil-attest-target`)
  generate the DUT metadata instead of a `dut.json`. With pytest-embedded the
  target is taken from its `target` fixture or detected chip, and its services
  are recorded (`emulated: true` for QEMU, Wokwi or esp-emu). A DUT file whose
  target differs from the one pytest-embedded used is rejected.

### Documentation

- `examples/zephyr-qemu/`: the firmware prints its GNU build ID (Zephyr's
  `--build-id=none` overridden, note kept in flash) and the CI release gate
  uses `--require-build-id-in-log`.

## [0.3.1] - 2026-12-08

### Changed

- `verify --require-build-id-in-log` now counts only lines of the form
  `build-id: <hex>` at the start of a line, instead of the ID anywhere in the
  log. Host-side text written into the same log, such as `>> build-id: …`, no
  longer satisfies the check.
- A build ID reported in the log that belongs to none of the supplied ELF
  files now fails the check, so a board that boots another image mid-run is
  caught.

### Added

- `verify --build-id-pattern REGEX` for logs whose build ID line has a prefix,
  such as a timestamp; group 1 is the ID.

## [0.3.0] - 2026-12-08

### Added

- `verify --require-build-id-in-log LOG`: reads the GNU build ID from each ELF
  artifact and requires it in a device log that is also given as `--evidence`,
  so a run on a board still holding an older image fails the gate. No new
  dependency.

### Documentation

- `examples/nrf52-uart/`: a recorded build ID run on the nRF52832 board. The
  matching image passes `--require-build-id-in-log`; an older image passes all
  tests and the other gates but is rejected by the build ID check. The
  example's J-Link reset command now passes `-speed`, without which JLinkExe
  waits for input.
- README: a "Who it is for" section (HIL labs outside the build pipeline,
  evidence handed to others).
- `docs/integrations.md`: "Build files to keep" — attest the ELF with the
  flash image and keep the linker `.map` file as evidence.
- `examples/nrf52-uart/`: a physical run on an nRF52832 board (nRF5 SDK UART
  example, pytest over USB-UART, J-Link reset) with the attestation, JUnit
  report and UART log committed. The recorded result is `FAILED`: the board
  restarted during the soak test. Its `conftest.py` keeps the lab host name
  out of the JUnit report.
- `examples/zephyr-qemu/` and `.github/workflows/zephyr-qemu.yml`: Twister
  runs a ztest suite on the emulated `qemu_cortex_m3` board in GitHub Actions;
  the workflow creates the attestation, gates on the result, board and three
  named tests, signs it with `actions/attest` and checks it with
  `gh attestation verify`.

## [0.2.1] - 2026-12-07

### Fixed

- The pytest plugin `omit` test checked a test name hil-attest never produces
  (`test_dut.py::test_wifi`), so it could not fail. It now checks
  `test_dut::test_wifi` against all three lists.

### Documentation

- `docs/conformance.md`: pytest `xfail` is treated as a skipped test in both
  modes, and a non-strict `xpass` is listed as passed
  ([#1](https://github.com/jay28panchal/hil-attest/issues/1)).
- `docs/conformance.md`: a test the runner never collects appears in no list,
  so gate releases on an expected set with `verify --require-passed-test`
  ([in-toto/attestation#639](https://github.com/in-toto/attestation/issues/639)).

## [0.2.0] - 2026-12-04

### Added

- pytest plugin (`pip install "hil-attest[pytest]"`): `--hil-attest-output`,
  `--hil-attest-artifact`, `--hil-attest-dut`, `--hil-attest-evidence`,
  `--hil-attest-run-url` and `--hil-attest-force` write the attestation when the
  session ends.
- `create --skipped-as {warned,omit}` and pytest `--hil-attest-skipped-as`:
  `omit` keeps skipped tests out of `passedTests`, `warnedTests` and
  `failedTests`; the result is still `WARNED`. The default (`warned`) is
  unchanged ([#1](https://github.com/jay28panchal/hil-attest/issues/1)).

### Documentation

- `docs/conformance.md` gains a "Known divergences" section covering skipped
  tests and run outputs in `configuration`
  ([#1](https://github.com/jay28panchal/hil-attest/issues/1),
  [#2](https://github.com/jay28panchal/hil-attest/issues/2)).

## [0.1.0] - 2026-12-02

### Added

- `create`: build an in-toto Statement with a Test Result v0.1 predicate from
  JUnit XML, DUT metadata, firmware artifacts and optional evidence logs.
- `verify`: check the statement profile, result consistency and supplied file
  digests offline.
- Policy gates: `--require-result`, `--require-board`, `--require-target` and
  `--require-passed-test`.
- `export-predicate`: emit the predicate alone for signing tools such as
  GitHub artifact attestations.
- `inspect`: print a compact summary.
- Rejection of raw serial numbers, MAC addresses and IP addresses in DUT
  metadata by default.
- Deterministic output: no timestamps or absolute host paths.
- Examples for nRF52840 (pytest-embedded), STM32 (Ceedling/Unity) and ESP32
  (pytest-embedded), exercised in CI.
- CI on Ubuntu, Windows and macOS for Python 3.10 and 3.13.

[Unreleased]: https://github.com/jay28panchal/hil-attest/compare/v0.7.0...HEAD
[0.7.0]: https://github.com/jay28panchal/hil-attest/compare/v0.6.1...v0.7.0
[0.6.1]: https://github.com/jay28panchal/hil-attest/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/jay28panchal/hil-attest/compare/v0.5.1...v0.6.0
[0.5.1]: https://github.com/jay28panchal/hil-attest/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/jay28panchal/hil-attest/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/jay28panchal/hil-attest/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/jay28panchal/hil-attest/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/jay28panchal/hil-attest/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/jay28panchal/hil-attest/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/jay28panchal/hil-attest/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/jay28panchal/hil-attest/releases/tag/v0.1.0
