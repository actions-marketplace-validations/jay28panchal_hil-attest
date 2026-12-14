#!/usr/bin/env bash
# Driver for action.yml. Inputs arrive as HA_* environment variables.
set -euo pipefail

die() { echo "::error title=hil-attest::$*" >&2; exit 1; }

lines() {
  # Print the non-empty, trimmed lines of $1.
  local line
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    line="${line#"${line%%[![:space:]]*}"}"
    line="${line%"${line##*[![:space:]]}"}"
    [ -n "$line" ] && printf '%s\n' "$line"
  done <<< "$1"
}

[ -n "${HA_ARTIFACTS:-}" ] || die "input 'artifacts' is empty"
[ -n "${HA_JUNIT:-}" ] || die "input 'junit' is empty"
[ -n "${HA_DUT:-}" ] || die "input 'dut' is empty"
case "${HA_SKIPPED_AS:-warned}" in warned|omit) ;; *) die "skipped-as must be 'warned' or 'omit'" ;; esac

# Install hil-attest into its own virtual environment so the caller's Python is untouched.
py="${HA_PYTHON:-}"
if [ -z "$py" ]; then
  for candidate in python3 python; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
      py="$candidate"; break
    fi
  done
fi
[ -n "$py" ] || die "Python 3.10 or newer not found; add actions/setup-python or set the 'python' input"

venv="${RUNNER_TEMP:-${TMPDIR:-/tmp}}/hil-attest-venv"
if [ ! -d "$venv" ]; then
  "$py" -m venv "$venv"
fi
if [ -x "$venv/bin/python" ]; then vpy="$venv/bin/python"; else vpy="$venv/Scripts/python.exe"; fi
if [ -n "${HA_VERSION:-}" ]; then
  "$vpy" -m pip install --disable-pip-version-check --quiet "hil-attest==$HA_VERSION"
else
  "$vpy" -m pip install --disable-pip-version-check --quiet "$HA_SOURCE"
fi
ha() { "$vpy" -m hil_attest "$@"; }
echo "hil-attest $(ha --version)"

common=(--junit "$HA_JUNIT" --dut "$HA_DUT")
subjects=""
while IFS= read -r f; do
  common+=(--artifact "$f"); subjects+="$f"$'\n'
done < <(lines "$HA_ARTIFACTS")
while IFS= read -r f; do common+=(--evidence "$f"); done < <(lines "${HA_EVIDENCE:-}")
if [ -n "${HA_ARTIFACT_ROOT:-}" ]; then common+=(--artifact-root "$HA_ARTIFACT_ROOT"); fi

output="${HA_OUTPUT:-hil-attestation.json}"
create=(create "${common[@]}" --output "$output" --force --skipped-as "${HA_SKIPPED_AS:-warned}")
if [ -n "${HA_ONLY_TARGET:-}" ]; then create+=(--only-target "$HA_ONLY_TARGET"); fi
run_url="${HA_RUN_URL:-}"
if [ -z "$run_url" ] && [ -n "${GITHUB_RUN_ID:-}" ]; then
  run_url="$GITHUB_SERVER_URL/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID"
fi
if [ -n "$run_url" ] && [ "$run_url" != "none" ]; then create+=(--run-url "$run_url"); fi

ha "${create[@]}"
ha inspect "$output"

predicate="${output%.json}.predicate.json"
ha export-predicate "$output" --output "$predicate" --force
result=$("$vpy" -c 'import json, sys; print(json.load(open(sys.argv[1]))["result"])' "$predicate")

{
  echo "attestation=$output"
  echo "predicate=$predicate"
  echo "result=$result"
  delim="ha_$RANDOM$RANDOM"
  echo "subjects<<$delim"
  printf '%s' "$subjects"
  echo "$delim"
} >> "${GITHUB_OUTPUT:-/dev/null}"

verify=(verify "$output" "${common[@]}")
[ -n "${HA_REQUIRE_RESULT:-}" ] && verify+=(--require-result "$HA_REQUIRE_RESULT")
[ -n "${HA_REQUIRE_BOARD:-}" ] && verify+=(--require-board "$HA_REQUIRE_BOARD")
[ -n "${HA_REQUIRE_TARGET:-}" ] && verify+=(--require-target "$HA_REQUIRE_TARGET")
while IFS= read -r t; do verify+=(--require-passed-test "$t"); done < <(lines "${HA_REQUIRE_PASSED_TESTS:-}")
[ -n "${HA_BUILD_ID_LOG:-}" ] && verify+=(--require-build-id-in-log "$HA_BUILD_ID_LOG")
[ -n "${HA_BUILD_ID_PATTERN:-}" ] && verify+=(--build-id-pattern "$HA_BUILD_ID_PATTERN")

if ! ha "${verify[@]}"; then
  die "release gate rejected the run (reasons above; test result $result); nothing was signed"
fi

if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  {
    echo "### hil-attest"
    echo ""
    echo "Result: **$result**, gate passed. Statement: \`$output\`, predicate: \`$predicate\`."
  } >> "$GITHUB_STEP_SUMMARY"
fi
