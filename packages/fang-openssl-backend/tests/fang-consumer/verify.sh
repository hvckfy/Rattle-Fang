#!/usr/bin/env bash
# Exact hosted combined consumer; never run two OpenSSL families together.
set -euo pipefail
umask 077
mode=${1:?mode}
test "$mode" = isolated || test "$mode" = system
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
provider=$(cd "$root/../.." && pwd)
evidence="${RUNNER_TEMP:?}/fang-provider-combined-$mode"
mkdir -p "$evidence"
cd "$root"
bash "$provider/ci/test-collect-link-map.sh"
test "$(bazel --version)" = "bazel $(cat .bazelversion)"
test "$RATTLE_COMMIT" = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
flags=(--override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false "--@fang_openssl_backend//:mode=$mode" --strip=never
       '--@rules_rust//rust/settings:per_crate_rustc_flag=//:combined_image@-Clink-arg=-Wl,-Map,fang-combined-link.map')
# Ordinary core does not reach either implementation even in this larger root.
bazel cquery 'deps(@fang//:fang)' --output=starlark --starlark:expr='str(target.label)' "${flags[@]}" > "$evidence/core-graph.txt"
python3 -I "$provider/ci/check_graph.py" none "$evidence/core-graph.txt"
# Build both actual adapter binaries through this SAME consuming-root
# resolution. Their independent tests and the combined image share the selected
# provider's one target graph; the executable paths come from actual cquery.
bazel build "${flags[@]}" @fang_tls_openssl//:tls_probe @fang_https_openssl//:https_fixture
tls=$(bazel cquery @fang_tls_openssl//:tls_probe --output=files "${flags[@]}" | grep '/tls_probe$')
https=$(bazel cquery @fang_https_openssl//:https_fixture --output=files "${flags[@]}" | grep '/https_fixture$')
for fixture in "$tls" "$https"; do
    test -x "$fixture"
    test -s "$fixture.verdict.axioms"
    name=$(basename "$fixture")
    case "$name" in
      tls_probe) prefix=fang_tls_openssl ;;
      https_fixture) prefix=fang_https_openssl ;;
      *) exit 1 ;;
    esac
    awk '/^axiom / { sub(/,$/, "", $2); print $2 }' "$fixture.verdict.axioms" | LC_ALL=C sort > "$evidence/$name-axioms.txt"
    grep "^$prefix::" expected-axioms.txt > "$evidence/$name-expected-axioms.txt"
    diff -u "$evidence/$name-expected-axioms.txt" "$evidence/$name-axioms.txt"
done
timeout 240 python3 -I "$provider/ci/legacy_capture.py" --tls "$tls" --https "$https" --mode "$mode" --out "$evidence"
bazel cquery 'deps(//:combined)' --output=starlark --starlark:expr='str(target.label)' "${flags[@]}" > "$evidence/configured-graph.txt"
python3 -I "$provider/ci/check_graph.py" "$mode" "$evidence/configured-graph.txt"
# First materialize the proof/interface imports without retaining all compiler
# sandboxes. Only the final foreign-link/conditional verdict build keeps its
# sandbox for the exact link map. Do not disable sandboxing.
bazel build "${flags[@]}" //:combined.imports
# Resolve the output base before this final build. Bazel 9.3.1 retains debug
# sandboxes only until a subsequent non-debug command may clean them up.
base=$(bazel info output_base "${flags[@]}")
bazel build "${flags[@]}" --sandbox_debug //:combined //:combined_image
# Preserve the exact live map before running any further Bazel command.
bash "$provider/ci/collect-link-map.sh" "$base/sandbox" "$evidence/foreign-link.map"
test -s bazel-bin/combined.verdict.axioms
cp bazel-bin/combined.verdict.axioms "$evidence/"
awk '/^axiom / { sub(/,$/, "", $2); print $2 }' bazel-bin/combined.verdict.axioms | LC_ALL=C sort > "$evidence/actual-axioms.txt"
diff -u expected-axioms.txt "$evidence/actual-axioms.txt"
bazel aquery --output=text --include_param_files //:combined_image "${flags[@]}" > "$evidence/foreign-link-actions.txt"
test -s "$evidence/foreign-link-actions.txt"
grep -F SSL_CTX_new "$evidence/foreign-link.map"
grep -F HMAC "$evidence/foreign-link.map"
for binary in combined_image combined; do
    readelf -d "bazel-bin/$binary" > "$evidence/$binary-elf.txt"
done
nm --defined-only bazel-bin/combined_image > "$evidence/foreign-defined-symbols.txt"
if [[ "$mode" = isolated ]]; then
    for report in "$evidence/combined-elf.txt" "$evidence/combined_image-elf.txt"; do
        if grep -E 'NEEDED.*lib(ssl|crypto)\.so' "$report"; then exit 1; fi
    done
    if grep -E 'lib(ssl|crypto)\.so(\.|[[:space:]]|$)' "$evidence/foreign-link.map"; then exit 1; fi
    grep -F libfang_openssl35_ssl.a "$evidence/foreign-link-actions.txt"
    grep -F libfang_openssl35_crypto.a "$evidence/foreign-link-actions.txt"
    for symbol in SSL_CTX_new HMAC; do
        test "$(awk -v wanted="$symbol" '$NF==wanted {n++} END {print n+0}' "$evidence/foreign-defined-symbols.txt")" = 1
    done
else
    grep -E 'NEEDED.*libssl\.so\.3' "$evidence/combined_image-elf.txt"
    grep -E 'NEEDED.*libcrypto\.so\.3' "$evidence/combined_image-elf.txt"
    if grep -F 'libfang_openssl35_' "$evidence/foreign-link-actions.txt"; then exit 1; fi
    for symbol in SSL_CTX_new HMAC; do
        test "$(awk -v wanted="$symbol" '$NF==wanted {n++} END {print n+0}' "$evidence/foreign-defined-symbols.txt")" = 0
    done
fi

# Existing pinned real broker images, in separate loopback-only processes.
keys=$(mktemp -d "$RUNNER_TEMP/fang-shared-provider.XXXXXXXX")
trap 'docker rm -f fang-combined-redis fang-combined-nats >/dev/null 2>&1 || true; rm -rf "$keys"' EXIT
password=$(openssl rand -hex 32)
echo "::add-mask::$password"
export FANG_SHARED_TEST_PASSWORD="$password"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -sha256 -subj '/CN=Fang shared provider CI CA' \
    -addext 'basicConstraints=critical,CA:TRUE' -addext 'keyUsage=critical,keyCertSign,cRLSign' \
    -keyout "$keys/ca.key" -out "$keys/ca.crt" >/dev/null 2>&1
openssl req -new -newkey rsa:2048 -nodes -sha256 -subj '/CN=localhost' \
    -keyout "$keys/server.key" -out "$keys/server.csr" >/dev/null 2>&1
printf '%s\n' 'subjectAltName=DNS:localhost,DNS:redis.integration,DNS:nats.integration,IP:127.0.0.1' \
    'extendedKeyUsage=serverAuth' 'basicConstraints=critical,CA:FALSE' \
    'keyUsage=critical,digitalSignature,keyEncipherment' > "$keys/server.ext"
openssl x509 -req -in "$keys/server.csr" -CA "$keys/ca.crt" -CAkey "$keys/ca.key" \
    -CAcreateserial -days 1 -sha256 -extfile "$keys/server.ext" -out "$keys/server.crt" >/dev/null 2>&1
mkdir "$keys/service"
chmod 755 "$keys/service"
install -m 644 "$keys/ca.crt" "$keys/server.crt" "$keys/server.key" "$keys/service/"
cat > "$keys/service/nats.conf" <<'CONF'
max_payload: 65536
tls {
  cert_file: "/tls/server.crt"
  key_file: "/tls/server.key"
  ca_file: "/tls/ca.crt"
  handshake_first: true
}
CONF
chmod 644 "$keys/service/nats.conf"
export FANG_SHARED_TEST_CA="$keys/ca.crt" FANG_SHARED_TEST_CHAIN="$keys/server.crt" FANG_SHARED_TEST_KEY="$keys/server.key"
redis='redis:7.2.17@sha256:70495fcf41867aac86f3291f285b63e2e064df6765d4311cde25c8c676067412'
nats='nats:2.14.11-alpine@sha256:d5498d881ee6b4c7d4189bbb7df19f0ad21ae4708b67f8be6601ceb5f8ca4001'
for image in "$redis" "$nats"; do
    docker pull "$image"
    test "$(docker image inspect --format='{{.Architecture}}' "$image")" = amd64
    docker image inspect --format='{{.RepoDigests}}' "$image"
done
docker run --detach --rm --name fang-combined-redis --memory=128m --pids-limit=64 \
    --volume "$keys/service:/tls:ro" --publish 127.0.0.1:16380:6379 "$redis" redis-server \
    --save "" --appendonly no --port 0 --tls-port 6379 --tls-cert-file /tls/server.crt \
    --tls-key-file /tls/server.key --tls-ca-cert-file /tls/ca.crt --tls-auth-clients no --requirepass "$password"
docker run --detach --rm --name fang-combined-nats --memory=256m --pids-limit=64 \
    --volume "$keys/service:/tls:ro" --publish 127.0.0.1:14223:4222 "$nats" \
    --config /tls/nats.conf --auth "$password"
for attempt in $(seq 1 30); do
    if timeout 3s docker exec -e REDISCLI_AUTH="$password" fang-combined-redis redis-cli \
        --tls --cacert /tls/ca.crt ping 2>/dev/null | grep -Fxq PONG &&
        timeout 1s bash -c '</dev/tcp/127.0.0.1/14223' 2>/dev/null; then break; fi
    sleep 1
done
timeout 3s docker exec -e REDISCLI_AUTH="$password" fang-combined-redis redis-cli --tls --cacert /tls/ca.crt ping | grep -Fx PONG
timeout 1s bash -c '</dev/tcp/127.0.0.1/14223'
docker exec fang-combined-redis redis-server --version | tee "$evidence/redis-version.txt"
grep -F 'v=7.2.17 ' "$evidence/redis-version.txt"
docker exec fang-combined-nats nats-server --version | tee "$evidence/nats-version.txt"
grep -Fx 'nats-server: v2.14.11' "$evidence/nats-version.txt"
timeout 120 python3 -I observe.py bazel-bin/combined "$mode" "$evidence"
