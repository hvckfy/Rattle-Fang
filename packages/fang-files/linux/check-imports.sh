#!/usr/bin/env bash
# Require exactly the expected conditional imports in a built foreign image.
set -euo pipefail
verdict=${1:?expected a verdict.axioms path}
test -s "$verdict"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
awk '/^axiom / {sub(/,$/,"",$2); print $2}' "$verdict" | LC_ALL=C sort > "$work/actual"
cat > "$work/expected" <<'LIST'
fang_files_linux::ffi::fang_files_close
fang_files_linux::ffi::fang_files_create
fang_files_linux::ffi::fang_files_open_relative
fang_files_linux::ffi::fang_files_publish
fang_files_linux::ffi::fang_files_read
fang_files_linux::ffi::fang_files_root
fang_files_linux::ffi::fang_files_seal
fang_files_linux::ffi::fang_files_snapshot
fang_files_linux::ffi::fang_files_write
LIST
case ${2:-} in
    --with-https)
        cat >> "$work/expected" <<'LIST'
fang_https_openssl::ffi::fang_https_context
fang_https_openssl::ffi::fang_https_context_close
fang_https_openssl::ffi::fang_https_handshake
fang_https_openssl::ffi::fang_https_read
fang_https_openssl::ffi::fang_https_session
fang_https_openssl::ffi::fang_https_session_close
fang_https_openssl::ffi::fang_https_shutdown
fang_https_openssl::ffi::fang_https_write
LIST
        ;;
    '') ;;
    *) exit 2 ;;
esac
diff -u "$work/expected" "$work/actual"
