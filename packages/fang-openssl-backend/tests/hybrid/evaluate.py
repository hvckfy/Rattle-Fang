"""Evaluate the optional TLS group policy against a verified isolated provider."""

import argparse
import contextlib
import hashlib
from pathlib import Path
import socket
import ssl
import statistics
import subprocess
import tempfile


HERE = Path(__file__).resolve().parent
HYBRID = "X25519MLKEM768"
CLASSICAL = "X25519"
WARMUP = 8
SAMPLES = 128


def build(provider):
    libraries = [provider / "lib" / f"libfang_openssl35_{name}.a" for name in ("ssl", "crypto")]
    for path in [Path(__file__), HERE / "policy.c", HERE.parents[2] / "fang-https-openssl/shim.c",
                 HERE.parents[2] / "fang-tls-openssl/tls_policy.h",
                 HERE.parents[1] / "include/fang_openssl_backend/tls_profile.h", *libraries]:
        with path.open("rb") as source:
            print(path.name, hashlib.file_digest(source, "sha256").hexdigest())
    subprocess.run(["cc", "-O2", "-std=c11", "-Wall", "-Wextra", "-Werror", "-pthread",
                    "-DFANG_OPENSSL_ISOLATED", "-DFANG_HTTPS_H2",
                    "-I", provider / "include", "-I", HERE.parents[1] / "include",
                    HERE / "policy.c", *libraries, "-o", "peer"], check=True, timeout=60)
    elf = subprocess.check_output(["readelf", "-d", "peer"], text=True)
    if "libssl.so" in elf or "libcrypto.so" in elf:
        raise RuntimeError("Shared OpenSSL appeared in the isolated peer")


def credentials():
    def openssl(*args):
        subprocess.run(["openssl", *args], check=True, capture_output=True, timeout=10)

    for ca in ("ca", "untrusted"):
        openssl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                "-nodes", "-days", "1", "-subj", "/CN=" + ca, "-keyout", ca + ".key",
                "-addext", "basicConstraints=critical,CA:TRUE", "-out", ca + ".pem")
    openssl("req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
            "-nodes", "-subj", "/CN=localhost", "-keyout", "leaf.key", "-out", "leaf.csr")
    Path("leaf.ext").write_text("subjectAltName=DNS:localhost\nextendedKeyUsage=serverAuth\n"
                                "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n")
    openssl("x509", "-req", "-in", "leaf.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
            "-CAcreateserial", "-days", "1", "-extfile", "leaf.ext", "-out", "leaf.pem")


@contextlib.contextmanager
def peer(sock, role, mode, result, ca="ca.pem", identity="localhost", measure=False):
    command = ["./peer", role, mode, ca, identity, result, str(WARMUP + SAMPLES if measure else 1)]
    with tempfile.TemporaryFile(mode="w+") as output:
        process = subprocess.Popen(command, stdin=sock, stdout=output)
        sock.close()
        try:
            samples = []
            yield samples
            if process.wait(timeout=15):
                raise RuntimeError(f"Peer failed {command}")
            output.seek(0)
            samples.extend(output.read().splitlines())
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()


def measure_result(rows):
    if len(rows) != WARMUP + SAMPLES + 1 or not rows[-1].startswith("peak_kib "):
        raise ValueError("Incomplete TLS run")
    wall, cpu, sent = zip(*(map(int, row.split()[1:]) for row in rows[WARMUP:-1]))
    return (statistics.median(wall) / 1000, statistics.median(cpu) / 1000,
            statistics.median(sent), int(rows[-1].split()[1]))


def pair(client, server, client_result, server_result=None, *, measure=False, **options):
    server_result = server_result or client_result
    print(client, server, client_result, server_result, flush=True)
    left, right = socket.socketpair()
    with left, right, contextlib.ExitStack() as peers:
        a = peers.enter_context(peer(left, "client", client, client_result, measure=measure, **options))
        b = peers.enter_context(peer(right, "server", server, server_result, measure=measure))
    if measure:
        print("client", measure_result(a), "server", measure_result(b))


def external_client(mode, expected, classical=False):
    """The host SSL stack runs only in the Python process."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_verify_locations(cafile="ca.pem")
    ctx.hostname_checks_common_name = False
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.set_alpn_protocols(["h2"])
    if classical:
        ctx.set_ecdh_curve(CLASSICAL)
    left, right = socket.socketpair()
    with left, right, peer(right, "server", mode, expected):
        left.settimeout(5)
        try:
            connection = ctx.wrap_socket(left, server_hostname="localhost")
        except ssl.SSLError as e:
            if expected != "no-group" or e.reason != "SSLV3_ALERT_HANDSHAKE_FAILURE":
                raise
        else:
            with connection:
                if connection.selected_alpn_protocol() != "h2" or connection.version() != "TLSv1.3":
                    raise RuntimeError("External client protocol mismatch")
                connection.unwrap().close()
    print(ssl.OPENSSL_VERSION, "external client", expected)


def exercise():
    pair("ordinary", "ordinary", CLASSICAL)
    pair("required", "required", HYBRID)
    pair("preferred", "preferred", HYBRID)
    pair("preferred", "required", HYBRID)
    pair("required", "preferred", HYBRID)
    pair("ordinary", "preferred", CLASSICAL)
    pair("preferred", "ordinary", CLASSICAL)
    pair("ordinary", "required", "handshake-alert", "no-group")
    pair("required", "ordinary", "handshake-alert", "no-group")
    for mode in ("preferred", "required"):
        pair("legacy", mode, "protocol-alert", "protocol")
        pair(mode, "legacy", "protocol-alert", "protocol")
    for client, server in (("preferred", "preferred"), ("required", "required"),
                           ("preferred", "ordinary"), ("ordinary", "preferred")):
        pair(client, server, "wrong-name", "identity-alert", identity="wrong.invalid")
        pair(client, server, "wrong-ca", "ca-alert", ca="untrusted.pem")
    left, right = socket.socketpair()
    with left, right, peer(right, "server", "required", "truncated"):
        left.sendall(b"\x16\x03\x03\x00\x10\x01")
        left.shutdown(socket.SHUT_WR)
    print("truncated ClientHello refused")
    external_client("preferred", CLASSICAL, classical=True)
    external_client("required", "no-group", classical=True)
    # Stock OpenSSL 3.0 clients on Ubuntu 24.04 have no hybrid group.
    external_client("required", "no-group" if ssl.OPENSSL_VERSION_INFO[:2] == (3, 0) else HYBRID)
    print("Round medians (wall us, CPU us, TLS bytes sent, peak KiB)")
    for mode in ("control", "required", "required", "control", "control", "required"):
        pair(mode, mode, CLASSICAL if mode == "control" else HYBRID, measure=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("provider", type=Path, help="output of build-provider.sh")
    provider = parser.parse_args().provider.resolve(strict=True)
    with tempfile.TemporaryDirectory() as work, contextlib.chdir(work):
        build(provider)
        credentials()
        exercise()
