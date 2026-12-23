"""Independently decode the example's OTLP request, using only Python stdlib in CI."""
from pathlib import Path
import sys


def varint(data, pos):
    value = 0
    for bit in range(0, 70, 7):
        assert pos < len(data), "truncated varint"
        byte = data[pos]
        pos += 1
        value |= (byte & 127) << bit
        if not (byte & 128):
            assert value < 2**64
            return value, pos
    raise AssertionError("oversized varint")


def fields(data):
    pos = 0
    result = {}
    while pos < len(data):
        tag, pos = varint(data, pos)
        num, wire = divmod(tag, 8)
        assert num > 0
        if wire == 0:
            value, pos = varint(data, pos)
        elif wire == 2:
            size, pos = varint(data, pos)
            assert size <= len(data) - pos
            value = data[pos:pos + size]
            pos += size
        else:
            assert wire in (1, 5)
            size = 8 if wire == 1 else 4
            assert size <= len(data) - pos
            value = int.from_bytes(data[pos:pos + size], "little")
            pos += size
        result.setdefault((num, wire), []).append(value)
    return result


def one(message, number, wire):
    values = message[number, wire]
    assert len(values) == 1
    return values[0]


def nested(message, number):
    return fields(one(message, number, 2))


def main(path):
    assert 0 < path.stat().st_size <= 65_531
    req = fields(path.read_bytes())
    resource_spans = nested(req, 1)
    service_attr = nested(nested(resource_spans, 1), 1)
    assert one(service_attr, 1, 2) == b"service.name"
    assert one(nested(service_attr, 2), 1, 2) == b"fixture"
    scope_spans = nested(resource_spans, 2)
    assert one(nested(scope_spans, 1), 1, 2) == b"fang-otel"
    spans = [fields(raw) for raw in scope_spans[2, 2]]
    assert len(spans) == 2
    for i, span in enumerate(spans):
        assert one(span, 1, 2) == bytes([1]) * 16
        assert one(span, 2, 2) == bytes([3 + i]) * 8
        assert one(span, 4, 2) == bytes([2 + i]) * 8
        assert one(span, 5, 2) == [b"GET /items/:id", b"POST /upstream"][i]
        assert one(span, 6, 0) == [2, 3][i]
        assert one(span, 7, 1) == [1000, 1100][i]
        assert one(span, 8, 1) == [1300, 1200][i]
        assert one(span, 16, 5) == 1
        assert (3, 2) not in span and (10, 0) not in span
        attr = nested(span, 9)
        assert one(attr, 1, 2) == b"http.response.status_code"
        assert one(nested(attr, 2), 3, 0) == [200, 503][i]
    assert (15, 2) not in spans[0]
    assert one(nested(spans[1], 15), 3, 0) == 2
    assert one(spans[1], 4, 2) == one(spans[0], 2, 2)
    print("OTLP binary fixture: one resource, one scope, two linked spans, typed HTTP status and fixed64 timestamps")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
