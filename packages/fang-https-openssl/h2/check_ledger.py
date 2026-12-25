"""Check the exact external contracts in either optional HTTPS variant.

The two packages are alternative targets with the same crate identity. The
ordinary H1 fixture must not gain the six TLS step contracts just because the
repository contains an H2 adapter. Parse full compiler records, not substrings.
"""
import argparse
from pathlib import Path


OLD = (
    ("context", "chain: &[u8], key: &[u8], error: &mut i32", "u64"),
    ("context_close", "handle: u64", "()"),
    ("session", "context: u64, fd: i32, error: &mut i32", "u64"),
    ("session_close", "handle: u64", "()"),
    ("handshake", "handle: u64, timeout_ms: u64", "i32"),
    ("read", "handle: u64, data: &mut [u8], timeout_ms: u64", "i32"),
    ("write", "handle: u64, data: &[u8], timeout_ms: u64", "i32"),
    ("shutdown", "handle: u64, timeout_ms: u64", "i32"),
)
STEPS = (
    ("context_alpn_h2", "chain: &[u8], key: &[u8], error: &mut i32", "u64"),
    ("handshake_step", "handle: u64", "i32"),
    ("read_step", "handle: u64, data: &mut [u8]", "i32"),
    ("write_step", "handle: u64, data: &[u8]", "i32"),
    ("shutdown_step", "handle: u64", "i32"),
    ("pending", "handle: u64", "i32"),
)
HEADER = "this verdict is conditional: the program's MIR keeps `main`'s contract if these axioms hold\n\n"
FOOTER = ("Each also says that what it gives is valid at its type, and that it doesn't exit unless it is unconfined.\n"
          "No theorem covers the executable. It also trusts the backend, the link, libc and all other code in the image.\n")


def block(item):
    short, arguments, result = item
    name = "fang_https_" + short
    types, lifetime = [], 0
    for argument in arguments.split(", "):
        _, ty = argument.split(": ")
        if ty.startswith("&"):
            template = {"&[u8]": "core::slice::RefSlice<'{}, u8>",
                        "&mut [u8]": "core::slice::MutSlice<'{}, u8>",
                        "&mut i32": "&'{} mut i32"}[ty]
            ty = template.format(lifetime)
            lifetime += 1
        types.append(ty)
    result_clause = "" if result == "()" else " -> " + result
    return (f"axiom fang_https_openssl::ffi::{name}, of the symbol `{name}`\n"
            f"    // Its type is `fn({', '.join(types)}) -> {result}`.\n"
            f"    pub safe fn {name}({arguments}){result_clause};")


def verify(raw, rows):
    text = raw.decode("utf-8")
    if not text.startswith(HEADER) or not text.endswith("\n\n" + FOOTER):
        raise ValueError("unexpected conditional verdict envelope")
    actual = text[len(HEADER):-len("\n\n" + FOOTER)].split("\n\n")
    if sorted(actual) != sorted(block(row) for row in rows):
        raise ValueError("foreign name, type, declaration or multiplicity differs")


def controls(raw, rows):
    blocks = [block(row) for row in rows]
    damage = [HEADER + "\n\n".join(fragments) + "\n\n" + FOOTER
              for fragments in [blocks[:-1], blocks + blocks[-1:], blocks + ["axiom extra"]]]
    damage.extend([raw.decode().replace("pub safe fn", "pub unsafe fn", 1),
                   raw.decode().replace(" -> i32`.", " -> i64`.", 1),
                   raw.decode().replace("No theorem covers", "A theorem covers", 1)])
    for item in damage:
        try:
            verify(item.encode(), rows)
        except ValueError:
            continue
        raise AssertionError("corrupt control accepted")
    verify((HEADER + "\n\n".join(reversed(blocks)) + "\n\n" + FOOTER).encode(), rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("profile", choices=["h1", "h2"])
    parser.add_argument("verdict", type=Path)
    args = parser.parse_args()
    rows = OLD if args.profile == "h1" else OLD + STEPS
    raw = args.verdict.read_bytes()
    verify(raw, rows)
    controls(raw, rows)
    print(f"{args.profile}: exact {len(rows)} conditional records")
