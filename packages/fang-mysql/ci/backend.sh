#!/usr/bin/env bash
# Approved disposable backend only, no production credentials.
set -euo pipefail
umask 077
dir="$RUNNER_TEMP/fang-mysql"
name=fang-mysql-fixture
cleanup() {
  result=$?
  if [ "$result" -ne 0 ]; then
    # Only container state, not logs or environment (which may reveal SQL).
    docker inspect --format='fixture state={{.State.Status}} exit={{.State.ExitCode}}' "$name" 2>/dev/null || true
  fi
  docker rm -f "$name" >/dev/null 2>&1 || true
  sudo rm -rf "$dir"
  exit "$result"
}
trap cleanup EXIT
install -d -m 700 "$dir"
install -d -m 755 "$dir/certs" "$dir/init"
password=$(openssl rand -hex 32)
root_password=$(openssl rand -hex 32)
echo "::add-mask::$password"
echo "::add-mask::$root_password"
printf '%s' "$password" > "$dir/password-client"
printf '%s' "$root_password" > "$dir/password-root"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -sha256 -subj '/CN=Fang CI CA' \
  -addext 'basicConstraints=critical,CA:TRUE' -addext 'keyUsage=critical,keyCertSign,cRLSign' \
  -keyout "$dir/ca.key" -out "$dir/ca.pem" >/dev/null 2>&1
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -sha256 -subj '/CN=Fang Wrong CA' \
  -addext 'basicConstraints=critical,CA:TRUE' -addext 'keyUsage=critical,keyCertSign,cRLSign' \
  -keyout "$dir/wrong.key" -out "$dir/wrong.pem" >/dev/null 2>&1
openssl req -new -newkey rsa:2048 -nodes -sha256 -subj '/CN=localhost' \
  -keyout "$dir/certs/server.key" -out "$dir/server.csr" >/dev/null 2>&1
printf '%s\n' 'subjectAltName=DNS:localhost' 'extendedKeyUsage=serverAuth' \
  'keyUsage=critical,digitalSignature,keyEncipherment' > "$dir/extensions"
openssl x509 -req -in "$dir/server.csr" -CA "$dir/ca.pem" -CAkey "$dir/ca.key" \
  -CAcreateserial -days 1 -sha256 -extfile "$dir/extensions" -out "$dir/certs/server.crt" >/dev/null 2>&1
timeout 90 python3 -I packages/fang-mysql/tests/peer.py "$dir/certs/server.crt" "$dir/certs/server.key" \
  packages/fang-mysql/bazel-bin/peer_test "$dir/ca.pem"
install -m 644 "$dir/ca.pem" "$dir/certs/ca.pem"
chmod 644 "$dir/certs/server.crt"
docker pull --platform linux/amd64 "$IMAGE"
test "$(docker image inspect --format='{{.Architecture}}' "$IMAGE")" = amd64
docker image inspect --format='{{.RepoDigests}}' "$IMAGE"
uid=$(docker run --rm --entrypoint id "$IMAGE" -u mysql)
gid=$(docker run --rm --entrypoint id "$IMAGE" -g mysql)
case "$BACKEND" in
  MySQL)
    printf "CREATE USER 'fang'@'%%' IDENTIFIED WITH caching_sha2_password BY '%s' REQUIRE SSL;\n" "$password" > "$dir/init/user.sql"
    root_env=MYSQL_ROOT_PASSWORD_FILE
    db_env=MYSQL_DATABASE
    extra=()
    server=mysqld
    ;;
  MariaDB)
    printf "CREATE USER 'fang'@'%%' IDENTIFIED VIA caching_sha2_password USING PASSWORD('%s') REQUIRE SSL;\n" "$password" > "$dir/init/user.sql"
    root_env=MARIADB_ROOT_PASSWORD_FILE
    db_env=MARIADB_DATABASE
    extra=(--plugin-load-add=auth_mysql_sha2)
    server=mariadbd
    ;;
  *) exit 1 ;;
esac
printf "GRANT ALL ON fang.* TO 'fang'@'%%';\n" >> "$dir/init/user.sql"
sudo chown "$uid:$gid" "$dir/certs/server.key" "$dir/password-root" "$dir/init/user.sql"
docker run --detach --name "$name" --memory=1g --pids-limit=256 \
  --publish 127.0.0.1:13306:3306 \
  --mount "type=bind,source=$dir/certs,target=/certs,readonly" \
  --mount "type=bind,source=$dir/init,target=/docker-entrypoint-initdb.d,readonly" \
  --mount "type=bind,source=$dir/password-root,target=/root-password,readonly" \
  -e "$root_env=/root-password" -e "$db_env=fang" "$IMAGE" \
  --ssl-ca=/certs/ca.pem --ssl-cert=/certs/server.crt --ssl-key=/certs/server.key \
  --require-secure-transport=ON "${extra[@]}"
docker exec "$name" "$server" --version | tee "$dir/version.txt"
grep -F "$VERSION" "$dir/version.txt" >/dev/null
# A published TCP port can be reached through Docker before the server
# finishes initialization. Wait for a complete protocol-v10 greeting, not
# just successful connect(). No credentials are sent by this readiness peer.
timeout 125 python3 -I - <<'PY'
import socket
import time

def exact(peer, count):
    data = b""
    while len(data) < count:
        part = peer.recv(count - len(data))
        if not part:
            raise OSError("early greeting EOF")
        data += part
    return data

deadline = time.monotonic() + 120
while time.monotonic() < deadline:
    try:
        with socket.create_connection(("127.0.0.1", 13306), timeout=1) as peer:
            peer.settimeout(1)
            header = exact(peer, 4)
            count = int.from_bytes(header[:3], "little")
            if header[3] != 0 or not 40 <= count <= 1024:
                raise OSError("invalid readiness greeting length")
            body = exact(peer, count)
            if body[0] != 10:
                raise OSError("not the ready protocol-v10 daemon")
            # Structural fields are useful on incompatibility, but never
            # print nonce, auth exchange, arbitrary strings or credentials.
            offset = body.index(0, 1) + 1 + 4 + 8 + 1
            floor = int.from_bytes(body[offset:offset+2], "little")
            upper = int.from_bytes(body[offset+5:offset+7], "little")
            auth_len = body[offset+7]
            plugin = body[offset+18+max(13, auth_len-8):].rstrip(b"\0")
            kind = ("native" if plugin == b"mysql_native_password" else
                    "caching_sha2" if plugin == b"caching_sha2_password" else "other")
            print(f"ready protocol-v10: bytes={count} caps={upper:04x}{floor:04x} auth_len={auth_len} plugin_class={kind}")
            break
    except (OSError, ValueError, IndexError):
        time.sleep(0.5)
else:
    raise SystemExit("fixture did not produce a bounded ready greeting")
PY
timeout 90 packages/fang-mysql/bazel-bin/backend_test "$dir/password-client" "$dir/ca.pem" "$dir/wrong.pem" "$VERSION"
timeout 45 packages/fang-mysql/consumer/bazel-bin/fixture "$dir/password-client" "$dir/ca.pem"
