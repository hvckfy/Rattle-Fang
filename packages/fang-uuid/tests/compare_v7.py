"""Independent RFC 9562 positional-bit oracle (Python standard library only)."""
import subprocess
import sys
import uuid


def fields():
    yield 0, 0, 0
    yield 1645557742000, 0xCC3, 0x18C4DC0C0C07398F
    yield (1 << 48) - 1, (1 << 12) - 1, (1 << 62) - 1
    yield from ((1 << bit, 0, 0) for bit in range(48))
    yield from ((0, 1 << bit, 0) for bit in range(12))
    yield from ((0, 0, 1 << bit) for bit in range(62))
    yield from ((n * 0x00FD03040506, n * 13, n * 0x0011223344556677)
                for n in range(256))


def main():
    wanted = list(fields())
    run = subprocess.run([sys.argv[1]], check=True, stdout=subprocess.PIPE,
                         text=True, timeout=30)
    actual = run.stdout.splitlines()
    if len(actual) != len(wanted):
        raise AssertionError("incorrect number of UUIDv7 rows")
    for line, (unix_ms, rand_a, rand_b) in zip(actual, wanted):
        assert 0 <= unix_ms < 1 << 48
        assert 0 <= rand_a < 1 << 12
        assert 0 <= rand_b < 1 << 62
        raw = (unix_ms << 80) | (7 << 76) | (rand_a << 64) | (2 << 62) | rand_b
        expected = uuid.UUID(int=raw)
        assert expected.version == 7 and expected.variant == uuid.RFC_4122
        cols = line.split()
        assert cols == [str(unix_ms), str(rand_a), str(rand_b), str(expected), str(unix_ms)]
        assert uuid.UUID(cols[3]).int == raw
    print(f"{len(wanted)} independent deterministic UUIDv7 layouts and decoded timestamps passed")


if __name__ == "__main__":
    main()
