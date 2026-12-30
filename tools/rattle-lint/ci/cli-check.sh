#!/usr/bin/env bash
set -euo pipefail
binary="$(realpath bazel-bin/rattle_lint_cli)"
dir="$(mktemp -d)"
trap 'rm -rf "$dir"' EXIT
cd "$dir"
printf '%s\n' 'fn good_name() {}' > good.rs
printf '%s\n' '#![dialect(Rust)]' 'fn BadName() {}' > bad.rt
printf '%s\n' '#![dialect(Rust)]' 'fn EarlierBad() {}' 'fn good() ensures { arbitrary } {}' > proof.rt
printf '%s\n' 'fn PlainBad() {}' > plain.rt
printf '%s\n' 'fn good() {}' 'fn good() {}' > duplicate.rs
printf 'bad.rt\tRL001\tBadName\texplicit scoped reason\n' > config.tsv
printf 'bad.rt\tRL001\tBadName\tfirst\nbad.rt\tRL001\tBadName\tsecond\n' > duplicate.tsv
printf 'good.rs\tRL000\t-\tgenerated fixture\n' > generated.tsv
ln -s /dev/null symlink.rs
mkfifo pipe.rs
truncate -s 1048577 oversized.rs
run() {
    expected="$1"; shift
    set +e
    timeout 15s "$binary" "$@" > output
    status="$?"
    set -e
    test "$status" = "$expected"
}
run 0 good.rs
grep -F 'coverage=supported-subset' output
run 1 bad.rt
grep -Fx 'bad.rt:2:4: error[RL001] BadName: name must be snake_case' output
run 1 good.rs bad.rt
cp output first
run 1 bad.rt good.rs
cmp output first
run 2 proof.rt
grep -F 'coverage=unsupported' output
if grep -F 'EarlierBad' output; then exit 1; fi
run 1 plain.rt
grep -F 'coverage=declaration-headers-only' output
grep -F 'error[RL001] PlainBad' output
# Deliberately show non-semantic scope: the compiler, not lexical lint, rejects
# duplicate declarations. No claim that this source is valid or compiles.
run 0 duplicate.rs
run 0 --config config.tsv bad.rt
grep -Fx 'bad.rt:2:4: suppressed[RL001] BadName: explicit scoped reason' output
run 2 --config generated.tsv good.rs
grep -F 'coverage=excluded' output
run 2 --config duplicate.tsv bad.rt
grep -Fx 'duplicate.tsv:2:1: error[RL091] invalid or duplicate exemption' output
run 2 symlink.rs
run 2 pipe.rs
run 2 oversized.rs
grep -F 'RL092' output
run 2 ../bad.rt
run 2 /dev/null
run 2 good.rs good.rs
run 2 $'bad\nname.rs'
echo 'CLI deterministic output, exact exemptions, unsupported and unsafe path status passed'
