#!/usr/bin/env python3
"""Bind unmodified stock Axum's locked source/build log and actual ELF copies."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[2]
CANDIDATE = "a0f1d3e39a83a2166fac3fb3bda1da8a60331d96"
BASE = "fc496a7f169ca639ddc6504baed5336853015b64"
PINS = {
    ".gitignore": "2f7896d1d1365eafb0da03d9fe456fac81408487",
    "Cargo.lock": "52eba64d7fd3b6979fa9620d2048329755cb7b9b",
    "Cargo.toml": "5b86df4195b2ff788468f7b4cdec3191c093ae43",
    "rust-toolchain.toml": "9c4234038e1a31878e10f59bf4eecaf3b0e1fbc7",
    "src/main.rs": "ac39cede2395d1a770b949bb0121f69326691d67",
}
ROOT_NAME = "benchmarks/axum"
TOOLCHAIN = "1.100.1"
VERSION = "0.8.9"
COMMAND = ["cargo", "build", "--release", "--locked"]
TREE_COMMAND = ["cargo", "tree", "--locked"]


def need(ok):
    if not ok:
        raise ValueError("stock Axum source/build/native evidence refused")


def read(path, upper=128 * 1024 * 1024):
    info = path.lstat()
    need(stat.S_ISREG(info.st_mode) and not path.is_symlink() and 0 < info.st_size <= upper)
    return path.read_bytes()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def blob(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def record(data):
    return {"bytes": len(data), "sha256": sha(data)}


def source_pins():
    root = ROOT / ROOT_NAME
    need(root.is_dir() and not root.is_symlink() and (root / "src").is_dir() and not (root / "src").is_symlink())
    for revision in (BASE, CANDIDATE, "HEAD"):
        raw = subprocess.check_output(["git", "-C", str(ROOT), "ls-tree", "-r", "-z", revision, "--", ROOT_NAME])
        expected = {f"100644 blob {sha}\t{ROOT_NAME}/{name}".encode() for name, sha in PINS.items()}
        need(raw.endswith(b"\0") and len(raw.split(b"\0")[:-1]) == len(expected)
             and set(raw.split(b"\0")[:-1]) == expected)
    files = {}
    for name, git_blob in PINS.items():
        data = read(root / name, 1024 * 1024)
        need(blob(data) == git_blob)
        files[name] = {"git_blob": git_blob, **record(data)}
    toolchain = tomllib.loads((root / "rust-toolchain.toml").read_text())["toolchain"]
    need(toolchain == {"channel": TOOLCHAIN, "profile": "minimal"})
    locked = tomllib.loads((root / "Cargo.lock").read_text())
    need([p["version"] for p in locked["package"] if p["name"] == "axum"] == [VERSION])
    return files


def validate_logs(rustc, cargo, build, tree):
    need(re.match(rb"rustc 1\.100\.1 [^\r\n]+\n", rustc) is not None
         and rustc.count(b"\nrelease: 1.100.1\n") == 1
         and rustc.count(b"\nhost: x86_64-unknown-linux-gnu\n") == 1
         and re.fullmatch(rb"cargo 1\.100\.1 [^\r\n]+\n", cargo) is not None)
    lines = build.splitlines()
    # Actual stock Cargo release completion, not a synthetic success footer.
    completed = [i for i, line in enumerate(lines) if re.fullmatch(
        rb"    Finished \x60release\x60 profile \[optimized\] target\(s\) in (?:[0-9]+m )?[0-9]+(?:\.[0-9]+)?s", line)]
    need(completed == [len(lines)-1] and lines and not any(
        re.match(rb"\s*(?:error(?:\[|:)|fatal:|panic:)", line, re.I) for line in lines))
    text = tree.decode("utf-8")
    need(text.startswith("axum-server v0.0.0 (") and re.search(r"\baxum v0\.8\.9(?:[ (\n]|$)", text) is not None
         and "\r" not in text and "\0" not in text)


def elf(data):
    need(len(data) > 64 and data[:7] == b"\x7fELF\x02\x01\x01"
         and data[16:18] in (b"\x02\0", b"\x03\0") and data[18:20] == b"\x3e\0"
         and struct.unpack_from("<Q", data, 24)[0] > 0)


def make_receipt(output, binary):
    files = source_pins()
    data = read(binary)
    elf(data)
    retained = output / "axum-native.elf"
    need(not retained.samefile(binary) and read(retained) == data)
    log_names = ("rustc.log", "cargo-version.log", "cargo-build.log", "cargo-tree.log")
    logs = {name: read(output / name, 16 * 1024 * 1024) for name in log_names}
    validate_logs(*logs.values())
    return {"schema": 1, "scope": "stock-axum-locked-release-not-rattle-proof",
            "source": files, "base": BASE, "candidate": CANDIDATE,
            "toolchain": TOOLCHAIN, "axum_version": VERSION,
            "build_command": COMMAND, "cargo_tree_command": TREE_COMMAND,
            "build_exit": 0, "tree_exit": 0, "actual_elf": record(data),
            "logs": {name: record(raw) for name, raw in logs.items()},
            "original_published_bytes_equal_installed": True}


def bind(output, binary, published):
    data = read(published)
    elf(data)
    need(not published.samefile(binary) and read(binary) == data)
    with (output / "axum-native.elf").open("xb") as file:
        file.write(data)
    receipt = make_receipt(output, binary)
    with (output / "axum-receipt.json").open("x", encoding="utf-8") as file:
        json.dump(receipt, file, sort_keys=True, indent=2)
        file.write("\n")


def verify(output, binary):
    raw = read(output / "axum-receipt.json", 1024 * 1024)
    receipt = json.loads(raw)
    actual = make_receipt(output, binary)
    need(raw == (json.dumps(actual, sort_keys=True, indent=2) + "\n").encode() and receipt == actual)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--published", type=Path, required=True)
    args = parser.parse_args()
    bind(args.output, args.binary, args.published)


if __name__ == "__main__":
    main()
