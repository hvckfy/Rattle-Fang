#!/usr/bin/env bash
# Run only on the hosted Ubuntu 24.04 integration runner.
set -euo pipefail
umask 077
package=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
reject_match() {
    if grep "$@"; then
        echo "Unexpected provider evidence match: $*" >&2
        exit 1
    fi
}
mode=${1:?isolated or system}
test "$mode" = isolated || test "$mode" = system
evidence=${RUNNER_TEMP:?}/fang-provider-${mode}-evidence
mkdir -p "$evidence"
work=$(mktemp -d "$RUNNER_TEMP/fang-provider.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
cd "$package/tests/consumer"
test "$(bazel --version)" = "bazel $(cat .bazelversion)"
test "$(uname -m)" = x86_64
option=(--sandbox_default_allow_network=false "--@fang_openssl_backend//:mode=$mode" --strip=never)
bz=(bazel "--output_user_root=$work/bazel")
labels='deps(//:combined_probe)'
"${bz[@]}" cquery "$labels" --output=starlark --starlark:expr='str(target.label)' "${option[@]}" > "$evidence/graph.txt"
python3 -I "$package/ci/check_graph.py" "$mode" "$evidence/graph.txt"
"${bz[@]}" build "${option[@]}" //:combined_probe //:pq_probe
"${bz[@]}" aquery 'mnemonic("CppLink", deps(//:combined_probe))' --output=text --include_param_files "${option[@]}" > "$evidence/link-actions.txt"
test -s "$evidence/link-actions.txt"
cp bazel-bin/combined_probe "$work/combined"
cp bazel-bin/pq_probe "$work/pq-probe"
base=$("${bz[@]}" info output_base "${option[@]}")
for binary in "$work/combined" "$work/pq-probe"; do
    label=$(basename "$binary")
    readelf -d "$binary" > "$evidence/$label-elf.txt"
    nm --defined-only "$binary" > "$evidence/$label-symbols.txt"
    if [[ "$mode" = isolated ]]; then
        reject_match -E 'NEEDED.*lib(ssl|crypto)\.so' "$evidence/$label-elf.txt"
        test "$(awk '$NF=="OpenSSL_version" {n++} END {print n+0}' "$evidence/$label-symbols.txt")" = 1
        grep -F 'libfang_openssl35_ssl.a' "$evidence/link-actions.txt"
        grep -F 'libfang_openssl35_crypto.a' "$evidence/link-actions.txt"
    else
        grep -E 'NEEDED.*libcrypto\.so\.3' "$evidence/$label-elf.txt"
        reject_match -F 'libfang_openssl35_' "$evidence/link-actions.txt"
        test "$(awk '$NF=="OpenSSL_version" {n++} END {print n+0}' "$evidence/$label-symbols.txt")" = 0
    fi
done
if [[ "$mode" = system ]]; then
    grep -E 'NEEDED.*libssl\.so\.3' "$evidence/combined-elf.txt"
    test -z "$(find -L "$base/external" -maxdepth 3 -path '*fang_pinned_openssl_source*' -name source.tar.gz -print -quit)"
    printf 'No private OpenSSL source archive materialized in system build\n' > "$evidence/source-isolation.txt"
else
    source_path=$(find -L "$base/external" -maxdepth 3 -path '*fang_pinned_openssl_source*' -name source.tar.gz -print -quit)
    test -n "$source_path"
    sha256sum "$source_path" > "$evidence/actual-source-sha256.txt"
    source_dir=$(dirname "$source_path")
    cp "$source_dir/provenance.txt" "$source_dir/pgp-status.txt" "$evidence/"
fi

cat > "$work/restrictive.cnf" <<'EOF'
openssl_conf = openssl_init
[openssl_init]
ssl_conf = ssl_cfg
[ssl_cfg]
system_default = stricter
[stricter]
MinProtocol = TLSv1.3
CipherString = DEFAULT:@SECLEVEL=3
EOF
OPENSSL_CONF=/dev/null timeout 15 "$work/combined" clean | tee "$evidence/clean.txt"
OPENSSL_CONF="$work/restrictive.cnf" timeout 15 "$work/combined" restrictive | tee "$evidence/restrictive.txt"

if [[ "$mode" = system ]]; then
    OPENSSL_CONF=/dev/null timeout 15 "$work/pq-probe" | tee "$evidence/pq.txt"
else
    diff -u "$evidence/clean.txt" "$evidence/restrictive.txt"
    # This passive stub has no linked OpenSSL family and returns failure.
    # It must never be initialized in an isolated application.
    mkdir "$work/module"
    cc -std=c11 -Wall -Wextra -Werror -fPIC -shared inert-provider.c -o "$work/module/fang_inert_provider.so"
    readelf -d "$work/module/fang_inert_provider.so" > "$evidence/inert-module-elf.txt"
    reject_match -E 'NEEDED.*lib(ssl|crypto)\.so' "$evidence/inert-module-elf.txt"
    OPENSSL_CONF=/dev/null OPENSSL_MODULES="$work/module" timeout 15 "$work/combined" clean "$work/module" 2>&1 | tee "$evidence/external-module.txt"
    grep -F 'External inert provider refused' "$evidence/external-module.txt"
    reject_match -F 'FANG_INERT_PROVIDER_INITIALIZED' "$evidence/external-module.txt"

    # Disposable test-only CA/leaf. Third-party CLI executes separately.
    openssl req -x509 -newkey rsa:2048 -nodes -days 1 -sha256 -subj '/CN=Fang CI CA' \
        -addext 'basicConstraints=critical,CA:TRUE' -addext 'keyUsage=critical,keyCertSign,cRLSign' \
        -keyout "$work/ca.key" -out "$work/ca.pem" >/dev/null 2>&1
    openssl req -new -newkey rsa:2048 -nodes -sha256 -subj '/CN=localhost' \
        -keyout "$work/key.pem" -out "$work/leaf.csr" >/dev/null 2>&1
    printf '%s\n' 'subjectAltName=DNS:localhost' 'extendedKeyUsage=serverAuth' \
        'basicConstraints=critical,CA:FALSE' 'keyUsage=critical,digitalSignature' > "$work/leaf.ext"
    openssl x509 -req -in "$work/leaf.csr" -CA "$work/ca.pem" -CAkey "$work/ca.key" \
        -CAcreateserial -days 1 -sha256 -extfile "$work/leaf.ext" -out "$work/cert.pem" >/dev/null 2>&1
    OPENSSL_CONF=/dev/null timeout 60 "$work/pq-probe" "$work/cert.pem" "$work/key.pem" "$work/ca.pem" | tee "$evidence/pq.txt"

    # Analyze an intentionally combined graph, but never execute any of its
    # actions. The checker must reject two visible backend implementations.
    cd "$package"
    "${bz[@]}" cquery 'deps(//:mixed_provider_graph_rejected)' --output=starlark --starlark:expr='str(target.label)' \
         --sandbox_default_allow_network=false > "$evidence/mixed-graph.txt"
    if python3 -I ci/check_graph.py isolated "$evidence/mixed-graph.txt" --provider-root > "$evidence/mixed-rejected.txt" 2>&1; then
        echo 'Mixed configured graph was not rejected' >&2
        exit 1
    fi
    grep -F isolated "$evidence/mixed-rejected.txt"
    grep -F system "$evidence/mixed-rejected.txt"
fi
"${bz[@]}" shutdown
