#!/usr/bin/env python3
"""Bind stock Axum locked dependencies, shared route fixture and actual ELF copies."""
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
CANDIDATE = "974daeb1ef7d3ab68ea3c85b6af1b844d3971cbe"
BASE = "1d9f740dca1430ea5ce5086a0c7fe2598274ce6e"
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
FIXTURE_SHA256 = "cb0db98513ce055a5f9b2a676d4a73817a91931e904d83d361e1667eed4b6824"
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


def source_pins(scratch):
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
    expected_packages = {"axum":("0.8.9","31b698c5f9a010f6573133b09e0de5408834d0c82f8d7475a89fc1867a71cd90"),
                         "matchit":("0.8.4","47e1ffaa40ddd1f3ed91f717a33c8c0ee23fff369e3aa8772b9605cc1d22f4c3"),
                         "tokio":("1.54.2","f7702d3d4e86c25d85d951165f46c3ca888d603a63ed730268bec62f60d67312")}
    for package,identity in expected_packages.items():
        need([(p["version"],p["checksum"]) for p in locked["package"] if p["name"]==package]==[identity])
    need(scratch.is_absolute() and scratch.name=="radix-axum" and scratch.is_dir() and not scratch.is_symlink()
         and (scratch/"src").is_dir() and not (scratch/"src").is_symlink())
    fixture=read(Path(__file__).with_name("axum_server.rs"),1024*1024)
    need(sha(fixture)==FIXTURE_SHA256 and read(scratch/"src/main.rs",1024*1024)==fixture)
    for name in ("Cargo.lock","Cargo.toml","rust-toolchain.toml"):
        need(record(read(scratch/name,1024*1024))=={k:files[name][k] for k in ("bytes","sha256")})
    return {"original_locked_stock":files,"shared_fixture":record(fixture), "packages":{k:list(v) for k,v in expected_packages.items()}}


def validate_logs(rustc, cargo, build, tree, tests):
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
         and re.search(r"\bmatchit v0\.8\.4(?:[ (\n]|$)", text) is not None
         and re.search(r"\btokio v1\.54\.2(?:[ (\n]|$)", text) is not None
         and "\r" not in text and "\0" not in text)
    lines=tests.splitlines()
    need(lines.count(b"test tests::exact_historical_param_plus_catchall_is_not_compatible ... ok")==1
         and lines.count(b"test tests::common_tables_register_without_conflict ... ok")==1
         and sum(re.fullmatch(rb"test result: ok\. 2 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in [0-9.]+s",line) is not None
                 for line in lines)==1
         and not any(re.match(rb"\s*(?:error(?:\[|:)|fatal:|panic:)",line,re.I) for line in lines))


def elf(data):
    need(len(data) > 64 and data[:7] == b"\x7fELF\x02\x01\x01"
         and data[16:18] in (b"\x02\0", b"\x03\0") and data[18:20] == b"\x3e\0"
         and struct.unpack_from("<Q", data, 24)[0] > 0)


def make_receipt(output, binary, scratch):
    files = source_pins(scratch)
    data = read(binary)
    elf(data)
    retained = output / "axum-native.elf"
    need(not retained.samefile(binary) and read(retained) == data)
    log_names = ("rustc.log", "cargo-version.log", "cargo-build.log", "cargo-tree.log", "cargo-test.log")
    logs = {name: read(output / name, 16 * 1024 * 1024) for name in log_names}
    validate_logs(*logs.values())
    return {"schema": 1, "scope": "stock-axum-locked-library-shared-http-fixture-not-rattle-proof",
            "source": files, "base": BASE, "candidate": CANDIDATE,
            "toolchain": TOOLCHAIN, "axum_version": VERSION,
            "build_command": COMMAND, "cargo_tree_command": TREE_COMMAND,
            "build_exit": 0, "tree_exit": 0, "test_exit":0, "actual_elf": record(data),
            "logs": {name: record(raw) for name, raw in logs.items()},
            "original_published_bytes_equal_installed": True}


def bind(output, binary, published, scratch):
    data = read(published)
    elf(data)
    need(not published.samefile(binary) and read(binary) == data)
    with (output / "axum-native.elf").open("xb") as file:
        file.write(data)
    receipt = make_receipt(output, binary, scratch)
    with (output / "axum-receipt.json").open("x", encoding="utf-8") as file:
        json.dump(receipt, file, sort_keys=True, indent=2)
        file.write("\n")


def verify(output, binary, scratch):
    raw = read(output / "axum-receipt.json", 1024 * 1024)
    receipt = json.loads(raw)
    actual = make_receipt(output, binary, scratch)
    need(raw == (json.dumps(actual, sort_keys=True, indent=2) + "\n").encode() and receipt == actual)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--published", type=Path, required=True)
    parser.add_argument("--scratch",type=Path,required=True)
    args = parser.parse_args()
    bind(args.output, args.binary, args.published,args.scratch)


if __name__ == "__main__":
    main()
