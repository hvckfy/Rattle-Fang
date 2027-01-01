"""Run all lifecycle scenarios with independent verified TLS and plain TCP clients."""
import hashlib
import http.client
import os
from pathlib import Path
import socket
import ssl
import struct
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from loopback import CHECKSUMS, LARGE, MIB, consume, fixture, head, metadata, require, serve, single
from loopback import TREE_PATHS, TREE_SIZE, tree_headers, tree_transfer


EXPECT = b"Expect: 100-continue\r\n"
FORM = b"Content-Type: multipart/form-data; boundary=example\r\n"
START = b'--example\r\nContent-Disposition: form-data; name="file"; filename="../outside"\r\n\r\n'
CLOSE = b"\r\n--example--\r\n"
ABC = hashlib.sha256(b"abc").hexdigest()


def closed(reader):
    try:
        require(reader.read(1) == b"", "unexpected delivery after cancellation")
    except (ConnectionResetError, ssl.SSLEOFError):
        pass


def saturation(server, staged):
    stats = server.wait(waiting=1, active=1, uploads=staged)
    server.fast()
    server.request("GET", "/private/100m", 503)
    server.request("POST", "/put/raw", 503, fields=EXPECT, wire_length=3)
    require(server.stats()["opened"] == stats["opened"], "slot reused during cleanup")
    return stats


def no_file_descriptors(server):
    # The private root, the deployment and the fixed benchmark subroot stay open.
    server.idle()
    expected = {str(server.root), str(server.tree), str(server.tree / "assets")}
    retained = []
    for entry in Path(f"/proc/{server.process.pid}/fd").iterdir():
        try:
            target = os.readlink(entry)
        except FileNotFoundError:
            continue
        if target in expected:
            retained.append(target)
        else:
            require(not target.startswith(str(server.root.parent) + "/"), "live transfer descriptor", target)
    require(len(retained) == len(expected) and set(retained) == expected, "retained root descriptors", retained)


def cancel_drafts(server):
    before = server.idle()
    for path, prefix, fields, length in (("raw", b"a", b"", 3),
                                         ("form", START + b"a", FORM, len(START) + 3 + len(CLOSE))):
        with server.open("POST", "/put/" + path, fields=EXPECT + fields, wire_length=length) as (conn, reader):
            # Only the acceptance of the opened draft permits this interim response.
            head(reader, 100)
            conn.sendall(prefix)
            server.wait(active=1, uploads=1)
            server.control("cancel")
            closed(reader)
        no_file_descriptors(server)
        require(server.stats()["checks"] == before["checks"], "cancelled draft reached decision")
        for obj in (1, 2):
            require(not (server.root / f"object-{obj}").exists(), "partial draft published")


def failed_linux_write(server):
    before = server.idle()
    payload = b"too large for child"
    checksum = f"X-RF-SHA256: {hashlib.sha256(payload).hexdigest()}\r\n".encode()
    server.request("POST", "/mapped/blob", 500, payload, checksum)
    no_file_descriptors(server)
    after = server.stats()
    require(after["opened"] == before["opened"] + 1 and after["checks"] == before["checks"],
            "partial write was not stopped before the publication decision")
    require(not (server.root / "object-8").exists(), "failed write published")
    # Reuse the one lease and send a different object below the file limit.
    server.request("POST", "/put/raw", 201, b"abc")
    require(server.request("GET", "/private/small", 200)[1] == b"abc", "recovery after short write")
    no_file_descriptors(server)


def confined_reads(server):
    before = server.idle()

    def missing(path):
        for method in ("GET", "HEAD"):
            headers, data = server.request(method, path, 404, fields=b"Range: bytes=0-1\r\n")
            for name in ("ETag", "Content-Range", "Content-Disposition", *CHECKSUMS):
                single(headers, name, None)
            require(b"private-sentinel" not in data, "outside object served")
        no_file_descriptors(server)

    # The fixture recognizes a finite set of raw captures. Exercise aliases
    # only after the actual small object has been published.
    for path in ("/private/%73mall", "/private/../private/small", "/private/%2e%2e%2fsmall",
                 "/private//small", "/private/./small", "/private/small%00", "/private%2Fsmall",
                 "/private/small%5C", "/private/%252e%252e", "/private/" + "a" * 512):
        missing(path)
    # The route still selects object 3. Replace its entry between requests,
    # including a regular file with a second link outside the private root.
    path = "/private/100m"
    name = server.root / "object-3"
    original = name.rename(server.root / "retained")
    outside = server.root.parent / "sentinel"
    outside.write_bytes(b"private-sentinel")
    outside.chmod(0o400)
    missing(path)
    name.symlink_to(outside)
    missing(path)
    name.unlink()
    os.link(outside, name)
    missing(path)
    name.unlink()
    os.mkfifo(name, mode=0o400)
    missing(path)
    name.unlink()
    name.mkdir(mode=0o700)
    missing(path)
    name.rmdir()
    name.write_bytes(b"mutable")
    name.chmod(0o600)
    missing(path)
    name.unlink()
    original.rename(name)
    require(server.idle()["reads"] == before["reads"], "unexpected read from rejected object")
    headers, data = server.request("GET", path, 206, fields=b"Range: bytes=0-1\r\n")
    metadata(headers, '"object-3"', 2, f"bytes 0-1/{100 * MIB}")
    require(data == b"\0\0" and outside.read_bytes() == b"private-sentinel", "restored object")
    no_file_descriptors(server)


def admission(server):
    before = server.idle()
    for path, accepted in (("/put/refuse", False), ("/put/quota", True)):
        with server.open("POST", path, fields=EXPECT, wire_length=3) as (conn, reader):
            require(saturation(server, 0)["opened"] == before["opened"], "opened before grant")
            # No interim or final status until application admission completes.
            conn.settimeout(0.06)
            try:
                require(False, "premature response", conn.recv(1))
            except socket.timeout:
                pass
            finally:
                conn.settimeout(12)
            server.control("go")
            if accepted:
                require(len(head(reader, 100)) == 0, "unexpected interim fields")
                conn.sendall(b"a")
                server.fast()
                conn.sendall(b"bc")
                head(reader, 201)
            else:
                head(reader, 403)
            reader.read(1024)
        after = server.idle()
        require(after["opened"] == before["opened"] + int(accepted), "refusal staged")
    require(after["published"] == before["published"] + 1, "quota admission")
    require(server.request("GET", "/private/memory", 200)[1] == b"abc", "in-memory publication")


def uploads(server):
    root = server.root
    before = server.idle()
    server.request("POST", "/put/raw", 404, b"abc", access=False)
    require(server.stats()["opened"] == before["opened"], "unauthorized staging")
    for body in (b"", b"ab", b"abd", b"abcd"):
        server.request("POST", "/put/raw", 400, body)
        require(not (root / "object-1").exists(), "length or digest failure published")
    with server.open("POST", "/put/raw", b"a", wire_length=3):
        server.wait(uploads=1)
    require(server.idle()["checks"] == before["checks"], "bad input reached final grant")
    require(not (root / "object-1").exists(), "truncated raw upload published")
    server.request("POST", "/put/raw", 201, b"abc")
    server.request("POST", "/put/raw", 500, b"abc")
    require((root / "object-1").read_bytes() == b"abc", "existing immutable entry lost")
    for tail in (b"", CLOSE[:-2], CLOSE + b"bad", b"\r\n--example-\r\n", b"\r\n" + START + b"abc" + CLOSE):
        server.request("POST", "/put/form", 400, START + b"abc" + tail, FORM)
        require(not (root / "object-2").exists(), "bad later part or closing boundary published")
    for invalid in (START.replace(b'name="file"', b'name="text"'), START.replace(b"../outside", b"")):
        server.request("POST", "/put/form", 400, invalid + b"abc" + CLOSE, FORM)
    with server.open("POST", "/put/form", START + b"abc", FORM, wire_length=len(START) + 99):
        server.wait(uploads=1)
    server.idle()
    require(not (root / "object-2").exists(), "truncated multipart upload published")
    body = START + b"abc" + CLOSE
    chunked = b"".join(b"1\r\n" + bytes([value]) + b"\r\n" for value in body) + b"0\r\n\r\n"
    server.request("POST", "/put/form", 201, chunked, FORM, chunked=True)
    require((root / "object-2").read_bytes() == b"abc", "multipart content")
    require(not (root.parent / "outside").exists(), "filename selected destination")
    for obj in (1, 2):
        info = (root / f"object-{obj}").stat()
        require(info.st_nlink == 1 and info.st_mode & 0o7777 == 0o400, "publication mode")
    before = server.idle()
    for path, status in (("fail-write", 500), ("fail-seal", 500), ("discard", 204)):
        server.request("POST", "/put/" + path, status, b"abc")
    after = server.idle()
    require(after["discarded"] == before["discarded"] + 3 and after["published"] == before["published"],
            "failed or discarded memory publication")
    many = bytes(n % 251 for n in range(32771))
    server.request("POST", "/put/many", 201, many)
    require(server.request("GET", "/private/memory", 200)[1] == many, "multi-block transfer")
    with server.open("POST", "/put/withdraw", b"abc") as (_, reader):
        saturation(server, 1)
        server.control("deny")
        server.control("go")
        head(reader, 403)
        reader.read(1024)
    server.control("allow")
    require(server.idle()["discarded"] == after["discarded"] + 1, "withdrawn grant published")
    require(server.request("GET", "/private/memory", 200)[1] == many, "withdrawal changed prior object")


def cancellation(server, prefix="/put/"):
    before = server.idle()
    with server.open("POST", prefix + "write", b"abc") as (conn, _):
        saturation(server, 1)
        # A reset is an unambiguous transport failure, unlike a half-close.
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    server.wait(cancelled=1, active=1, uploads=1)
    saturation(server, 1)
    server.control("go")
    after = server.idle()
    require(after["discarded"] == before["discarded"] + 1 and after["published"] == before["published"],
            "disconnect while writing")
    for path in ("write", "seal", "lost"):
        before = server.idle()
        with server.open("POST", prefix + path, b"abc") as (_, reader):
            locked = saturation(server, 1)
            require(locked["published"] == before["published"] + int(path == "lost"), "wrong commit point")
            if path != "seal":
                server.control("cancel")
            # The seal case expires at the real post-body work deadline.
            closed(reader)
            saturation(server, 1)
            server.control("go")
        after = server.idle()
        require(after["discarded"] == before["discarded"] + int(path != "lost"), "wrong cleanup", path)
        require(after["published"] == locked["published"], "late commit", path)
    require(server.request("GET", "/private/memory", 200)[1] == b"abc", "commit lost with reply")
    with server.open("GET", "/private/stall") as (_, reader):
        head(reader, 200)
        saturation(server, 0)
        server.control("cancel")
        closed(reader)
        saturation(server, 0)
        server.control("go")
    server.idle()


def ranges(server):
    path = "/private/small"
    tag = '"object-1"'
    server.request("GET", path, 404, access=False)
    server.request("GET", path, 404, fields=b"X-Fixture-Access: granted\r\n")
    for extra in (b"", b"Range: bytes=0-0\r\n", b'If-None-Match: "object-7"\r\n'):
        server.request("GET", "/private/oversized", 404, fields=extra)
    headers, data = server.request("GET", path, 200)
    metadata(headers, tag, 3, checksum=ABC)
    single(headers, "Content-Type", "application/octet-stream")
    require(data == b"abc", "full bytes")
    interval = b"Range: bytes=1-\r\n"
    matching = b'If-Range: "object-1"\r\n'
    before = server.idle()["reads"]
    headers, _ = server.request("HEAD", path, 200, fields=matching + interval)
    metadata(headers, tag, 3, checksum=ABC)
    single(headers, "Content-Type", "application/octet-stream")
    for method in ("HEAD", "GET"):
        headers, _ = server.request(method, path, 304, fields=b'If-None-Match: W/"object-1"\r\n' + interval)
        metadata(headers, tag, None, checksum=ABC)
    headers, _ = server.request("GET", path, 416, fields=b"Range: bytes=3-\r\n")
    metadata(headers, tag, 0, "bytes */3", ABC)
    require(server.idle()["reads"] == before, "metadata-only request read a body")
    headers, data = server.request("GET", path, 206, fields=interval + matching)
    metadata(headers, tag, 2, "bytes 1-2/3", ABC)
    require(data == b"bc", "range content")
    for condition in (interval, b'If-Range: "old"\r\n', matching + matching, b'If-Range: W/"object-1"\r\n'):
        headers, data = server.request("GET", path, 200, fields=interval + condition)
        metadata(headers, tag, 3, checksum=ABC)
        require(data == b"abc", "full fallback")
    with server.open("GET", "/private/current") as (_, reader):
        metadata(head(reader, 200), '"object-5"', 8 * MIB)
        require(reader.read(1) == b"A", "original first byte")
        server.wait(waiting=1, active=1)
        server.control("replace")
        (server.root / "object-5").unlink()
        server.control("go")
        consume(reader, 8 * MIB - 1, b"A")
    server.idle()
    fields = b'Range: bytes=5-\r\nIf-Range: "object-5"\r\n'
    headers, data = server.request("GET", "/private/current", 200, fields=fields)
    metadata(headers, '"object-6"', 3)
    require(data == b"new", "replacement snapshot")


def existing_client(server, path, payload=None):
    """The status and checksum rules of a client that predates the readiness adapter."""
    if server.context:
        conn = http.client.HTTPSConnection("127.0.0.1", server.port, context=server.context, timeout=12)
    else:
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=12)
    headers = {"X-Fixture-Access": "granted", "Connection": "close"}
    try:
        if payload is not None:
            headers.update({"Content-Length": str(len(payload)), "Content-Type": "application/octet-stream",
                            "X-RF-SHA256": hashlib.sha256(payload).hexdigest()})
            conn.putrequest("POST", path)
            for name, value in headers.items():
                conn.putheader(name, value)
            conn.endheaders()
            conn.send(payload)
            reply = conn.getresponse()
            require(reply.status == 204 and not reply.read(), "Upload failed", reply.status)
            return None
        conn.request("GET", path, headers=headers)
        reply = conn.getresponse()
        require(reply.status == 200, "Download failed", reply.status)
        data = reply.read()
        require(hashlib.sha256(data).hexdigest() == reply.getheader("X-RF-SHA256"), "Invalid download digest")
        return data
    finally:
        conn.close()


def mapped(server):
    path, stored = "/mapped/blob", server.root / "object-8"
    payload = bytes(n % 251 for n in range(32771))
    digest = hashlib.sha256(payload).hexdigest()

    def declare(value):
        return f"X-RF-SHA256: {value}\r\n".encode()

    before = server.idle()
    server.request("GET", path, 404)
    for fields in (b"", declare(digest[1:]), declare("g" * 64), declare(digest) * 2):
        server.request("POST", path, 400, b"abc", fields)
    require(server.idle()["opened"] == before["opened"], "malformed declaration opened a draft")
    # The size cap and an incomplete body never reach the digest decision.
    server.request("POST", path, 400, payload + b"x", declare(digest))
    with server.open("POST", path, payload[:-1], declare(digest), wire_length=len(payload)):
        server.wait(uploads=1)
    require(server.idle()["checks"] == before["checks"], "malformed body reached the digest decision")
    server.request("POST", path, 422, payload[:-1] + b"x", declare(digest))
    require(server.idle()["checks"] == before["checks"] + 1 and not stored.exists(), "digest mismatch published")

    before = server.idle()
    existing_client(server, path, payload)
    require(stored.read_bytes() == payload, "acknowledged object")
    require(existing_client(server, path) == payload, "retrieved object")
    tag, interval = '"object-8"', b"Range: bytes=32768-\r\n"
    size = len(payload)
    for base, field in (("/mapped/", CHECKSUMS[1]), ("/private/", CHECKSUMS[0])):
        for method, status, length, span, fields, body in (
            ("GET", 200, size, None, b"", payload),
            ("HEAD", 200, size, None, interval, b""),
            ("GET", 206, 3, f"bytes 32768-32770/{size}", interval, payload[-3:]),
            ("GET", 304, None, None, b'If-None-Match: "object-8"\r\n', b""),
            ("GET", 416, 0, f"bytes */{size}", f"Range: bytes={size}-\r\n".encode(), b""),
        ):
            headers, data = server.request(method, base + "blob", status, fields=fields)
            metadata(headers, tag, length, span, digest, field)
            require(data == body, "representation", base, method, status)
    after = server.idle()
    require(after["hashed"] == before["hashed"] + size, "object hashed again")

    # The immutable entry already exists, so this commit fails after a valid digest.
    other = payload[::-1]
    server.request("POST", path, 500, other, declare(hashlib.sha256(other).hexdigest()))
    require(server.idle()["checks"] == after["checks"] + 1, "publication was not attempted")
    require(existing_client(server, path) == payload, "failed commit changed the object")

    before = server.idle()
    for name, status, published, discarded in (("many", 204, 1, 0), ("discard", 204, 0, 1), ("fail-write", 500, 0, 1),
                                               ("fail-seal", 500, 0, 1)):
        headers, _ = server.request("POST", "/mapped/" + name, status, payload if name == "many" else b"abc")
        after = server.idle()
        if status == 204:
            single(headers, "Content-Length", None)
        require(after["published"] == before["published"] + published
                and after["discarded"] == before["discarded"] + discarded, "configured outcome", name)
        before = after
    cancellation(server, "/mapped/")
    before = server.idle()["published"]
    server.request("POST", "/put/many", 201, payload)
    require(server.idle()["published"] == before + 1, "default profile")


def large(server):
    before = server.idle()["reads"]
    headers, _ = server.request("HEAD", "/private/5g", 200, fields=b"Range: bytes=-1\r\n")
    metadata(headers, '"object-4"', LARGE)
    require(server.idle()["reads"] == before, "large HEAD invoked read_at")
    with server.open("GET", "/private/5g") as (_, reader):
        metadata(head(reader, 200), '"object-4"', LARGE)
        time.sleep(0.15)
        server.fast()
        server.request("GET", "/private/100m", 503)
        require(server.stats()["reads"] - before < 256, "slow peer caused excessive read-ahead")
    server.idle()
    headers, data = server.request("GET", "/private/5g", 206, fields=b"Range: bytes=-2\r\n")
    metadata(headers, '"object-4"', 2, f"bytes {LARGE-2}-{LARGE-1}/{LARGE}")
    require(data == b"\0\0", "large seek")
    server.transfer("/private/5g")
    no_file_descriptors(server)


def tree(server):
    # Replacing the bootstrap directory must not change either public route.
    original = server.tree
    server.tree = original.rename(original.parent / "retained-tree")
    original.mkdir(mode=0o700)
    (original / "index.html").write_bytes(b"decoy")
    (original / "index.html").chmod(0o400)

    def request(method, url, status, fields=b""):
        headers, body = server.request(method, url, status, fields=fields, access=False)
        server.idle()
        return headers, body

    def refused(url):
        for method in ("GET", "HEAD"):
            headers, data = request(method, url, 404, b"Range: bytes=0-1\r\n")
            for name in ("ETag", "Location", "Content-Range", "Content-Disposition", *CHECKSUMS):
                single(headers, name, None)
            require(b"fallback" not in data and b"private-sentinel" not in data, "wrong fallback", url)

    reads = server.idle()["reads"]
    for method in ("GET", "HEAD"):
        for directory in ("/tree", "/tree/guide"):
            for query in ("", "?page=1&next=%2Fguide"):
                headers, data = request(method, directory + query, 308)
                single(headers, "Location", directory + "/" + query)
                require(not data, "nonempty redirect")
    for url in ("/trees/index.html", "/tree//guide", "/tree/./index.html", "/tree/../store/object-1",
                "/tree/%2e%2e/store/object-1", "/tree/%252e%252e", "/tree/.hidden", "/tree/%2Egit",
                "/tree/guide%2findex.html", "/tree/guide%5Cindex.html", "/tree/index.html%00",
                "/tree/index.html/", "/tree/index.html/child", "/tree/assets/", "/tree/" + "x" * 256,
                "/tree/assets/oversized.bin", "/private/small", "/tree/guide?x=%0A"):
        refused(url)
    # Fang rejects overlong request lines before routing, with HTTP/1.0.
    for url in ("/tree/" + "a/" * 1022 + "x", "/tree/guide?" + "x" * 2048):
        with server.open("GET", url, access=False) as (_, reader):
            require(reader.readline(256) == b"HTTP/1.0 400 Bad Request\r\n", "request line limit")
    request("POST", "/tree/index.html", 405)
    # A refused lookup, including a failure to open an index or the fallback
    # itself, must never be treated as an ordinary missing URL.
    outside = server.root.parent / "sentinel"
    for name, url in (("bad.txt", "/tree/bad.txt"), ("elsewhere", "/tree/elsewhere/index.html"),
                      ("assets/index.html", "/tree/assets/")):
        path = server.tree / name
        path.symlink_to(server.root if name == "elsewhere" else outside)
        refused(url)
        path.unlink()
    path = server.tree / "bad.txt"
    os.mkfifo(path, mode=0o400)
    refused("/tree/bad.txt")
    path.unlink()
    os.link(outside, path)
    refused("/tree/bad.txt")
    path.unlink()
    path.write_bytes(b"mutable")
    path.chmod(0o600)
    refused("/tree/bad.txt")
    path.unlink()
    fallback = server.tree / "fallback.html"
    retained = fallback.rename(server.tree.parent / "saved-fallback")
    refused("/tree/unknown.bin")
    fallback.symlink_to(outside)
    refused("/tree/unknown.bin")
    fallback.unlink()
    retained.rename(fallback)
    require(server.idle()["reads"] == reads, "redirect or refusal issued a storage read")
    no_file_descriptors(server)

    text = "/tree/assets/hello%20world.txt"
    tags = {}
    for url, mime, expected in (
        ("/tree/", "text/html", b"home"), ("/tree/guide/", "text/html", b"guide"),
        ("/tree/%67uide/index.html?source=other.txt", "text/html", b"guide"),
        ("/tree/unknown.bin", "text/html", b"fallback"),
        ("/tree/object-1", "text/html", b"fallback"), (text, "text/plain", b"hello world"),
    ):
        reads = server.idle()["reads"]
        headers, _ = request("HEAD", url, 200, b"Range: bytes=-1\r\n")
        tag = tree_headers(headers, mime, len(expected))
        require(server.idle()["reads"] == reads, "tree HEAD read a payload", url)
        headers, data = request("GET", url, 200)
        require(tree_headers(headers, mime, len(expected)) == tag and data == expected, "wrong tree version", url)
        require(tags.setdefault(expected, tag) == tag, "validators differ for aliases", url)
    require(len(set(tags.values())) == len(tags), "shared validators for distinct files")
    tag = tags[b"hello world"]
    reads = server.idle()["reads"]
    headers, _ = request("GET", text, 304, f"If-None-Match: {tag}\r\n".encode())
    single(headers, "ETag", tag)
    headers, _ = request("GET", text, 416, b"Range: bytes=11-\r\n")
    single(headers, "Content-Range", "bytes */11")
    require(server.idle()["reads"] == reads, "metadata-only tree response read a payload")
    headers, data = request("GET", text, 206, f"If-Range: {tag}\r\nRange: bytes=6-\r\n".encode())
    require(tree_headers(headers, "text/plain", 5, "bytes 6-10/11") == tag and data == b"world", "text range")
    for url in TREE_PATHS.values():
        headers, data = request("GET", url, 206, b"Range: bytes=-2\r\n")
        tree_headers(headers, "application/octet-stream", 2, f"bytes {TREE_SIZE-2}-{TREE_SIZE-1}/{TREE_SIZE}")
        require(data == b"\0\0", "wrong large range")
    big = TREE_PATHS["tree"]
    with server.open("GET", big, access=False) as (_, reader):
        tree_headers(head(reader, 200), "application/octet-stream", TREE_SIZE)
        server.request("GET", "/private/100m", 503)
        server.fast()
        server.control("cancel")
    no_file_descriptors(server)
    tree_transfer(server, "GET", TREE_PATHS["fixed"])
    no_file_descriptors(server)
    # A trusted operator atomically replaces a name while the old handle is
    # still streaming. No old byte can be combined with the new validator.
    big = "/tree/assets/replace.bin"
    with server.open("GET", big, access=False) as (_, reader):
        old = tree_headers(head(reader, 200), "application/octet-stream", TREE_SIZE)
        replacement = server.tree.parent / "new"
        replacement.write_bytes(b"new")
        replacement.chmod(0o400)
        replacement.replace(server.tree / "assets" / "replace.bin")
        consume(reader, TREE_SIZE)
    no_file_descriptors(server)
    headers, data = request("GET", big, 200, f"If-Range: {old}\r\nRange: bytes=1-\r\n".encode())
    require(tree_headers(headers, "application/octet-stream", 3) != old and data == b"new", "stale tree validator")
    no_file_descriptors(server)


if __name__ == "__main__":
    binary = Path(sys.argv[1]).resolve(strict=True)
    for mode in ("tcp", "tls"):
        with fixture() as files, serve(binary, "ready", mode, files, fault=True) as server:
            failed_linux_write(server)
            print(mode, "failed_linux_write passed", flush=True)
        with fixture() as files, serve(binary, "ready", mode, files) as server:
            original = server.root
            server.root = original.rename(original.parent / "retained-root")
            original.mkdir(mode=0o700)
            for check in (admission, cancel_drafts, uploads, confined_reads, cancellation, ranges, mapped, large, tree):
                check(server)
                require(not any(original.iterdir()), "publication followed the replaced directory name")
                print(mode, check.__name__, "passed", flush=True)
