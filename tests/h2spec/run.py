"""Run the pinned untouched h2spec suite against a separate Fang loopback server."""

import argparse
import collections
import json
import os
from pathlib import Path
import select
import subprocess
import time
import xml.etree.ElementTree as ET


def ready(process):
    line = bytearray()
    end = time.monotonic() + 10
    while True:
        left = end - time.monotonic()
        if left <= 0 or not select.select([process.stdout], [], [], left)[0]:
            raise RuntimeError("fixture readiness timeout")
        byte = os.read(process.stdout.fileno(), 1)
        if not byte or len(line) > 128:
            raise RuntimeError(f"invalid fixture readiness: {line!r}")
        if byte == b"\n":
            break
        line += byte
    words = bytes(line).split()
    if len(words) != 2 or words[0] != b"READY" or not words[1].isdigit():
        raise RuntimeError(f"invalid fixture readiness: {line!r}")
    port = int(words[1])
    if not 0 < port <= 65535:
        raise RuntimeError("invalid fixture port")
    return port


def execute(args, mode, root):
    report = root / f"{mode}.xml"
    log = root / f"{mode}.log"
    result = {"mode": mode, "exit_code": None, "fixture_exit": None, "error": None}
    with (root / f"{mode}-fixture.stderr").open("wb") as error, log.open("wb") as output:
        with subprocess.Popen([args.fixture], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=error, bufsize=0) as process:
            try:
                port = ready(process)
                command = [args.h2spec, "--host", "127.0.0.1", "--port", str(port),
                           "--path", "/", "--timeout", "2", "--junit-report", str(report)]
                if mode == "strict":
                    command.append("--strict")
                # No selected sections, no TLS, no patches or exclusions.
                run = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT,
                                     timeout=420, check=False)
                result["exit_code"] = run.returncode
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                result["error"] = str(exc)
            finally:
                if process.poll() is None:
                    try:
                        process.stdin.write(b"\n")
                        process.stdin.flush()
                        process.wait(timeout=10)
                    except (OSError, subprocess.TimeoutExpired):
                        process.kill()
                        process.wait(timeout=5)
                result["fixture_exit"] = process.returncode
    return result, report


def ledger(report, inventory, mode):
    expected = {(case["suite"], case["description"]): case for case in inventory
                if mode == "strict" or not case["strict"]}
    if len(expected) != (147 if mode == "strict" else 146):
        raise ValueError("unexpected pinned inventory cardinality")
    root = ET.parse(report).getroot()
    if root.tag != "testsuites":
        raise ValueError("invalid h2spec report root")
    records = []
    observed = set()
    for suite in root.findall("testsuite"):
        cases = suite.findall("testcase")
        counters = collections.Counter()
        for case in cases:
            key = (case.get("package"), case.get("classname"))
            if key not in expected or key in observed or key[0] != suite.get("package"):
                raise ValueError(f"unexpected or duplicate case: {key!r}")
            observed.add(key)
            outcome_tags = [tag for tag in ("failure", "error", "skipped")
                            if case.find(tag) is not None]
            if len(outcome_tags) > 1:
                raise ValueError(f"multiple outcomes: {key!r}")
            tag = outcome_tags[0] if outcome_tags else "passed"
            counters[tag] += 1
            detail = "" if tag == "passed" else "".join(case.find(tag).itertext())
            records.append({**expected[key], "outcome": tag, "detail": detail,
                            "duration_s": case.get("time")})
        if (len(cases) != int(suite.get("tests")) or
                counters["failure"] != int(suite.get("failures")) or
                counters["error"] != int(suite.get("errors")) or
                counters["skipped"] != int(suite.get("skipped"))):
            raise ValueError(f"invalid JUnit totals for {suite.get('package')}")
    if observed != set(expected):
        raise ValueError(f"missing cases: {sorted(set(expected) - observed)!r}")
    return sorted(records, key=lambda case: case["id"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--h2spec", required=True)
    parser.add_argument("--fixture", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    root = Path(args.output).resolve()
    root.mkdir(parents=True, exist_ok=True)
    inventory = json.loads(Path(__file__).with_name("cases.json").read_text())
    all_results = []
    success = True
    for mode in ("default", "strict"):
        result, report = execute(args, mode, root)
        try:
            records = ledger(report, inventory, mode)
            result["cases"] = records
            result["counts"] = dict(collections.Counter(case["outcome"] for case in records))
            print(mode, json.dumps(result["counts"], sort_keys=True), flush=True)
            for case in records:
                if case["outcome"] != "passed":
                    print(f"{mode} {case['id']} {case['outcome']}: {case['description']}", flush=True)
            success &= all(case["outcome"] == "passed" for case in records)
        except (OSError, ET.ParseError, TypeError, ValueError) as exc:
            result["report_error"] = str(exc)
            print(f"{mode} incomplete report: {exc}", flush=True)
            success = False
        success &= result["exit_code"] == 0 and result["fixture_exit"] == 0 and result["error"] is None
        all_results.append(result)
    (root / "ledger.json").write_text(json.dumps(all_results, indent=2, ensure_ascii=False) + "\n")
    if not success:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
