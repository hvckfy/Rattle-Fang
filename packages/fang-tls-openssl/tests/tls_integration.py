"""Exercise the proof-enabled wrapper against independently configured TLS peers."""
import os
from pathlib import Path
import socket
import ssl
import struct
import subprocess
import tempfile
import threading
import time

binary = Path("bazel-bin/tls_probe").resolve()

def command(*args):
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)

def certificate(root, name, san):
    ca_key, ca = root / (name + "-ca.key"), root / (name + "-ca.pem")
    key, cert, csr = root / (name + ".key"), root / (name + ".pem"), root / (name + ".csr")
    ext = root / (name + ".ext")
    command("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256",
            "-days", "1", "-subj", f"/CN={name} test root",
            "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign",
            "-keyout", str(ca_key), "-out", str(ca))
    command("openssl", "req", "-new", "-newkey", "rsa:2048", "-nodes",
            "-subj", "/CN=localhost", "-keyout", str(key), "-out", str(csr))
    san_line = f"subjectAltName={san}\n" if san else ""
    ext.write_text(san_line + "basicConstraints=critical,CA:FALSE\n"
                   "keyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n")
    command("openssl", "x509", "-req", "-sha256", "-days", "1",
            "-in", str(csr), "-CA", str(ca), "-CAkey", str(ca_key),
            "-CAcreateserial", "-extfile", str(ext), "-out", str(cert))
    return key, cert, ca

def context(key, cert, version):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = version
    ctx.maximum_version = version
    ctx.load_cert_chain(cert, key)
    return ctx

def listener(small_window=False):
    s = socket.socket()
    if small_window:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    s.bind(("127.0.0.1", 0))
    s.listen(16)
    s.settimeout(4)
    return s

def exact(conn, count):
    data = b""
    while len(data) < count:
        chunk = conn.recv(count - len(data))
        if not chunk:
            raise AssertionError("short peer input")
        data += chunk
    return data

def peer(listener, ctx, action, count, errors):
    for _ in range(count):
        try:
            raw, _ = listener.accept()
            with raw:
                raw.settimeout(4)
                if action == "stall-handshake":
                    time.sleep(1)
                    continue
                if action == "malformed":
                    raw.sendall(b"not TLS\n")
                    continue
                if action == "upgrade":
                    assert exact(raw, 7) == b"upgrade"
                    raw.sendall(b"S")
                try:
                    tls = ctx.wrap_socket(raw, server_side=True)
                except (ssl.SSLError, ConnectionError):
                    if action == "reject":
                        continue
                    raise
                with tls:
                    if action == "reject":
                        raise AssertionError("unexpected accepted TLS peer")
                    if action in ("success", "upgrade"):
                        assert exact(tls, 4) == b"ping"
                        tls.sendall(b"pong")
                    elif action == "bounds":
                        assert exact(tls, 1048577) == b"\x55" * 1048577
                        tls.sendall(b"pong")
                    elif action == "disconnect":
                        os.close(tls.detach())
                    elif action == "clean-eof":
                        try:
                            tls.unwrap()
                        except (ssl.SSLError, ConnectionError):
                            pass  # client closes without a reciprocal alert
                    elif action == "read-timeout":
                        time.sleep(1)
                    elif action == "write-timeout":
                        time.sleep(4)
                    elif action == "write-after-reset":
                        assert exact(tls, 4) == b"ping"
                        with socket.socket(fileno=tls.detach()) as reset:
                            reset.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        except Exception as exc:
            errors.append(exc)
            return

def run(ctx, action, mode, identity, ca, env=None):
    errors = []
    with listener(small_window=action == "write-timeout") as sock:
        address = f"127.0.0.1:{sock.getsockname()[1]}"
        worker = threading.Thread(target=peer, args=(sock, ctx, action, 13 if mode == "cleanup" else 1, errors))
        worker.start()
        if mode == "cleanup":
            with subprocess.Popen([str(binary), mode, address, identity, str(ca)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env) as proc:
                assert proc.stdout.readline() == b"READY\n"
                fd_path = Path(f"/proc/{proc.pid}/fd")
                before = len(list(fd_path.iterdir()))
                proc.stdin.write(b"y")
                proc.stdin.flush()
                assert proc.stdout.readline() == b"DONE\n"
                assert len(list(fd_path.iterdir())) == before, "TLS failure leaked descriptors"
                proc.stdin.write(b"y")
                proc.stdin.flush()
                assert proc.wait(timeout=10) == 0
        else:
            subprocess.run([str(binary), mode, address, identity, str(ca)], check=True, timeout=10, env=env)
        worker.join(timeout=8)
        assert not worker.is_alive(), "peer did not stop"
        if errors:
            raise errors[0]
    print(f"PASS {mode}: {identity} / {action}", flush=True)

if __name__ == "__main__":
    subprocess.run([str(binary), "crypto"], check=True, timeout=10)
    print("PASS SHA-256, RFC 4231 HMAC, PBKDF2-SHA256 vector and random API")
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        key, cert, ca = certificate(root, "trusted", "DNS:localhost,IP:127.0.0.1")
        _, _, other = certificate(root, "untrusted", "DNS:localhost")
        for version in (ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_3):
            ctx = context(key, cert, version)
            run(ctx, "success", "success", "localhost", ca)
            run(ctx, "success", "success", "127.0.0.1", ca)
        ctx = context(key, cert, ssl.TLSVersion.TLSv1_3)
        run(ctx, "upgrade", "upgrade", "localhost", ca)
        run(ctx, "bounds", "bounds", "localhost", ca)
        run(ctx, "reject", "reject", "wrong.example", ca)
        run(ctx, "reject", "reject", "127.0.0.2", ca)
        run(ctx, "reject", "reject", "localhost", other)
        cn_key, cn_cert, cn_ca = certificate(root, "cn-only", None)
        run(context(cn_key, cn_cert, ssl.TLSVersion.TLSv1_3),
            "reject", "reject", "localhost", cn_ca)
        run(ctx, "reject", "reject", "", ca)
        run(ctx, "reject", "reject", "-invalid.example", ca)
        run(ctx, "reject", "cleanup", "wrong.example", ca)
        run(ctx, "stall-handshake", "timeout", "localhost", ca)
        run(ctx, "malformed", "reject", "localhost", ca)
        run(ctx, "disconnect", "disconnect", "localhost", ca)
        run(ctx, "clean-eof", "clean-eof", "localhost", ca)
        run(ctx, "read-timeout", "read-timeout", "localhost", ca)
        run(ctx, "write-timeout", "write-timeout", "localhost", ca)
        run(ctx, "write-after-reset", "write-after-reset", "localhost", ca)
        # OpenSSL 3.0.13 supports these legacy options in automatic system_default
        # configuration. IgnoreUnexpectedEOF is exercised through the C policy
        # unit test because this pinned version does not expose it in SSL_CONF.
        conf = root / "legacy.cnf"
        conf.write_text("openssl_conf = openssl_init\n"
                        "[openssl_init]\nssl_conf = ssl_cfg\n"
                        "[ssl_cfg]\nsystem_default = tls_defaults\n"
                        "[tls_defaults]\nOptions = UnsafeLegacyRenegotiation,UnsafeLegacyServerConnect\n")
        configured = dict(os.environ, OPENSSL_CONF=str(conf))
        run(ctx, "success", "success", "localhost", ca, env=configured)
        run(ctx, "disconnect", "disconnect", "localhost", ca, env=configured)
