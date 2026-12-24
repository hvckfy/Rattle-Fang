#!/usr/bin/env bash
# Exact consumer/test-harness condition and single-provider graph/link checks.
set -euo pipefail
mode=${1:?provider mode}
target=${2:?binary target}
test "$mode" = isolated || test "$mode" = system
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
case "$target" in
    uuid_random_test_harness) test "$(pwd -P)" = "$root" ;;
    consumer|failure_consumer) test "$(pwd -P)" = "$root/consumer" ;;
    *) exit 1 ;;
esac
test "${RATTLE_COMMIT:?}" = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
test "$(bazel --version)" = "bazel $(cat .bazelversion)"
evidence="${RUNNER_TEMP:?}/uuid-random-$mode-$target"
mkdir -p "$evidence"
flags=(--override_module="rattle=$RATTLE_WORKSPACE" "--@fang_openssl_backend//:mode=$mode"
       --sandbox_default_allow_network=false --strip=never)

bazel build "${flags[@]}" "//:$target" "//:${target}_image"
bazel aquery --output=text "${flags[@]}" "mnemonic(\"RattleVerdict\", //:$target)" > "$evidence/verdict-actions.txt"
grep -F 'Mnemonic: RattleVerdict' "$evidence/verdict-actions.txt"
ledger="bazel-bin/$target.verdict.axioms"
test -s "$ledger"
awk '/^axiom / { sub(/,$/, "", $2); print $2 }' "$ledger" | LC_ALL=C sort > "$evidence/actual-axioms.txt"
diff -u "$root/../fang-crypto/expected-axioms.txt" "$evidence/actual-axioms.txt"

# The same canonical backend checker used by the already reviewed provider.
bazel cquery "deps(//:$target)" --output=starlark --starlark:expr='str(target.label)' "${flags[@]}" > "$evidence/configured-graph.txt"
python3 -I "$root/../fang-openssl-backend/ci/check_graph.py" "$mode" "$evidence/configured-graph.txt"
if [[ "$target" = failure_consumer ]]; then
    grep -Eq '//:uuid_random_failure_init$' "$evidence/configured-graph.txt"
else
    if grep -Eq '//:uuid_random_failure_init$' "$evidence/configured-graph.txt"; then exit 1; fi
fi
bazel aquery --output=text --include_param_files "${flags[@]}" "//:${target}_image" > "$evidence/foreign-link-actions.txt"
test -s "$evidence/foreign-link-actions.txt"
for binary in "$target" "${target}_image"; do
    readelf -d "bazel-bin/$binary" > "$evidence/$binary-elf.txt"
done
nm --defined-only "bazel-bin/${target}_image" > "$evidence/foreign-defined-symbols.txt"
awk '$NF=="fang_uuid_random_failure_init"' "$evidence/foreign-defined-symbols.txt" > "$evidence/fault-init-defined.txt"
fault_init_count=$(awk 'END {print NR+0}' "$evidence/fault-init-defined.txt")
if [[ "$target" = failure_consumer ]]; then
    test "$fault_init_count" = 1
    grep -Fq 'uuid_random_failure_init' "$evidence/foreign-link-actions.txt"
else
    test "$fault_init_count" = 0
    if grep -F 'uuid_random_failure_init' "$evidence/foreign-link-actions.txt"; then exit 1; fi
fi
if [[ "$mode" = isolated ]]; then
    for report in "$evidence/$target-elf.txt" "$evidence/${target}_image-elf.txt"; do
        if grep -E 'NEEDED.*lib(ssl|crypto)\.so' "$report"; then exit 1; fi
    done
    grep -F 'libfang_openssl35_crypto.a' "$evidence/foreign-link-actions.txt"
    test "$(awk '$NF=="RAND_bytes" {n++} END {print n+0}' "$evidence/foreign-defined-symbols.txt")" = 1
else
    grep -E 'NEEDED.*libcrypto\.so\.3\]' "$evidence/${target}_image-elf.txt"
    for report in "$evidence/$target-elf.txt" "$evidence/${target}_image-elf.txt"; do
        if grep -E 'NEEDED.*lib(ssl|crypto)\.so' "$report" | grep -Ev 'lib(ssl|crypto)\.so\.3\]'; then exit 1; fi
    done
    if grep -F 'libfang_openssl35_' "$evidence/foreign-link-actions.txt"; then exit 1; fi
    test "$(awk '$NF=="RAND_bytes" {n++} END {print n+0}' "$evidence/foreign-defined-symbols.txt")" = 0
fi
# Retain a narrow review record, never the action environment records or
# arbitrary runner files. The full action output remains available only
# locally in this disposable job for the actual checks above.
without_action_environment() {
    # Text aquery normally uses one bracketed Environment record. Also
    # omit continuation lines, and fail closed on an unterminated record.
    awk '
        /^[[:space:]]*Environment:/ { hidden = ($0 !~ /\][[:space:]]*$/); next }
        hidden { if ($0 ~ /\][[:space:]]*$/) hidden = 0; next }
        { print }
        END { if (hidden) exit 1 }
    ' "$1"
}
without_action_environment "$evidence/verdict-actions.txt" > "$evidence/verdict-actions-review.txt"
without_action_environment "$evidence/foreign-link-actions.txt" > "$evidence/foreign-link-actions-review.txt"
grep -Fq 'Mnemonic: RattleVerdict' "$evidence/verdict-actions-review.txt"
if [[ "$mode" = isolated ]]; then
    grep -Fq 'libfang_openssl35_crypto.a' "$evidence/foreign-link-actions-review.txt"
fi
awk '$NF=="RAND_bytes"' "$evidence/foreign-defined-symbols.txt" > "$evidence/rand-bytes-defined.txt"
count=$(awk 'END {print NR+0}' "$evidence/rand-bytes-defined.txt")
printf 'head=%s\nprovider=%s\ntarget=%s\nrattle=%s\nrand_bytes_defined_count=%s\nfault_init_defined_count=%s\n' \
    "$(git -C "$root" rev-parse HEAD)" "$mode" "$target" "$RATTLE_COMMIT" "$count" "$fault_init_count" > "$evidence/association.txt"
# The defined-symbol file is intentionally empty in system mode, but it
# must exist, just like all other explicitly retained evidence files.
test -f "$evidence/rand-bytes-defined.txt"
test -f "$evidence/fault-init-defined.txt"
if [[ "$target" = failure_consumer ]]; then
    test -s "$evidence/fault-init-defined.txt"
    grep -Fq 'uuid_random_failure_init' "$evidence/foreign-link-actions-review.txt"
fi
for report in association.txt actual-axioms.txt configured-graph.txt verdict-actions-review.txt \
    foreign-link-actions-review.txt "$target-elf.txt" "${target}_image-elf.txt"; do
    test -s "$evidence/$report"
done
printf 'Exact existing ten-import UUIDv7 verdict and one %s provider graph checked for %s\n' "$mode" "$target"
