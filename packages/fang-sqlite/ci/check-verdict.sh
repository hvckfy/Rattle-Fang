#!/usr/bin/env bash
# The reviewed, explicit foreign import inventory. No path outside the private
# shim may appear in either executable's verdict.
set -euo pipefail
verdict="${1:?verdict path required}"
mode="${2:?probe or consumer required}"
test -s "$verdict"
dir="$(mktemp -d)"
trap 'rm -rf "$dir"' EXIT
export LC_ALL=C
cat > "$dir/expected" <<'EOF'
fang_sqlite::ffi::fang_sqlite_bind
fang_sqlite::ffi::fang_sqlite_cell
fang_sqlite::ffi::fang_sqlite_close
fang_sqlite::ffi::fang_sqlite_columns
fang_sqlite::ffi::fang_sqlite_copy
fang_sqlite::ffi::fang_sqlite_finish
fang_sqlite::ffi::fang_sqlite_open
fang_sqlite::ffi::fang_sqlite_prepare
fang_sqlite::ffi::fang_sqlite_step
fang_sqlite::ffi::fang_sqlite_tx
EOF
awk '/^axiom / { sub(/,$/, "", $2); print $2 }' "$verdict" | sort > "$dir/actual"
test -s "$dir/actual"
if [[ "$mode" == probe ]]; then
    diff -u "$dir/expected" "$dir/actual"
elif [[ "$mode" == consumer ]]; then
    # The linker can retain the complete module or omit unused transaction
    # imports. Both must include all nine actual non-transaction operations.
    if ! cmp -s "$dir/expected" "$dir/actual"; then
        sed '/::fang_sqlite_tx$/d' "$dir/expected" > "$dir/consumer"
        diff -u "$dir/consumer" "$dir/actual"
    fi
else
    exit 2
fi
cat "$verdict"
