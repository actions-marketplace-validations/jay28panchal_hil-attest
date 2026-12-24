# Integration recipes

## pytest and pytest-embedded

Generate JUnit XML with the normal pytest option:

~~~console
pytest --embedded-services serial --port /dev/ttyACM0 \
  --junitxml build/hil-results.xml
hil-attest create \
  --artifact build/firmware.bin \
  --junit build/hil-results.xml \
  --dut ci/dut.json \
  --evidence build/uart.log \
  --output build/hil-attestation.json
~~~

With the hil-attest pytest plugin, the board name is enough; the target and
the pytest-embedded services come from pytest-embedded itself:

~~~console
pytest --embedded-services esp,idf --target esp32s3 \
  --hil-attest-output build/hil-attestation.json \
  --hil-attest-artifact build/app.bin \
  --hil-attest-board esp32-s3-devkitc \
  --hil-attest-evidence build/uart.log
~~~

The plugin hashes the JUnit report after pytest-embedded has finished
rewriting it. When the report records a target on each testcase (a `target`
attribute or property; multi-DUT values joined with `|`), that target is used
instead of the fixture value.

### Several targets in one session

A session parametrized over several chips is attested as one statement per
target, so each firmware file is judged only by the tests that ran on its chip:

~~~console
pytest --embedded-services esp,idf \
  --hil-attest-output build/hil-attestation.json \
  --hil-attest-split-by-target \
  --hil-attest-artifact esp32=build_esp32/app.bin \
  --hil-attest-artifact esp32c3=build_esp32c3/app.bin \
  --hil-attest-board esp32=esp32-devkitc \
  --hil-attest-board esp32c3=esp32-c3-devkitm
~~~

This writes `build/hil-attestation.esp32.json` and
`build/hil-attestation.esp32c3.json`. Each test's target comes from the
`dut` fixture (or `target`) and is recorded in the JUnit report as a `target`
property, so the split can be checked from the report alone; every statement
binds the whole report. `--hil-attest-dut TARGET=PATH` can replace a board name.

With the CLI, run `create` once per target (the GitHub Action takes the same
filter as its `only-target` input):

~~~console
hil-attest create --only-target esp32c3 \
  --artifact build_esp32c3/app.bin --junit build/hil-results.xml \
  --dut ci/dut-esp32c3.json --output build/hil-attestation.esp32c3.json
~~~

A testcase with no recorded target, a multi-DUT testcase on different chips,
or an artifact for a target that did not run stops the split and nothing is
written.

The same pattern applies to ESP-IDF services, JTAG services, emulators, and
multi-DUT tests. The DUT metadata should describe whether the run used physical
hardware or emulation.

## Zephyr

Use the JUnit XML produced by Twister or a pytest-based device test and bind it
to the ELF and flash image:

~~~console
hil-attest create \
  --artifact twister-out/<platform>/zephyr/zephyr.elf \
  --artifact twister-out/<platform>/zephyr/zephyr.hex \
  --junit twister-out/twister.xml \
  --dut ci/zephyr-dut.json \
  --evidence twister-out/device.log \
  --output twister-out/hil-attestation.json
~~~

Replace placeholders with the paths produced by the project. Record the exact
board qualifier and runner in the DUT JSON. `twister_report.xml` lists each
test case; `twister.xml` has one entry per test suite.

A Twister run over several test suites builds one `zephyr.elf` per suite. Name
them by their path with `--artifact-root`:

~~~console
args=()
while IFS= read -r f; do args+=(--artifact "$f"); done \
  < <(find twister-out -path '*/zephyr/zephyr.elf' | sort)
hil-attest create "${args[@]}" --artifact-root twister-out \
  --junit twister-out/twister_report.xml \
  --dut ci/zephyr-dut.json \
  --evidence twister-out/twister.log \
  --output twister-out/hil-attestation.json
~~~

The GitHub Action takes the same setting as `artifact-root`.

## Two firmware images in one test

A sensor and a collector can each build a file called `zephyr.bin`. For a
test that exercises them together, keep both images in one statement.
The [paired example](../examples/paired-firmware/) uses text placeholders
and a synthetic retry trace. It requires no devices.

From the repository root, run these commands in Bash with hil-attest installed.

~~~bash
pair=examples/paired-firmware
inputs=(--artifact-root "$pair"
        --artifact "$pair/sensor/zephyr.bin"
        --artifact "$pair/collector/zephyr.bin"
        --junit "$pair/results.xml" --dut "$pair/dut.json"
        --evidence "$pair/events.jsonl")
hil-attest create "${inputs[@]}" --output pair.json
hil-attest verify pair.json "${inputs[@]}" --require-result PASSED \
  --require-board simulated-pair --require-target sensor-collector \
  --require-passed-test synthetic::retry_after_lost_response
~~~

The two subject names retain their role directories. Supply both paths at
verification so both digests are checked. The DUT file records the intended
mapping. To show what each device actually ran, also collect per-device
build IDs and match them to the corresponding images. Keep raw probe IDs
and private console logs out of shared evidence.

## labgrid

labgrid is normally combined with pytest. Emit JUnit XML from pytest, export
the console log as evidence, and use the environment or target name in
privacy-reviewed DUT metadata.

## Build files to keep

A `.hex` or `.bin` image is enough to prove which firmware was tested, but not
to explain a failure months later. A fault address from the UART log can only
be turned back into a function and line with the matching ELF, so attest the
ELF alongside the flash image and keep the linker map file as evidence:

~~~console
hil-attest create \
  --artifact build/zephyr/zephyr.hex \
  --artifact build/zephyr/zephyr.elf \
  --junit build/hil-results.xml \
  --dut ci/dut.json \
  --evidence build/uart.log \
  --evidence build/zephyr/zephyr.map \
  --output build/hil-attestation.json
~~~

The ELF goes in as an artifact because it is the same program as the image.
The map file is evidence: it records the memory layout and symbol sizes of
that build, so a crash or an overflow seen during the run can be read against
it later. Archive both files with the attestation; their recorded digests
show they are the files that went with that run.

## Check which build the board ran

The digests prove which files the attestation names, not that the board was
running that build. If the firmware prints its GNU build ID at boot, `verify`
can check that the ID in the attested ELF appears in the device log:

~~~console
hil-attest verify build/hil-attestation.json \
  --artifact build/zephyr/zephyr.elf \
  --evidence build/uart.log \
  --require-build-id-in-log build/uart.log
~~~

The log must also be passed as `--evidence`, so its digest is checked first.
Only lines the device prints in the form `build-id: <hex>`, at the start of a
line, count; upper or lower case both match. The build ID of every ELF artifact
must be reported, and any reported ID that belongs to none of them fails the
check, so a board that reboots into another image mid-run is caught too. A
`.hex` or `.bin` has no build ID, so supply the ELF.

Lines must start with `build-id:` so that host-side text written into the same
log cannot satisfy the check: a harness that logs what it sends as
`>> build-id: …` does not count. If your log adds a prefix such as a
timestamp, give a pattern whose first group is the ID:

~~~console
hil-attest verify build/hil-attestation.json \
  --artifact build/zephyr/zephyr.elf \
  --evidence build/device.log \
  --require-build-id-in-log build/device.log \
  --build-id-pattern '^\[[0-9:.,]+\] <inf> main: build-id: ([0-9a-f]+)$'
~~~

Make the pattern match only lines the board prints, never lines the harness
writes.

To produce the ID, link with `-Wl,--build-id=sha1`, keep the note in flash and
print it at boot. With GNU ld:

~~~ld
.note.gnu.build-id : {
  PROVIDE(__build_id_start = .);
  KEEP(*(.note.gnu.build-id))
} > FLASH
~~~

~~~c
extern const uint8_t __build_id_start[];

void print_build_id(void)
{
	const uint32_t *note = (const uint32_t *)__build_id_start;
	const uint8_t *id = __build_id_start + 16; /* after the 12-byte header and "GNU\0" */

	printf("build-id: ");
	for (uint32_t i = 0; i < note[1]; i++) {
		printf("%02x", id[i]);
	}
	printf("\n");
}
~~~

Zephyr links with `--build-id=none`; add `zephyr_ld_options(-Wl,--build-id=sha1)`
and a `zephyr_linker_sources(ROM_SECTIONS ...)` snippet, as
`examples/zephyr-qemu/` does.

Use the output function your firmware already has in place of `printf`. The ID
changes whenever the linked program changes, so a board still running an older
image fails the check.

## Signing

`hil-attest create` writes an unsigned statement. Sign it with a controlled
signing system only after local verification; `examples/zephyr-qemu/` signs
the predicate with `actions/attest` in GitHub Actions through the
[hil-attest action](../README.md#github-action). Verification policy
must check signer identity as well as the firmware digest, DUT configuration,
and required tests.

