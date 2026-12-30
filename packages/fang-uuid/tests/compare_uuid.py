"""Compare the independently built consumer against Python's standard UUID codec."""
import subprocess
import sys
import uuid


def main():
    result = subprocess.run(
        [sys.argv[1]], check=True, stdout=subprocess.PIPE, text=True, timeout=30
    )
    lines = result.stdout.splitlines()
    if len(lines) != 256:
        raise AssertionError(f"expected 256 fixture rows, received {len(lines)}")
    labels = {
        uuid.RESERVED_NCS: "ncs",
        uuid.RFC_4122: "rfc",
        uuid.RESERVED_MICROSOFT: "microsoft",
        uuid.RESERVED_FUTURE: "reserved",
    }
    for seed, line in enumerate(lines):
        raw = bytes((seed + index * 17) % 256 for index in range(16))
        expected = uuid.UUID(bytes=raw)
        variant = labels[expected.variant]
        version = expected.version if expected.version is not None else 256
        actual = line.split()
        wanted = [str(seed), str(expected), variant, str(raw[6] >> 4), str(version)] + [str(expected)] * 4
        if actual != wanted:
            raise AssertionError(f"fixture row {seed}: {actual!r} != {wanted!r}")
        for canonical in [actual[1], *actual[5:]]:
            if uuid.UUID(canonical).bytes != raw:
                raise AssertionError(f"fixture row {seed}: byte order differs")
    print("256 independent UUID byte/text/variant/version fixtures and 1024 compatibility-form byte/canonical checks passed")


if __name__ == "__main__":
    main()
