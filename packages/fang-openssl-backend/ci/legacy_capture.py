"""Capture the current Fang adapters' actual classical negotiation on loopback.
CPython's CI-only message observation records identifiers, never keys or payloads.
"""
import argparse
import importlib.util
import json
import pathlib
import ssl
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[3]

class Reader:
    def __init__(self, data):
        self.data = memoryview(data)
        self.offset = 0

    def take(self, count):
        assert 0 <= count <= len(self.data) - self.offset, "truncated fixture handshake"
        begin = self.offset
        self.offset += count
        return bytes(self.data[begin:self.offset])

    def number(self, width):
        return int.from_bytes(self.take(width), "big")

    def vector(self, width):
        return Reader(self.take(self.number(width)))

    def done(self):
        return self.offset == len(self.data)

    def numbers(self, width):
        values = []
        while not self.done():
            values.append(self.number(width))
        return values

def extensions(reader):
    values = {}
    if reader.done():
        return values
    ext = reader.vector(2)
    assert reader.done()
    while not ext.done():
        kind = ext.number(2)
        assert kind not in values
        values[kind] = ext.vector(2)
    return values

def list_extension(ext, kind, prefix, width):
    if kind not in ext:
        return []
    reader = ext[kind]
    values = reader.vector(prefix).numbers(width)
    assert reader.done()
    return values

def hello(message, kind):
    reader = Reader(message)
    assert reader.number(1) == kind
    assert reader.number(3) == len(message) - 4
    if kind == 12:
        # TLS 1.2 ECDHE ServerKeyExchange: only its named-curve id.
        curve_type = reader.number(1)
        return {"kind": "server_key_exchange", "named_group": reader.number(2) if curve_type == 3 else None}
    version = reader.number(2)
    reader.take(32)  # random
    reader.vector(1)  # session id
    if kind == 1:
        ciphers = reader.vector(2).numbers(2)
        reader.vector(1)  # compression
        ext = extensions(reader)
        keyshares = []
        if 51 in ext:
            share = ext[51].vector(2)
            while not share.done():
                keyshares.append(share.number(2))
                share.vector(2)  # omit ephemeral key bytes
        alpn = []
        if 16 in ext:
            protocols = ext[16].vector(2)
            while not protocols.done():
                protocol = protocols.vector(1)
                alpn.append(protocol.take(len(protocol.data)).decode("ascii"))
        return {
            "kind": "client_hello", "legacy_version": version, "ciphers": ciphers,
            "extensions": list(ext), "groups": list_extension(ext, 10, 2, 2),
            "signatures": list_extension(ext, 13, 2, 2),
            "signature_algorithms_cert": list_extension(ext, 50, 2, 2),
            "versions": list_extension(ext, 43, 1, 2), "keyshare_groups": keyshares,
            "alpn": alpn,
        }
    cipher = reader.number(2)
    compression = reader.number(1)
    ext = extensions(reader)
    return {"kind": "server_hello", "legacy_version": version,
            "cipher": cipher, "compression": compression,
            "selected_version": ext[43].number(2) if 43 in ext else version,
            "selected_group": ext[51].number(2) if 51 in ext else None}

def recorder(context, observations):
    # CPython 3 on the pinned Ubuntu CI supports the read-only protocol observer.
    # This is not a new Fang API or third-party dependency.
    assert hasattr(context, "_msg_callback"), "CI Python has no TLS message observer"
    def observe(connection, direction, version, content_type, message_type, data):
        del connection, direction, version
        if int(content_type) == 22 and int(message_type) in (1, 2, 12):
            observations.append(hello(data, int(message_type)))
    context._msg_callback = observe

def import_fixture(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def observed(messages):
    assert any(line["kind"] == "client_hello" and line["groups"] for line in messages)
    assert any(line["kind"] == "server_hello" for line in messages)
    assert any(line.get("selected_group") or line.get("named_group") for line in messages)
    return messages

def client_measurement(tls_binary):
    fixture = import_fixture("tls_fixture", ROOT / "packages/fang-tls-openssl/tests/tls_integration.py")
    fixture.binary = tls_binary
    records = []
    with tempfile.TemporaryDirectory() as temp:
        key, cert, ca = fixture.certificate(pathlib.Path(temp), "baseline", "DNS:localhost")
        for version in (ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_3):
            observations = []
            peer = fixture.context(key, cert, version)
            recorder(peer, observations)
            fixture.run(peer, "success", "success", "localhost", ca)
            records.append({"version": version.name, "messages": observed(observations)})
    return records

def server_measurement(https_binary):
    fixture = import_fixture("https_fixture", ROOT / "packages/fang-https-openssl/tests/https_integration.py")
    records = []
    with tempfile.TemporaryDirectory() as temp:
        directory = pathlib.Path(temp)
        root, wrong, chains, keys, expired, fingerprints, invalid = fixture.credentials(directory)
        del wrong
        process = subprocess.Popen([str(https_binary), str(chains[0]), str(keys[0]), str(chains[1]),
                                    str(keys[1]), str(expired), str(root), str(directory / "ca.key"),
                                    *map(str, invalid), "single", "2"],
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            ready = process.stdout.readline()
            assert ready.startswith("READY "), ready
            f = fixture.Fixture(process, int(ready.split()[1]), root)
            original = f.context
            observations = []
            def context(*args, **kwargs):
                ctx = original(*args, **kwargs)
                recorder(ctx, observations)
                return ctx
            f.context = context
            for version, protocol in ((ssl.TLSVersion.TLSv1_2, "TLSv1.2"), (ssl.TLSVersion.TLSv1_3, "TLSv1.3")):
                observations.clear()
                response, fingerprint, alpn, negotiated = f.request(fixture.GET, version=version, alpn=["http/1.1"])
                assert (response, fingerprint, alpn, negotiated) == (fixture.HEALTH, fingerprints[0], "http/1.1", protocol)
                records.append({"version": version.name, "alpn": alpn, "messages": observed(observations.copy())})
            output, _ = process.communicate(timeout=10)
            assert process.returncode == 0 and f.count == 2, output
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
    return records

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tls", required=True, type=pathlib.Path)
    parser.add_argument("--https", required=True, type=pathlib.Path)
    parser.add_argument("--out", required=True, type=pathlib.Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    data = {
        "observer": ssl.OPENSSL_VERSION, "schema": 1,
        "fang_tls_client": client_measurement(args.tls.resolve()),
        "fang_https_server": server_measurement(args.https.resolve()),
    }
    (args.out / "classical-negotiation.json").write_text(json.dumps(data, indent=2) + "\n")
    print(json.dumps(data, indent=2))

if __name__ == "__main__":
    main()
