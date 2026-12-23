#!/usr/bin/env bash
set -euo pipefail
image='rabbitmq:4.4.2@sha256:a09aa27ff42770c7d7750ba37f2f162d2aec38cdd993d4bef91a653a3169f557'
docker pull "$image"
test "$(docker image inspect --format='{{.Architecture}}' "$image")" = amd64
docker image inspect --format='{{.RepoDigests}}' "$image" | grep -F 'sha256:a09aa27ff42770c7d7750ba37f2f162d2aec38cdd993d4bef91a653a3169f557'
dir="$(mktemp -d "$RUNNER_TEMP/rabbitmq.XXXXXX")"
trap 'docker rm -f fang-rabbitmq-fixture >/dev/null 2>&1 || true; rm -rf "$dir"' EXIT
chmod 755 "$dir"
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
docker run --detach --rm --name fang-rabbitmq-fixture --memory=768m --pids-limit=256   --hostname fang-rabbitmq-fixture   --env RABBITMQ_DEFAULT_USER=fang --env "RABBITMQ_DEFAULT_PASS=$FANG_RABBITMQ_TEST_PASSWORD"   --env 'RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS=+S 2:2 +A 4'   --volume "$dir/certs:/fixture-certs:ro"   --volume "$dir/rabbitmq.conf:/etc/rabbitmq/rabbitmq.conf:ro"   --publish 127.0.0.1:15672:5672 --publish 127.0.0.1:15671:5671 "$image"
for attempt in $(seq 1 50); do
    if timeout 8s docker exec fang-rabbitmq-fixture rabbitmq-diagnostics -q check_running >/dev/null 2>&1; then break; fi
    sleep 1
done
timeout 15s docker exec fang-rabbitmq-fixture rabbitmq-diagnostics -q check_running
version="$(timeout 15s docker exec fang-rabbitmq-fixture rabbitmq-diagnostics -q server_version)"
printf 'Broker version: %s\n' "$version"
test "$version" = 4.4.2
timeout 15s docker exec fang-rabbitmq-fixture rabbitmq-diagnostics -q listeners
timeout 120s bazel-bin/backend
timeout 90s tls/bazel-bin/backend_tls "$dir/certs/ca.pem" "$dir/wrong.pem"
timeout 90s tests/fang-consumer/bazel-bin/app_example
# All clients have disconnected; container cleanup is unconditional. No
# credentials, private keys or broker data are uploaded as artifacts.
