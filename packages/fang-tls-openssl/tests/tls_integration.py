"""Exercise the proof-enabled wrapper against independently configured TLS peers."""
import os
from pathlib import Path
import socket
import ssl
import subprocess
import tempfile
import threading
import time

binary = Path("bazel-bin/tls_probe").resolve()

def command(*args):
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)

def certificate(root, name, san):
    key, cert = root / (name + ".key"), root / (name + ".pem")
    command("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256",
            "-days", "1", "-subj", "/CN=localhost", "-addext", f"subjectAltName={san}",
            "-addext", "basicConstraints=critical,CA:TRUE", "-keyout", str(key), "-out", str(cert))
    return key, cert

def context(key, cert, version):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = version
    ctx.maximum_version = version
    ctx.load_cert_chain(cert, key)
    return ctx

def listener():
    s = socket.socket()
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
                    elif action == "disconnect":
                        os.close(tls.detach())
                    elif action == "clean-eof":
                        try:
                            tls.unwrap()
                        except (ssl.SSLError, ConnectionError):
                            pass  # client closes without a reciprocal alert
                    elif action == "read-timeout":
                        time.sleep(1)
        except Exception as exc:
            errors.append(exc)
            return

def run(ctx, action, mode, identity, ca):
    errors = []
    with listener() as sock:
        address = f"127.0.0.1:{sock.getsockname()[1]}"
        worker = threading.Thread(target=peer, args=(sock, ctx, action, 12 if mode == "cleanup" else 1, errors))
        worker.start()
        if mode == "cleanup":
            with subprocess.Popen([str(binary), mode, address, identity, str(ca)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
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
            subprocess.run([str(binary), mode, address, identity, str(ca)], check=True, timeout=10)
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
        key, cert = certificate(root, "trusted", "DNS:localhost,IP:127.0.0.1")
        _, other = certificate(root, "untrusted", "DNS:localhost")
        for version in (ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_3):
            ctx = context(key, cert, version)
            run(ctx, "success", "success", "localhost", cert)
            run(ctx, "success", "success", "127.0.0.1", cert)
        ctx = context(key, cert, ssl.TLSVersion.TLSv1_3)
        run(ctx, "upgrade", "upgrade", "localhost", cert)
        run(ctx, "reject", "reject", "wrong.example", cert)
        run(ctx, "reject", "reject", "127.0.0.2", cert)
        run(ctx, "reject", "reject", "localhost", other)
        run(ctx, "reject", "cleanup", "wrong.example", cert)
        run(ctx, "stall-handshake", "timeout", "localhost", cert)
        run(ctx, "malformed", "reject", "localhost", cert)
        run(ctx, "disconnect", "disconnect", "localhost", cert)
        run(ctx, "clean-eof", "clean-eof", "localhost", cert)
        run(ctx, "read-timeout", "read-timeout", "localhost", cert)
