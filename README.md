# hil-attest

[![PyPI](https://img.shields.io/pypi/v/hil-attest)](https://pypi.org/project/hil-attest/) [![GitHub Marketplace](https://img.shields.io/badge/Marketplace-hil--attest-blue?logo=github)](https://github.com/marketplace/actions/hil-attest) [![CI](https://github.com/jay28panchal/hil-attest/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/jay28panchal/hil-attest/actions/workflows/ci.yml) [![Zephyr QEMU](https://github.com/jay28panchal/hil-attest/actions/workflows/zephyr-qemu.yml/badge.svg?branch=main)](https://github.com/jay28panchal/hil-attest/actions/workflows/zephyr-qemu.yml)

Create reproducible, vendor-neutral evidence that a specific firmware artifact
was exercised by a specific hardware-in-the-loop test run.

hil-attest converts JUnit XML, privacy-safe device-under-test metadata, firmware
artifacts, and optional UART/RTT logs into an
[in-toto Test Result](https://github.com/in-toto/attestation/blob/main/spec/predicates/test-result.md)
statement. It also validates the statement and recomputes firmware digests
offline.

## Try it in one minute

No hardware needed: the repository has sample STM32 test output.

![hil-attest creates an attestation, verifies it, then rejects a changed firmware file](docs/img/quickstart.svg)

~~~console
git clone https://github.com/jay28panchal/hil-attest && cd hil-attest
python -m pip install hil-attest
cp examples/stm32/firmware.bin firmware.bin
hil-attest create --artifact firmware.bin --junit examples/stm32/results.xml \
  --dut examples/stm32/dut.json --evidence examples/stm32/uart.log \
  --output attestation.json
hil-attest verify attestation.json --artifact firmware.bin \
  --require-result PASSED --require-target STM32F446RE      # valid attestation
echo patched >> firmware.bin
hil-attest verify attestation.json --artifact firmware.bin  # artifact digest mismatch
~~~

The attestation records the firmware hash, the JUnit result, the board and the
log. `verify` rejects a changed firmware file, and changed results or logs when
you pass them with `--junit` and `--evidence`.

Testing a sensor and collector together? Try the
[two-image example](docs/integrations.md#two-firmware-images-in-one-test)
to keep both firmware hashes and their roles in the same test result.

## Why this exists

Build provenance answers “where did this binary come from?” Hardware test
frameworks answer “did this test pass?” Embedded release workflows also need a
portable answer to “was this exact binary tested on the intended physical
target, and which evidence belongs to that run?”

hil-attest is the bridge. It does not replace pytest-embedded, Zephyr Twister,
labgrid, or GitHub artifact attestations.

## Who it is for

- HIL labs and test benches that run outside the CI pipeline that built the
  firmware, so the build and the test result end up in different systems.
- Teams that hand test evidence to someone else: a customer, an auditor, a
  certification body, or a release manager in another group.

If one CI pipeline builds the firmware, runs the hardware tests and gates the
release, its own logs already link the two, and you may not need hil-attest.

## Status

Version 0.6 is an alpha-quality deterministic statement generator and verifier.
It does not prove the identity of the machine or operator until its output is
signed by a trusted system. [examples/zephyr-qemu/](examples/zephyr-qemu/)
shows signing in GitHub Actions with `actions/attest`.

## Requirements

- Python 3.10 or newer
- Ubuntu 24.04 LTS+, Windows 11 25H2+, or macOS 15+
- JUnit XML from any test harness

The core has no runtime dependencies. See
[docs/platform-support.md](docs/platform-support.md) for hardware, lifecycle,
and CI details.

## Install

~~~console
pipx install hil-attest
~~~

Or `python -m pip install hil-attest` inside a virtual environment.

## Install for development

~~~console
python -m venv .venv
.venv/bin/python -m pip install -e .
~~~

On Windows, use .venv\Scripts\python.exe.

## Create an attestation

Prepare a small DUT metadata file:

~~~json
{
  "board": "nrf52840dk_nrf52840",
  "target": "nRF52840",
  "transport": "J-Link RTT",
  "runner": "pytest-embedded",
  "device_id_hash": "sha256:replace-with-a-one-way-hash"
}
~~~

Then bind the test evidence to the firmware:

~~~console
hil-attest create \
  --artifact build/zephyr/zephyr.hex \
  --artifact build/zephyr/zephyr.elf \
  --junit build/test-results.xml \
  --dut dut.json \
  --evidence build/uart.log \
  --output build/hil-attestation.json
~~~

Attest the ELF next to the flash image and keep the linker `.map` file as
evidence, so crashes can be traced later (see
[build files to keep](docs/integrations.md#build-files-to-keep)).

Artifacts are named by their file name. When several share a name, such as one
`zephyr.elf` per Twister test or the same `app.bin` from two builds, add
`--artifact-root DIR` to name each by its path under `DIR`
(`gpio/zephyr/zephyr.elf`); pass the same option to `verify`.

Raw serial numbers, MAC addresses, IP addresses, and similar identifiers are
rejected by default. Store one-way hashes when correlation is necessary.

## pytest plugin

Installing hil-attest with pytest adds options that write the attestation when
the test session ends, with no separate step:

~~~console
pip install "hil-attest[pytest]"   # into the same environment as pytest
pytest --hil-attest-output build/hil-attestation.json \
  --hil-attest-artifact build/zephyr/zephyr.hex \
  --hil-attest-dut dut.json \
  --hil-attest-evidence build/uart.log
~~~

The plugin uses the `--junitxml` report when given, otherwise it writes one
next to the attestation (`build/hil-attestation.junit.xml`). It works with
pytest-embedded, labgrid and plain pytest. Repeat `--hil-attest-artifact` and
`--hil-attest-evidence` for several files; `--hil-attest-run-url` records a CI
link and `--hil-attest-force` replaces an existing file.
`--hil-attest-artifact-root DIR` names artifacts by their path under `DIR` when
several share a file name.
Instead of a DUT file, `--hil-attest-board NAME` generates the metadata next to
the attestation (`build/hil-attestation.dut.json`). With pytest-embedded the
target chip comes from the target recorded on each JUnit testcase when the
report has one, otherwise from its `target` fixture (or the chip it detected),
and its
services are recorded, with emulators such as QEMU marked `emulated`; without
it, pass `--hil-attest-target`. If a DUT file names a different target than
pytest-embedded used, the attestation is not written.
A session that ran on several targets (for example a parametrized `target`)
needs `--hil-attest-split-by-target`: it writes one attestation per target,
each with only that target's testcases and artifacts (see
[several targets in one session](docs/integrations.md#several-targets-in-one-session)).
`--hil-attest-skipped-as omit` keeps skipped tests out of every test list (see
[skipped tests](docs/conformance.md#skipped-tests)).

If the attestation file already exists and `--hil-attest-force` is not given,
pytest stops with status 4 before running any test. If writing fails after the
tests, pytest exits with status 3, even when every test passed. To keep
pytest's own exit status in both cases, pass `--hil-attest-on-error warn`: the
tests run and the summary says that no attestation was written. An existing
file is left as it was and describes the earlier run, so do not publish it as
the result of this one. Wrong or missing plugin options still stop pytest with
status 4.

## GitHub Action

In GitHub Actions, one step creates the attestation, applies the release gate
and, if the gate passes, signs it with `actions/attest`:

~~~yaml
permissions:
  contents: read
  id-token: write      # only for sign: true
  attestations: write  # only for sign: true

steps:
  # ... build, flash and run the hardware tests ...
  - uses: jay28panchal/hil-attest@v0
    with:
      artifacts: |
        build/zephyr/zephyr.hex
        build/zephyr/zephyr.elf
      junit: build/test-results.xml
      dut: dut.json
      evidence: build/uart.log
      require-result: PASSED
      require-board: nrf52840dk_nrf52840
      require-build-id-in-log: build/uart.log
      sign: true
~~~

The action installs hil-attest into its own virtual environment (Python 3.10+
on the runner, Linux, Windows or macOS) and records the workflow run URL.
`artifacts` and `evidence` take glob patterns such as `build/**/zephyr.elf`;
a pattern that matches no file fails the step. A
failed gate fails the step and nothing is signed. Outputs: `result`,
`attestation`, `predicate`, `attestation-url`. All inputs are listed in
[action.yml](action.yml); pin a release tag or commit SHA in release workflows.
[examples/zephyr-qemu/](examples/zephyr-qemu/) uses it.

## Verify

~~~console
hil-attest verify build/hil-attestation.json \
  --artifact build/zephyr/zephyr.hex \
  --artifact build/zephyr/zephyr.elf \
  --junit build/test-results.xml \
  --dut dut.json \
  --evidence build/uart.log \
  --require-result PASSED \
  --require-board nrf52840dk_nrf52840 \
  --require-target nRF52840 \
  --require-passed-test boot::banner
hil-attest inspect build/hil-attestation.json
~~~

Verification checks the in-toto/Test Result field profile, result consistency,
embedded metadata integrity, and supplied firmware, JUnit, DUT, and evidence
files. Optional per-test lists may be omitted as allowed by Test Result v0.1.
Policy flags can gate on the overall result, embedded board/target, and named
passing tests. If the firmware prints a `build-id: <hex>` line at boot,
`--require-build-id-in-log build/uart.log` checks that the board ran the
attested ELF (see
[check which build the board ran](docs/integrations.md#check-which-build-the-board-ran)). An unsigned statement provides integrity linkage, not signer
identity. See [docs/conformance.md](docs/conformance.md) for the exact
compatibility scope.

To publish a signed custom predicate with GitHub artifact attestations, export
the predicate portion without duplicating the statement wrapper:

~~~console
hil-attest export-predicate build/hil-attestation.json \
  --output build/hil-predicate.json
~~~

See [docs/github-attestations.md](docs/github-attestations.md) for a complete
workflow fragment and verification commands.

## Output model

- Subject: each tested firmware image or ELF, identified by SHA-256.
- Configuration: canonical DUT metadata, JUnit XML digest, and evidence digests.
- Result: PASSED, WARNED, or FAILED.
- Tests: stable lists of passed, warned, and failed test names. Skipped tests
  are listed as warned by default; `create --skipped-as omit` leaves them out
  of every list. The result is WARNED either way.
- URL: optional CI or lab-run link.

Absolute local paths and timestamps are intentionally omitted so identical
inputs produce identical output.

## Works with any hardware

hil-attest is vendor-neutral. It fingerprints any firmware file and reads JUnit
XML from any test harness, so the chip family does not matter. Ready-to-run
examples:

| Example | Board | Harness | Result |
|---|---|---|---|
| [examples/](examples/) | nRF52840 DK | pytest-embedded | PASSED |
| [examples/stm32/](examples/stm32/) | NUCLEO-F446RE | Ceedling/Unity | PASSED |
| [examples/esp32/](examples/esp32/) | ESP32-DevKitC | pytest-embedded (ESP-IDF) | WARNED (one skipped test) |
| [examples/nrf52-uart/](examples/nrf52-uart/) | nRF52832 board, J-Link + USB-UART | pytest + hil-attest plugin | FAILED (board restarted during the soak test) |
| [examples/nrf52-uart/](examples/nrf52-uart/#build-id-check-did-the-board-run-the-attested-build) | nRF52832 board, build ID printed at boot | pytest + hil-attest plugin | PASSED; a run on an older image is rejected by `--require-build-id-in-log` |
| [examples/zephyr-qemu/](examples/zephyr-qemu/) | qemu_cortex_m3 (emulated) | Zephyr Twister in GitHub Actions | PASSED, signed with `actions/attest` |

`examples/zephyr-qemu/` runs in CI on every change and publishes a signed
attestation you can check with `gh attestation verify`.
`examples/nrf52-uart/` is a recorded run on physical hardware, with its
evidence committed. The other rows are sample inputs for trying the tool.

## Supported test ecosystems

Any harness that emits JUnit XML works. Initial integration documentation
covers pytest-embedded, Zephyr/Twister, and labgrid-style pytest runs. See
[docs/integrations.md](docs/integrations.md).

## Security and trust

Read [SECURITY.md](SECURITY.md) before using statements as release gates.
hil-attest does not claim a physical test occurred merely because a file says
so. A production policy should require a signature from a controlled HIL runner
and verify the expected board configuration.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). The design and research rationale are
documented in [docs/design.md](docs/design.md).

