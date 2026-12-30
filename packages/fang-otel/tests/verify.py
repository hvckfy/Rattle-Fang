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
        if bit == 63:
            assert byte <= 1, "oversized varint"
        if not (byte & 128):
            assert value < 2**64 and (bit == 0 or byte != 0), "noncanonical varint"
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


def shape(message, expected):
    # Refuse unknown fields or attributes instead of silently publishing a
    # fixture with an unintended value. The assertion never echoes bytes.
    assert set(message) == set(expected), "unexpected OTLP field inventory"


def verify(data):
    assert 0 < len(data) <= 65_531
    assert b"TraceStateCanaryV8xQ9" not in data, "unexpected discarded vendor state"
    assert b"RestartTraceV8AA" not in data and b"RstrtSpn" not in data, "unexpected unrelated context"
    req = fields(data)
    shape(req, {(1, 2)})
    resource_spans = nested(req, 1)
    shape(resource_spans, {(1, 2), (2, 2)})
    resource = nested(resource_spans, 1)
    shape(resource, {(1, 2)})
    service_attr = nested(resource, 1)
    shape(service_attr, {(1, 2), (2, 2)})
    assert one(service_attr, 1, 2) == b"service.name"
    service_value = nested(service_attr, 2)
    shape(service_value, {(1, 2)})
    assert one(service_value, 1, 2) == b"fixture"
    scope_spans = nested(resource_spans, 2)
    shape(scope_spans, {(1, 2), (2, 2)})
    scope = nested(scope_spans, 1)
    shape(scope, {(1, 2)})
    assert one(scope, 1, 2) == b"fang-otel"
    spans = [fields(raw) for raw in scope_spans[2, 2]]
    assert len(spans) == 2
    for i, span in enumerate(spans):
        expected = {(1, 2), (2, 2), (4, 2), (5, 2), (6, 0), (7, 1), (8, 1), (9, 2), (16, 5)}
        if i == 1:
            expected.add((15, 2))
        shape(span, expected)
        assert one(span, 1, 2) == b"OTelPrivacyTrace"
        assert one(span, 2, 2) == [b"OTelChld", b"OTelClnt"][i]
        assert one(span, 4, 2) == [b"OTelSpan", b"OTelChld"][i]
        assert one(span, 5, 2) == [b"GET /items/:id", b"POST /upstream"][i]
        assert one(span, 6, 0) == [2, 3][i]
        assert one(span, 7, 1) == [1000, 1100][i]
        assert one(span, 8, 1) == [1300, 1200][i]
        assert one(span, 16, 5) == 1
        assert (3, 2) not in span and (10, 0) not in span
        attr = nested(span, 9)
        shape(attr, {(1, 2), (2, 2)})
        assert one(attr, 1, 2) == b"http.response.status_code"
        value = nested(attr, 2)
        shape(value, {(3, 0)})
        assert one(value, 3, 0) == [200, 503][i]
    assert (15, 2) not in spans[0]
    status = nested(spans[1], 15)
    shape(status, {(3, 0)})
    assert one(status, 3, 0) == 2
    assert one(spans[1], 4, 2) == one(spans[0], 2, 2)


def uint(value):
    out = bytearray()
    while value >= 128:
        out.append((value & 127) | 128)
        value >>= 7
    out.append(value)
    return bytes(out)


def blob(number, data):
    return uint((number << 3) | 2) + uint(len(data)) + data


def controls(data):
    # All alterations are made to this synthetic, fixed compiled fixture.
    # No raw user state, credentials or arbitrary trace payload is exercised.
    resource_spans = one(fields(data), 1, 2)
    resource = one(fields(resource_spans), 1, 2)
    scope_spans = one(fields(resource_spans), 2, 2)
    scope = one(fields(scope_spans), 1, 2)
    first, second = fields(scope_spans)[2, 2]
    def wrap(new_resource, new_scope, a, b):
        return blob(1, blob(1, new_resource) + blob(2, blob(1, new_scope) + blob(2, a) + blob(2, b)))
    canaries = [
        data + blob(2, b"synthetic-extra"),
        data + data,
        b"\x8a\x00" + data[1:],  # overlong spelling of field 1 key
        wrap(resource + blob(1, b"synthetic-extra"), scope, first, second),
        wrap(resource, scope + blob(2, b"synthetic-extra"), first, second),
        wrap(resource, scope, first + blob(3, b"synthetic-state"), second),
        wrap(resource, scope, first + blob(3, b"TraceStateCanaryV8xQ9"), second),
        wrap(resource, scope, first + blob(9, b"synthetic-extra"), second),
        wrap(resource, scope, first + blob(5, b"synthetic-extra"), second),
    ]
    for candidate in canaries:
        assert candidate != data
        try:
            verify(candidate)
        except (AssertionError, KeyError, ValueError):
            continue
        raise AssertionError("independent decoder accepted unexpected field or wire encoding")
    return len(canaries)


def main(path):
    data = path.read_bytes()
    verify(data)
    count = controls(data)
    print("OTLP binary fixture: exact field inventories, one resource, one scope, two linked spans, typed HTTP status and fixed64 timestamps")
    print("Independent unexpected-field/wire controls rejected: " + str(count))


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]))
    except (AssertionError, KeyError, ValueError, OSError):
        raise SystemExit("OTLP fixture verification failed") from None
