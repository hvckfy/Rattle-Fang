"""Independent HTTPS clients for the hosted optional server fixture."""
import hashlib
import pathlib
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import warnings

CONNECTIONS = 24


def openssl(*args):
    subprocess.run(["openssl", *map(str, args)], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=15)


def credentials(directory):
    root = directory / "ca.pem"
    root_key = directory / "ca.key"
    wrong = directory / "wrong.pem"
    openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
            "-subj", "/CN=Fang HTTPS CA", "-addext", "basicConstraints=critical,CA:TRUE",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign", "-keyout", root_key, "-out", root)
    openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
            "-subj", "/CN=Wrong CA", "-keyout", directory / "wrong.key", "-out", wrong)
    ext = directory / "leaf.ext"
    ext.write_text("basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                   "extendedKeyUsage=serverAuth\nsubjectAltName=DNS:localhost\n")
    chains, keys, fingerprints = [], [], []
    for i in (1, 2):
        key = directory / f"key{i}.pem"
        leaf = directory / f"leaf{i}.pem"
        csr = directory / f"leaf{i}.csr"
        chain = directory / f"chain{i}.pem"
        openssl("genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", key)
        openssl("req", "-new", "-key", key, "-subj", "/CN=localhost", "-out", csr)
        openssl("x509", "-req", "-in", csr, "-CA", root, "-CAkey", root_key, "-set_serial", str(i),
                "-days", "1", "-extfile", ext, "-out", leaf)
        chain.write_bytes(leaf.read_bytes() + root.read_bytes())
        chains.append(chain)
        keys.append(key)
        fingerprints.append(hashlib.sha256(ssl.PEM_cert_to_DER_cert(leaf.read_text())).digest())
    # Sign a certificate whose validity has already elapsed, using the same leaf
    # key, so rejecting it proves the date check rather than a key mismatch.
    (directory / "index").write_text("")
    (directory / "serial").write_text("1000\n")
    ca_config = directory / "ca.cnf"
    ca_config.write_text(f"[ca]\ndefault_ca=issuer\n[issuer]\ncertificate={root}\nprivate_key={root_key}\n"
                         f"database={directory / 'index'}\nserial={directory / 'serial'}\nnew_certs_dir={directory}\n"
                         "default_md=sha256\npolicy=policy\n[policy]\ncommonName=supplied\n")
    expired = directory / "expired.pem"
    openssl("ca", "-batch", "-config", ca_config, "-in", directory / "leaf1.csr", "-notext",
            "-startdate", "20000101000000Z", "-enddate", "20000102000000Z",
            "-extfile", ext, "-out", expired)
    assert keys[0].read_text().startswith("-----BEGIN PRIVATE KEY-----")
    return root, wrong, chains, keys, expired, fingerprints


class Fixture:
    def __init__(self, process, port, ca):
        self.process, self.port, self.ca = process, port, ca
        self.count = 0

    def tcp(self):
        self.count += 1
        return socket.create_connection(("127.0.0.1", self.port), timeout=5)

    def context(self, version=None, alpn=None, ca=None):
        context = ssl.create_default_context(cafile=str(ca or self.ca))
        if version is not None:
            context.minimum_version = version
            context.maximum_version = version
        if alpn is not None:
            context.set_alpn_protocols(alpn)
        return context

    def request(self, request, *, version=None, alpn=None, identity="localhost", ca=None):
        context = self.context(version, alpn, ca)
        with self.tcp() as raw:
            with context.wrap_socket(raw, server_hostname=identity, suppress_ragged_eofs=False) as tls:
                fingerprint = hashlib.sha256(tls.getpeercert(binary_form=True)).digest()
                selected = tls.selected_alpn_protocol()
                negotiated = tls.version()
                tls.sendall(request)
                response = bytearray()
                while True:
                    data = tls.recv(4096)
                    if not data:
                        break
                    response.extend(data)
                    assert len(response) <= 8192, "unexpected unbounded fixture response"
                # A non-ragged TLS EOF above is required, not just TCP closure.
                return bytes(response), fingerprint, selected, negotiated

    def reject(self, *, version=None, alpn=None, identity="localhost", ca=None, legacy=False):
        context = self.context(version, alpn, ca)
        if legacy:
            context.set_ciphers("DEFAULT:@SECLEVEL=0")
        with self.tcp() as raw:
            try:
                with context.wrap_socket(raw, server_hostname=identity):
                    raise AssertionError("unexpectedly accepted TLS handshake")
            except ssl.SSLError:
                pass

    def plain_rejected(self):
        with self.tcp() as raw:
            raw.sendall(b"GET /health HTTP/1.1\r\nHost:x\r\n\r\n")
            try:
                data = raw.recv(4096)
            except (ConnectionResetError, BrokenPipeError):
                data = b""
            assert not data.startswith(b"HTTP/"), "plaintext fallback"


GET = b"GET /health HTTP/1.1\r\nHost:x\r\n\r\n"
HEALTH = b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Length: 7\r\n\r\nhealthy"
ECHO = b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: 3\r\n\r\nabc"


def exercise(f, first, second, wrong):
    for version, name in [(ssl.TLSVersion.TLSv1_2, "TLSv1.2"), (ssl.TLSVersion.TLSv1_3, "TLSv1.3")]:
        wire, cert, selected, negotiated = f.request(GET, version=version, alpn=["http/1.1"])
        assert (wire, cert, selected, negotiated) == (HEALTH, first, "http/1.1", name)
    wire, _, selected, _ = f.request(GET)
    assert wire == HEALTH and selected is None
    f.reject(alpn=["h2"])
    assert f.request(GET, alpn=["h2", "http/1.1"])[2] == "http/1.1"
    f.plain_rejected()
    f.reject(ca=wrong)
    f.reject(identity="wrong.invalid")
    # OpenSSL normally disables TLS 1.1 at its security level. Explicit client
    # configuration attempts the legacy handshake; the server must reject it.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        f.reject(version=ssl.TLSVersion.TLSv1_1, legacy=True)

    # A slow handshake occupies one of two bounded caller workers, not both.
    with f.tcp() as stalled:
        stalled.sendall(b"\x16\x03\x03\x00")
        start = time.monotonic()
        assert f.request(GET)[0] == HEALTH
        assert time.monotonic() - start < 3, "independent worker stalled by a handshake"
        stalled.settimeout(5)
        try:
            while stalled.recv(1024):
                pass
        except ConnectionResetError:
            pass
        assert time.monotonic() - start < 6, "handshake deadline not enforced"

    assert f.request(b"GET /health HTTP/1.1\r\n\r\n")[0].startswith(b"HTTP/1.0 400")
    assert f.request(b"POST /echo HTTP/1.1\r\nHost:x\r\nContent-Length: 3\r\n\r\nabc")[0] == ECHO
    assert f.request(b"POST /echo HTTP/1.1\r\nHost:x\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n0\r\n\r\n")[0] == ECHO
    assert f.request(b"POST /echo HTTP/1.1\r\nHost:x\r\nContent-Length: 65\r\n\r\n")[0].startswith(b"HTTP/1.0 413")
    assert f.request(b"POST /read-stream HTTP/1.1\r\nHost:x\r\nContent-Length: 1\r\n\r\na")[0].startswith(b"HTTP/1.0 501")
    assert f.request(b"GET /write-stream HTTP/1.1\r\nHost:x\r\n\r\n")[0].startswith(b"HTTP/1.0 501")
    head = f.request(b"HEAD /health HTTP/1.1\r\nHost:x\r\n\r\n")[0]
    assert head == b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n"
    wire, cert, _, _ = f.request(b"POST /bad-reload HTTP/1.1\r\nHost:x\r\nContent-Length: 0\r\n\r\n")
    assert wire.endswith(b"\r\n\r\nretained") and cert == first
    assert f.request(GET)[1] == first
    wire, cert, _, _ = f.request(b"POST /reload HTTP/1.1\r\nHost:x\r\nContent-Length: 0\r\n\r\n")
    # The live session pins the old context while its handler publishes the new one.
    assert wire.endswith(b"\r\n\r\nreloaded") and cert == first
    assert f.request(GET)[:2] == (HEALTH, second)
    wire = f.request(b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n")[0]
    assert wire.startswith(b"HTTP/") and b" 200 " not in wire
    assert f.request(GET + GET)[0] == HEALTH, "unsupported persistence unexpectedly served a second request"


def main(executable):
    with tempfile.TemporaryDirectory() as temporary:
        directory = pathlib.Path(temporary)
        root, wrong, chains, keys, expired, fingerprints = credentials(directory)
        process = subprocess.Popen([executable, str(chains[0]), str(keys[0]), str(chains[1]),
                                    str(keys[1]), str(expired), str(CONNECTIONS)],
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            # The entire test process is also bounded by its hosted job timeout.
            ready = process.stdout.readline()
            assert ready.startswith("READY "), ready
            f = Fixture(process, int(ready.split()[1]), root)
            exercise(f, *fingerprints, wrong)
            assert f.count == CONNECTIONS, (f.count, CONNECTIONS)
            output, _ = process.communicate(timeout=10)
            print(output, end="")
            assert process.returncode == 0
            print(f"{f.count} actual HTTPS connections passed")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)


if __name__ == "__main__":
    main(sys.argv[1])
