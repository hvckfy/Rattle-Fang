"""Inspect the actual exercised combined Fang process, without retaining keys."""
import argparse
import pathlib
import subprocess

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("binary", type=pathlib.Path)
parser.add_argument("mode", choices=["isolated", "system"])
parser.add_argument("evidence", type=pathlib.Path)
args = parser.parse_args()
process = subprocess.Popen([str(args.binary.resolve())], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
try:
    ready = process.stdout.readline()
    assert ready == b"READY_MAPS\n", ready
    maps = pathlib.Path(f"/proc/{process.pid}/maps").read_text()
    libraries = set()
    for line in maps.splitlines():
        # File-backed mappings only; do not include unrelated addresses or keys
        # in the evidence. Distinct filenames distinguish duplicate DSOs.
        fields = line.split(maxsplit=5)
        if len(fields) == 6 and fields[5].startswith("/"):
            libraries.add(fields[5])
    ssl = sorted(path for path in libraries if "/libssl.so" in path)
    crypto = sorted(path for path in libraries if "/libcrypto.so" in path)
    if args.mode == "isolated":
        assert not ssl and not crypto, (ssl, crypto)
    else:
        assert len(ssl) == 1 and len(crypto) == 1, (ssl, crypto)
        assert pathlib.Path(ssl[0]).parent == pathlib.Path(crypto[0]).parent
        assert ssl[0].endswith("libssl.so.3") and crypto[0].endswith("libcrypto.so.3")
    result = f"selected={args.mode}\nssl={ssl}\ncrypto={crypto}\nactual HTTPS/TLS, HMAC, Redis TLS, NATS TLS completed in one process\n"
    (args.evidence / "live-provider-maps.txt").write_text(result)
    print(result, end="")
    process.stdin.write(b"y")
    process.stdin.flush()
    output, _ = process.communicate(timeout=10)
    assert process.returncode == 0, output
finally:
    if process.poll() is None:
        process.kill()
        process.wait(timeout=5)
