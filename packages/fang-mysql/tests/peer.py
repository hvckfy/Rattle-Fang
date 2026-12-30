"""Scripted MySQL server for the session retirement checks in peer.rt.

The client selects one script by database name. Each script is served once over
TLS. The client must send exactly the listed requests, then close the session
without another byte, and it must not open a session that no script expects.
"""
import socket
import ssl
import subprocess
import sys

TIMEOUT = 15
CAPABILITIES = 0x00088A08  # connect with database, 4.1, TLS, secure connection, plugin auth
IDLE = bytes.fromhex("00000002000000")
ACTIVE = bytes.fromhex("00000003000000")
DENIED = b"\xff\x26\x04#23000scripted"  # 1062
MALFORMED = b"\x00"
PREPARED = bytes.fromhex("000100000000000000000000")  # statement 1, no columns or parameters
LOST = None  # close without a reply
SILENT = b""  # keep the session open without a reply

BEGIN = (b"\x03START TRANSACTION", ACTIVE)
COMMIT = b"\x03COMMIT"
ROLLBACK = b"\x03ROLLBACK"
PREPARE = b"\x16SELECT 1"
EXECUTE = bytes.fromhex("17010000000001000000")

SCRIPTS = {
    "begin-error": [(BEGIN[0], DENIED)],
    "begin-idle": [(BEGIN[0], IDLE)],
    "prepare-error": [BEGIN, (PREPARE, DENIED)],
    "prepare-lost": [BEGIN, (PREPARE, LOST)],
    "execute-error": [BEGIN, (PREPARE, PREPARED), (EXECUTE, DENIED)],
    "execute-lost": [BEGIN, (PREPARE, PREPARED), (EXECUTE, LOST)],
    "commit-error": [BEGIN, (COMMIT, DENIED)],
    "commit-lost": [BEGIN, (COMMIT, LOST)],
    "commit-silent": [BEGIN, (COMMIT, SILENT)],
    "commit-active": [BEGIN, (COMMIT, ACTIVE)],
    "commit-malformed": [BEGIN, (COMMIT, MALFORMED)],
    "rollback-error": [BEGIN, (ROLLBACK, DENIED)],
    "rollback-lost": [BEGIN, (ROLLBACK, LOST)],
    "rollback-active": [BEGIN, (ROLLBACK, ACTIVE)],
    "committed": [BEGIN, (COMMIT, IDLE)],
}


def exact(stream, count):
    data = b""
    while len(data) < count:
        part = stream.recv(count - len(data))
        if not part:
            raise AssertionError("the client closed the session early")
        data += part
    return data


def receive(stream, sequence):
    header = exact(stream, 4)
    assert header[3] == sequence, "unexpected packet sequence"
    return exact(stream, int.from_bytes(header[:3], "little"))


def send(stream, sequence, body):
    stream.sendall(len(body).to_bytes(3, "little") + bytes([sequence]) + body)


def authenticate(context, connection):
    """Accept any scramble and return the TLS stream and the requested database."""
    send(connection, 0, b"\x0afixture\0" + bytes(4) + b"12345678\0"
         + (CAPABILITIES & 0xFFFF).to_bytes(2, "little") + b"\x2d\x02\x00"
         + (CAPABILITIES >> 16).to_bytes(2, "little") + b"\x15" + bytes(10)
         + b"abcdefghijkl\0caching_sha2_password\0")
    assert len(receive(connection, 1)) == 32, "expected an SSLRequest"
    stream = context.wrap_socket(connection, server_side=True)
    user, rest = receive(stream, 2)[32:].split(b"\0", 1)
    assert user == b"fang" and rest[0] == 32, "unexpected handshake response"
    database = rest[33:].split(b"\0", 1)[0].decode("ascii")
    send(stream, 3, b"\x01\x03")
    send(stream, 4, IDLE)
    assert receive(stream, 0).startswith(b"\x03SET NAMES "), "expected the charset command"
    send(stream, 1, IDLE)
    return stream, database


def expect_close(stream):
    try:
        data = stream.recv(1)
    except TimeoutError:
        raise AssertionError("the client kept the session open") from None
    except OSError:
        return  # closed without close_notify
    assert not data, "the client sent another request"


def serve(context, listener, scripts):
    connection, _ = listener.accept()
    connection.settimeout(TIMEOUT)
    stream, database = authenticate(context, connection)
    with stream:
        for request, reply in scripts.pop(database):
            assert receive(stream, 0) == request, f"unexpected request in {database}"
            if reply is LOST:
                return
            if reply:
                send(stream, 1, reply)
        expect_close(stream)


def main():
    certificate, key, program, ca = sys.argv[1:]
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate, key)
    with socket.create_server(("127.0.0.1", 0)) as listener:
        listener.settimeout(TIMEOUT)
        port = listener.getsockname()[1]
        with subprocess.Popen([program, ca, str(port)]) as client:
            try:
                scripts = dict(SCRIPTS)
                while scripts:
                    serve(context, listener, scripts)
                status = client.wait(TIMEOUT)
            finally:
                client.kill()
        if status:
            raise SystemExit(f"the client checks failed with status {status}")
        listener.setblocking(False)
        try:
            listener.accept()
        except BlockingIOError:
            return
        raise SystemExit("the client opened another session")


if __name__ == "__main__":
    main()
