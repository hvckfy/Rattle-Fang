#!/usr/bin/env bash
# Isolated feasibility only; never install into system directories.
set -euo pipefail
umask 077
package=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
evidence=${RUNNER_TEMP:?}/fang-openssl35-evidence
mkdir -p "$evidence"
work=$(mktemp -d "${RUNNER_TEMP}/fang-openssl35.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
prefix="$work/prefix"
# Shared source identity with the independent backend selection pilot.
mapfile -t pin < "$package/../fang-openssl-backend/provenance/source-pin.txt"
test "${#pin[@]}" = 3
version=${pin[0]}
source_sha=${pin[1]}
fingerprint=${pin[2]}
archive="openssl-$version.tar.gz"
policy_flags=()
case "${1:-}" in
    '') ;;
    --isolated-policy) policy_flags=(no-dso no-autoload-config) ;;
    *) echo "Unsupported feasibility policy" >&2; exit 1 ;;
esac
test "$#" -le 1
release="https://github.com/openssl/openssl/releases/download/openssl-$version"
fetch() {
    curl --fail --silent --show-error --location --proto '=https' --tlsv1.2 \
        --retry 2 --max-time 180 --max-filesize 104857600 "$1" --output "$2"
}
fetch "$release/$archive" "$work/$archive"
fetch "$release/$archive.sha256" "$work/$archive.sha256"
fetch "$release/$archive.asc" "$work/$archive.asc"
fetch "https://www.openssl-library.org/source/pubkeys.asc" "$work/pubkeys.asc"
# Pin the reviewed official digest independently of the fetched checksum.
printf '%s  %s\n' "$source_sha" "$archive" > "$work/expected.sha256"
(cd "$work"; sha256sum --strict -c expected.sha256; sha256sum --strict -c "$archive.sha256") | tee "$evidence/checksum.txt"
test "$(awk 'NR==1 {print $1}' "$work/$archive.sha256")" = "$source_sha"
# Do not rely on an unpinned keyserver identity or the user's GPG configuration.
install -d -m 700 "$work/gnupg"
gpg --no-options --homedir "$work/gnupg" --batch --import "$work/pubkeys.asc" > "$evidence/pgp-import.txt" 2>&1
gpg --no-options --homedir "$work/gnupg" --batch --with-colons --fingerprint "$fingerprint" > "$evidence/pgp-fingerprint.txt"
awk -F: -v expected="$fingerprint" '$1=="pub" {p=1; next} $1=="sub" {p=0} $1=="fpr" && p { if ($10==expected) ok++; p=0 } END {exit ok!=1}' "$evidence/pgp-fingerprint.txt"
gpg --no-options --homedir "$work/gnupg" --batch --status-fd 1 --verify "$work/$archive.asc" "$work/$archive" > "$evidence/pgp-status.txt" 2> "$evidence/pgp-verify.txt"
# VALIDSIG names the signer and its primary certificate. Require the exact
# published primary fingerprint and disallow error/revoked/expired outcomes.
awk -v expected="$fingerprint" '
  $1=="[GNUPG:]" && $2=="VALIDSIG" { if ($3==expected || $NF==expected) found++; else bad=1 }
  $1=="[GNUPG:]" && $2 ~ /^(BADSIG|ERRSIG|EXPSIG|EXPKEYSIG|REVKEYSIG|NO_PUBKEY|KEYEXPIRED|SIGEXPIRED)$/ {bad=1}
  END {exit bad || found!=1}
' "$evidence/pgp-status.txt"

printf 'source=%s\nsha256=%s\nprimary_fingerprint=%s\n' "$release/$archive" "$source_sha" "$fingerprint" > "$evidence/provenance.txt"
{
    uname -sm
    cc --version
    perl -v
    make --version
    gpg --version
    bazel --version
} > "$evidence/tools.txt"
test "$(uname -m)" = x86_64
test "$(bazel --version)" = "bazel $(cat "$package/.bazelversion")"
tar --no-same-owner --no-same-permissions -xzf "$work/$archive" -C "$work"
(
  cd "$work/openssl-$version"
  perl Configure linux-x86_64 no-shared no-module no-pinshared no-legacy "${policy_flags[@]}" -fPIC \
      --prefix="$prefix" --openssldir="$prefix/ssl" --libdir=lib 2>&1 | tee "$evidence/configure.log"
  make -j4 2>&1 | tee "$evidence/build.log"
  # These names are present in the exact signed release; default-provider
  # recipes must actually pass, not be wholly skipped. No FIPS claim.
  recipes="test_evp_extra_ml_kem test_internal_ml_kem test_ml_dsa_codecs test_ml_kem_codecs test_ml_dsa test_tls13groupselection"
  make -j4 test TESTS="$recipes" HARNESS_JOBS=2 2>&1 | tee "$evidence/upstream-tests.log"
  for recipe in $recipes; do
      grep -E "^[^[:space:]]*$recipe\\.t[[:space:].]+ok([[:space:]]|$)" "$evidence/upstream-tests.log"
  done
  make -j4 install_sw 2>&1 | tee "$evidence/install.log"
)
test -s "$prefix/lib/libcrypto.a"
test -s "$prefix/lib/libssl.a"
test -z "$(find "$prefix/lib" \( -name 'libssl.so*' -o -name 'libcrypto.so*' \) -print -quit)"
# Use only the private build for probes. Do not modify ldconfig, LD_LIBRARY_PATH,
# system OpenSSL, global policy, or the pre-existing Fang adapter.
export OPENSSL_CONF=/dev/null
export OPENSSL_MODULES="$prefix/lib/ossl-modules"
ssl="$prefix/bin/openssl"
"$ssl" version -a | tee "$evidence/version.txt"
"$ssl" list -signature-algorithms -provider default | tee "$evidence/signatures.txt"
"$ssl" list -kem-algorithms -provider default | tee "$evidence/kems.txt"
"$ssl" list -tls-groups -tls1_3 -provider default | tee "$evidence/groups.txt"
grep -F 'ML-DSA-65' "$evidence/signatures.txt"
grep -F 'ML-KEM-768' "$evidence/kems.txt"
grep -F 'X25519MLKEM768' "$evidence/groups.txt"
(cd "$prefix"; sha256sum lib/libcrypto.a lib/libssl.a bin/openssl) > "$evidence/private-build-sha256.txt"
# Disposable local CA and non-CA leaf, never an application key.
"$ssl" req -x509 -newkey rsa:2048 -nodes -days 1 -sha256 -subj '/CN=Fang CI CA' \
   -addext 'basicConstraints=critical,CA:TRUE' -addext 'keyUsage=critical,keyCertSign,cRLSign' \
   -keyout "$work/ca.key" -out "$work/ca.pem" > /dev/null 2>&1
"$ssl" req -new -newkey rsa:2048 -nodes -sha256 -subj '/CN=localhost' \
   -keyout "$work/key.pem" -out "$work/leaf.csr" > /dev/null 2>&1
printf '%s\n' 'subjectAltName=DNS:localhost' 'extendedKeyUsage=serverAuth' \
   'basicConstraints=critical,CA:FALSE' 'keyUsage=critical,digitalSignature' > "$work/leaf.ext"
"$ssl" x509 -req -in "$work/leaf.csr" -CA "$work/ca.pem" -CAkey "$work/ca.key" \
   -CAcreateserial -days 1 -sha256 -extfile "$work/leaf.ext" -out "$work/cert.pem" > /dev/null 2>&1
# Compile one explicit C consumer directly and another via exact Bazel
# cc_import. Neither resolves -lssl/-lcrypto from the host.
cc -std=c11 -O2 -Wall -Wextra -Werror -I "$prefix/include" "$package/probe.c" \
   "$prefix/lib/libssl.a" "$prefix/lib/libcrypto.a" -pthread -ldl -o "$work/direct-probe"
cat > "$prefix/MODULE.bazel" <<'EOF'
module(name = "fang_openssl35_binary", version = "3.5.10")
bazel_dep(name = "rules_cc", version = "0.2.18")
EOF
cat > "$prefix/BUILD.bazel" <<'EOF'
load("@rules_cc//cc:cc_import.bzl", "cc_import")
load("@rules_cc//cc:cc_library.bzl", "cc_library")
cc_import(name = "crypto", static_library = "lib/libcrypto.a")
cc_import(name = "ssl", static_library = "lib/libssl.a")
cc_library(
    name = "openssl35",
    hdrs = glob(["include/openssl/**/*.h"]),
    includes = ["include"],
    deps = [":ssl", ":crypto"],
    linkopts = ["-pthread", "-ldl"],
    visibility = ["//visibility:public"],
)
EOF
(
  cd "$package"
  bazel --output_user_root="$work/bazel" build --override_module="fang_openssl35_binary=$prefix" \
    --sandbox_default_allow_network=false //:provider_probe 2>&1 | tee "$evidence/bazel.log"
  cp bazel-bin/provider_probe "$work/bazel-probe"
  bazel --output_user_root="$work/bazel" shutdown
)
for binary in "$ssl" "$work/direct-probe" "$work/bazel-probe"; do
    label=$(basename "$binary")
    readelf -d "$binary" > "$evidence/$label-elf.txt"
    if grep -E 'NEEDED.*lib(ssl|crypto)\.so' "$evidence/$label-elf.txt"; then
        echo "Unexpected shared crypto library dependency" >&2; exit 1
    fi
done
# Probe /proc/self/maps before and after the operations, not just ELF metadata.
timeout 60s "$work/direct-probe" "$work/cert.pem" "$work/key.pem" "$work/ca.pem" | tee "$evidence/direct-probe.txt"
timeout 60s "$work/bazel-probe" "$work/cert.pem" "$work/key.pem" "$work/ca.pem" | tee "$evidence/bazel-probe.txt"
# Record the still-installed distribution OpenSSL separately; no attempt to load
# both into one probe. The private directory including keys is deleted on exit.
/usr/bin/openssl version | tee "$evidence/distribution-version.txt"
