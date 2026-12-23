#!/usr/bin/env bash
set -euo pipefail
# Do not leave a core containing ephemeral credentials if a test aborts.
ulimit -c 0
image='rabbitmq:4.4.2@sha256:a09aa27ff42770c7d7750ba37f2f162d2aec38cdd993d4bef91a653a3169f557'
docker pull "$image"
test "$(docker image inspect --format='{{.Architecture}}' "$image")" = amd64
docker image inspect --format='{{.RepoDigests}}' "$image" | grep -F 'sha256:a09aa27ff42770c7d7750ba37f2f162d2aec38cdd993d4bef91a653a3169f557'
dir="$(mktemp -d "$RUNNER_TEMP/rabbitmq.XXXXXX")"
cleanup() {
    status=$?
    if [[ "$status" != 0 ]] && docker inspect fang-rabbitmq-fixture >/dev/null 2>&1; then
        docker logs --tail 80 fang-rabbitmq-fixture >&2 || true
    fi
    docker rm -fv fang-rabbitmq-fixture >/dev/null 2>&1 || true
    rm -rf "$dir"
    exit "$status"
}
trap cleanup EXIT
chmod 700 "$dir"
mkdir "$dir/certs"
chmod 755 "$dir/certs"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=Fang RabbitMQ Fixture CA' -keyout "$dir/ca.key" -out "$dir/certs/ca.pem" >/dev/null 2>&1
openssl req -new -newkey rsa:2048 -nodes -subj '/CN=localhost' -keyout "$dir/certs/server.key" -out "$dir/server.csr" >/dev/null 2>&1
printf 'subjectAltName=DNS:localhost,IP:127.0.0.1\nextendedKeyUsage=serverAuth\n' > "$dir/extensions"
openssl x509 -req -in "$dir/server.csr" -CA "$dir/certs/ca.pem" -CAkey "$dir/ca.key" -CAcreateserial -days 1 -extfile "$dir/extensions" -out "$dir/certs/server.pem" >/dev/null 2>&1
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=Untrusted Fixture CA' -keyout "$dir/wrong.key" -out "$dir/wrong.pem" >/dev/null 2>&1
# Disposable certificates only. The container runs as a distinct unprivileged
# UID; its test leaf key must be readable in this private ephemeral bind mount.
chmod 644 "$dir/certs/server.key" "$dir/certs/server.pem" "$dir/certs/ca.pem"
cat > "$dir/rabbitmq.conf" <<'EOF'
listeners.tcp.default = 5672
listeners.ssl.default = 5671
ssl_options.cacertfile = /fixture-certs/ca.pem
ssl_options.certfile = /fixture-certs/server.pem
ssl_options.keyfile = /fixture-certs/server.key
ssl_options.verify = verify_none
ssl_options.fail_if_no_peer_cert = false
heartbeat = 60
EOF
chmod 644 "$dir/rabbitmq.conf"
export FANG_RABBITMQ_TEST_PASSWORD="$(openssl rand -hex 32)"
echo "::add-mask::$FANG_RABBITMQ_TEST_PASSWORD"
# Retain a stopped broker until the EXIT trap so startup failures can be
# distinguished from listener/credential failures. Never dump container env.
broker=fang-rabbitmq-fixture
docker run --detach --name "$broker" --memory=768m --pids-limit=256 \
    --hostname "$broker" \
    --env RABBITMQ_DEFAULT_USER=fang \
    --env "RABBITMQ_DEFAULT_PASS=$FANG_RABBITMQ_TEST_PASSWORD" \
    --env 'RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS=+S 2:2 +A 4' \
    --volume "$dir/certs:/fixture-certs:ro" \
    --volume "$dir/rabbitmq.conf:/etc/rabbitmq/rabbitmq.conf:ro" \
    --publish 127.0.0.1:15672:5672 --publish 127.0.0.1:15671:5671 "$image"

diagnostics() {
    timeout 8s docker exec --user rabbitmq \
        --env 'RABBITMQ_CTL_ERL_ARGS=+S 1:1 +A 1 +SDcpu 1:1 +SDio 1' \
        "$broker" rabbitmq-diagnostics -q "$@"
}
ready=0
for attempt in $(seq 1 50); do
    if [[ "$(docker inspect --format='{{.State.Running}}' "$broker")" != true ]]; then break; fi
    if diagnostics check_running >/dev/null 2>&1; then ready=1; break; fi
    sleep 1
done
if [[ "$ready" != 1 ]]; then
    docker inspect --format='Broker startup: state={{.State.Status}} exit={{.State.ExitCode}} oom={{.State.OOMKilled}}' "$broker" >&2
    exit 1
fi
version="$(diagnostics server_version)"
printf 'Broker version: %s\n' "$version"
test "$version" = 4.4.2
diagnostics listeners
timeout 120s bazel-bin/backend
timeout 90s tls/bazel-bin/backend_tls "$dir/certs/ca.pem" "$dir/wrong.pem"
timeout 90s tests/fang-consumer/bazel-bin/app_example
timeout 30s bazel-bin/backend check-legacy-queue-policy
# All clients have disconnected; container cleanup is unconditional. No
# credentials, private keys or broker data are uploaded as artifacts.
