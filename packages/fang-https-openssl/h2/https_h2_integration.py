"""CI-only independent authenticated TLS and HTTP/2 wire fixture."""
import hashlib
import importlib.util
import pathlib
import select
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import time

PACKAGE = pathlib.Path(__file__).resolve().parents[1]
ROOT = PACKAGE.parents[1]

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result

old = load("existing_https", PACKAGE / "tests/https_integration.py")
h2 = load("independent_h2", ROOT / "tests/http2_wire.py")


def tls_context(ca, offers, version=None):
    ctx = ssl.create_default_context(cafile=str(ca))
    if offers is not None:
        ctx.set_alpn_protocols(offers)
    if version is not None:
        ctx.minimum_version = version
        ctx.maximum_version = version
    return ctx


def open_tls(port, ca, offers, version=None, identity="localhost"):
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    try:
        return tls_context(ca, offers, version).wrap_socket(
            sock, server_hostname=identity, suppress_ragged_eofs=False)
    except BaseException:
        sock.close()
        raise


def begin(sock, settings=b""):
    assert sock.selected_alpn_protocol() == "h2"
    packet = h2.PREFACE + h2.frame(h2.SETTINGS, 0, 0, settings)
    # Application framing deliberately crosses encrypted records/reads.
    sock.sendall(packet[:11])
    sock.sendall(packet[11:24])
    sock.sendall(packet[24:])
    settings_seen = ack_seen = False
    for _ in range(4):
        k, f, stream, payload = h2.receive(sock)
        assert k == h2.SETTINGS and stream == 0
        if f & h2.ACK:
            assert not ack_seen and not payload
            ack_seen = True
        else:
            assert not settings_seen
            settings_seen = True
            h2.send(sock, h2.SETTINGS, h2.ACK, 0)
        if settings_seen and ack_seen:
            return
    raise AssertionError("encrypted H2 settings handshake not completed")


def headers(path, method=b"GET", length=None):
    data = bytes((0x82 if method == b"GET" else 0x83, 0x87))
    data += h2.literal(4, path) + h2.literal(1, b"localhost")
    if length is not None:
        data += h2.literal(28, str(length).encode())
    return data


def request(sock, stream, path, method=b"GET"):
    h2.send(sock, h2.HEADERS, h2.END_HEADERS | h2.END, stream, headers(path, method))
    return h2.collect(sock, [stream])[stream]


def reject(port, ca, offers, *, identity="localhost", strict_tls=False):
    # A missing ALPN extension can complete TLS negotiation, but must never
    # reach H2 dispatch. An incompatible nonempty extension aborts handshake.
    try:
        sock = open_tls(port, ca, offers, identity=identity)
    except (ssl.SSLError, ConnectionResetError):
        return
    with sock:
        assert not strict_tls, "incompatible ALPN or incorrect server identity accepted"
        assert sock.selected_alpn_protocol() is None
        try:
            sock.sendall(h2.PREFACE + h2.frame(h2.SETTINGS, 0, 0))
            data = sock.recv(4096)
        except (ssl.SSLError, BrokenPipeError, ConnectionResetError):
            return
        assert data == b"", "H2 dispatch occurred without negotiated ALPN"


def healthy(sock, sid=1):
    response = request(sock, sid, b"/health")
    assert response["status"] == b"200" and response["body"] == b"healthy"


def reset(sock):
    # The independent client discards transport without a TLS close_notify.
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    sock.close()


def check_trailers(port, root):
    with open_tls(port, root, ["h2"]) as sock:
        begin(sock, h2.setting(1, 0) + h2.setting(4, 0))
        h2.send(sock, h2.HEADERS, h2.END_HEADERS | h2.END, 1, headers(b"/trailer"))
        kind, flags, stream, block = h2.receive(sock)
        assert (kind, flags, stream) == (h2.HEADERS, h2.END_HEADERS, 1)
        assert h2.response_status(block, True, expect_no_length=True) == b"200"
        h2.send(sock, h2.WINDOW, 0, 1, struct.pack("!I", 6))
        assert h2.receive(sock) == (h2.DATA, 0, 1, b"answer")
        kind, flags, stream, block = h2.receive(sock)
        assert (kind, flags, stream) == (h2.HEADERS, h2.END_HEADERS | h2.END, 1)
        assert h2.trailer_fields(block) == [(b"x-result", b"ok")]


def check_cancel(port, root):
    # Observe the callback before reset and its cancellation before closing
    # the connection. A connection drop or a callback timeout cannot pass.
    with open_tls(port, root, ["h2"]) as sock:
        begin(sock)
        h2.send(sock, h2.HEADERS, h2.END_HEADERS | h2.END, 1, headers(b"/cancel"))
        sid = 3
        for expected in (b"started", b"cancelled"):
            end = time.monotonic() + 3
            while time.monotonic() < end:
                reply = request(sock, sid, b"/phase")
                sid += 2
                assert reply["status"] == b"200"
                if reply["body"] == expected:
                    break
                time.sleep(0.02)
            else:
                raise AssertionError(("missing callback transition", expected))
            if expected == b"started":
                h2.send(sock, h2.RST, 0, 1, struct.pack("!I", 8))
        healthy(sock, sid)


def check_server(process, port, root, wrong, first, next_cert):
    for version, label in [(ssl.TLSVersion.TLSv1_2, "TLSv1.2"),
                           (ssl.TLSVersion.TLSv1_3, "TLSv1.3")]:
        for offers in (["h2"], ["h2", "http/1.1"], ["http/1.1", "h2"]):
            with open_tls(port, root, offers, version) as sock:
                assert sock.version() == label
                allowed = {"ECDHE-RSA-AES128-GCM-SHA256", "ECDHE-RSA-AES256-GCM-SHA384",
                           "ECDHE-RSA-CHACHA20-POLY1305", "ECDHE-ECDSA-AES128-GCM-SHA256",
                           "ECDHE-ECDSA-AES256-GCM-SHA384", "ECDHE-ECDSA-CHACHA20-POLY1305"} if version == ssl.TLSVersion.TLSv1_2 else {
                           "TLS_AES_128_GCM_SHA256", "TLS_AES_256_GCM_SHA384", "TLS_CHACHA20_POLY1305_SHA256"}
                assert sock.cipher()[0] in allowed, sock.cipher()
                assert hashlib.sha256(sock.getpeercert(binary_form=True)).digest() == first
                begin(sock)
                healthy(sock)
    # Explicitly offer only a disallowed TLS 1.2 suite, while leaving
    # trusted CA and hostname verification intact. Negotiation must fail.
    bad = tls_context(root, ["h2"], ssl.TLSVersion.TLSv1_2)
    bad.set_ciphers("AES128-SHA")
    with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
        try:
            with bad.wrap_socket(raw, server_hostname="localhost"):
                raise AssertionError("disallowed TLS1.2 suite accepted")
        except ssl.SSLError:
            pass
    for offers in (["http/1.1"], ["h2c"], ["h2-16"], ["example", "http/1.1"]):
        reject(port, root, offers, strict_tls=True)
    reject(port, root, None)
    for ca, identity in ((wrong, "localhost"), (root, "wrong.invalid"), (root, "127.0.0.1")):
        try:
            with open_tls(port, ca, ["h2"], identity=identity):
                raise AssertionError("incorrect CA or identity accepted")
        except ssl.SSLCertVerificationError:
            pass
    with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
        raw.sendall(h2.PREFACE + h2.frame(h2.SETTINGS, 0, 0))
        try:
            answer = raw.recv(4096)
        except ConnectionResetError:
            answer = b""
        assert not answer.startswith(b"\x00\x00") and not answer.startswith(b"HTTP/")
    # One partial TLS handshake cannot monopolize the H2 I/O owner.
    with socket.create_connection(("127.0.0.1", port), timeout=8) as stalled:
        stalled.sendall(b"\x16\x03\x03\x00")
        start = time.monotonic()
        with open_tls(port, root, ["h2"]) as active:
            begin(active)
            healthy(active)
        assert time.monotonic() - start < 3
        # Five-second owner deadline, with scheduler/tick tolerance. A
        # client timeout is not evidence that the owner retired the slot.
        try:
            assert stalled.recv(1) == b""
        except ConnectionResetError:
            pass
        assert 4 < time.monotonic() - start < 8
    check_trailers(port, root)
    check_cancel(port, root)

    parked = open_tls(port, root, ["h2"])
    begin(parked)
    # Zero stream window stalls one response. Another stream still completes.
    with open_tls(port, root, ["h2"]) as flow:
        begin(flow, h2.setting(4, 0))
        h2.send(flow, h2.HEADERS, h2.END_HEADERS | h2.END, 1, headers(b"/large"))
        h2.send(flow, h2.HEADERS, h2.END_HEADERS | h2.END, 3, headers(b"/health"))
        # Open only stream 3; stream 1 DATA before a window is an error.
        h2.send(flow, h2.WINDOW, 0, 3, struct.pack("!I", 32))
        body = bytearray()
        for _ in range(30):
            k, flags, stream, payload = h2.receive(flow)
            if k == h2.DATA:
                assert stream == 3
                body.extend(payload)
                if flags & h2.END:
                    break
        assert body == b"healthy"
        h2.send(flow, h2.RST, 0, 1, struct.pack("!I", 8))
        reset(flow)

    # Real RST after multiplexed activity; subsequent clients still served.
    with open_tls(port, root, ["h2"]) as sock:
        begin(sock)
        sock.sendall(h2.frame(h2.HEADERS, h2.END_HEADERS | h2.END, 1, headers(b"/health"))
                     + h2.frame(h2.HEADERS, h2.END_HEADERS | h2.END, 3, headers(b"/health")))
        answers = h2.collect(sock, [1, 3])
        assert all(r["body"] == b"healthy" and r["status"] == b"200" for r in answers.values())
        reset(sock)
    with open_tls(port, root, ["h2"]) as reload_socket:
        begin(reload_socket)
        reply = request(reload_socket, 1, b"/reload", b"POST")
        assert reply["status"] == b"200" and reply["body"] == b"reloaded"
    healthy(parked) # old established generation remains usable
    parked.close()
    with open_tls(port, root, ["h2"], identity="127.0.0.1") as new:
        assert hashlib.sha256(new.getpeercert(binary_form=True)).digest() == next_cert
        begin(new)
        healthy(new)

    curl = subprocess.run(["/usr/bin/curl", "--version"], capture_output=True, text=True, check=True, timeout=10)
    assert "HTTP2" in curl.stdout
    output = subprocess.run(
        ["/usr/bin/curl", "--http2", "--fail", "--silent", "--show-error", "--noproxy", "*",
         "--cacert", str(root), "--resolve", f"localhost:{port}:127.0.0.1",
         "--write-out", "\n%{http_version}", f"https://localhost:{port}/health"],
        capture_output=True, check=True, timeout=10)
    assert output.stdout == b"healthy\n2", output.stdout

    # Fill all slots with incomplete TLS handshakes; slot 65 is bounded and
    # refuses without parsing. Existing raw H2 pilot tests cover stale tokens.
    held = []
    try:
        for i in range(64):
            raw = socket.create_connection(("127.0.0.1", port), timeout=5)
            raw.sendall(b"\x16\x03\x03\x00")
            held.append(raw)
        time.sleep(0.1)
        with socket.create_connection(("127.0.0.1", port), timeout=2) as extra:
            extra.sendall(b"\x16\x03\x03\x00")
            try:
                assert extra.recv(1) == b""
            except ConnectionResetError:
                pass
    finally:
        for raw in held:
            reset(raw)
    time.sleep(0.1)
    with open_tls(port, root, ["h2"]) as stop:
        begin(stop)
        h2.send(stop, h2.HEADERS, h2.END_HEADERS | h2.END, 1, headers(b"/stop", b"POST"))
        # Stop may send GOAWAY around the authorized completion. Require
        # actual termination and a clean TLS EOF, not ordering across frames.
        for _ in range(30):
            head = stop.recv(4096)
            if not head:
                break
        else:
            raise AssertionError("H2 close did not finish")
    assert process.wait(timeout=10) == 0


def main():
    fixture, native = map(lambda value: str(pathlib.Path(value).resolve()), sys.argv[1:3])
    with tempfile.TemporaryDirectory(prefix="fang-h2-tls-") as temp:
        path = pathlib.Path(temp)
        root, wrong, chains, keys, expired, prints, _ = old.credentials(path)
        # Second immutable generation has an independent DNS + IP SAN.
        ext = path / "ip.ext"
        ext.write_text("basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                       "extendedKeyUsage=serverAuth\nsubjectAltName=DNS:localhost,IP:127.0.0.1\n")
        leaf = path / "leaf-ip.pem"
        old.openssl("x509", "-req", "-in", path / "leaf2.csr", "-CA", root,
                    "-CAkey", path / "ca.key", "-set_serial", "202", "-days", "1",
                    "-extfile", ext, "-out", leaf)
        replacement = path / "chain-ip.pem"
        replacement.write_bytes(leaf.read_bytes() + root.read_bytes())
        next_cert = hashlib.sha256(ssl.PEM_cert_to_DER_cert(leaf.read_text())).digest()
        subprocess.run([native, str(root), str(chains[0]), str(keys[0])], check=True, timeout=90)
        with subprocess.Popen([fixture, str(chains[0]), str(keys[0]), str(replacement),
                               str(keys[1]), str(expired)], stdout=subprocess.PIPE,
                              text=True, restore_signals=True) as process:
            try:
                assert select.select([process.stdout], [], [], 10)[0], "no fixture readiness"
                line = process.stdout.readline()
                assert line.startswith("READY "), line
                port = int(line.split()[1])
                check_server(process, port, root, wrong, prints[0], next_cert)
                print("Independent TLS1.2/1.3, explicit ALPN, verified CA/SAN, handshake deadline, "
                      "reload, multiplexing, trailers, reset cancellation and actual curl HTTP/2")
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=10)


if __name__ == "__main__":
    main()
