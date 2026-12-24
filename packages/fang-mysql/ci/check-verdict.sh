#!/usr/bin/env bash
# Fail on missing or additional trusted imports in each independent executable.
set -euo pipefail
verdict=${1:?expected a nonempty verdict file}
test -s "$verdict"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
awk '/^axiom / {sub(/,$/,"",$2); print $2}' "$verdict" | LC_ALL=C sort -u > "$work/actual"
cat > "$work/approved" <<'EOF'
fang_tls_openssl::ffi::fang_crypto_cleanse
fang_tls_openssl::ffi::fang_crypto_constant_time_eq
fang_tls_openssl::ffi::fang_crypto_hmac_sha256
fang_tls_openssl::ffi::fang_crypto_pbkdf2_sha256
fang_tls_openssl::ffi::fang_crypto_random_fill
fang_tls_openssl::ffi::fang_crypto_sha256
fang_tls_openssl::ffi::fang_tls_close
fang_tls_openssl::ffi::fang_tls_open
fang_tls_openssl::ffi::fang_tls_read
fang_tls_openssl::ffi::fang_tls_write
EOF
diff -u "$work/approved" "$work/actual"
cat "$verdict"
