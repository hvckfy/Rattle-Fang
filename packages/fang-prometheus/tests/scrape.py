"""Run read-only protocol checks against the compiled loopback fixture and pinned Prometheus."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import time
from urllib.parse import urlencode

MAX_BYTES = 1_048_576
TOKEN = "Bearer fang-fixture-token"
JOBS = ("fang_text", "fang_om")


def get(port, path, *, auth=False):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("GET", path, headers={"Authorization": TOKEN} if auth else {})
        resp = conn.getresponse()
        body = resp.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise AssertionError("reply over fixture cap")
        return resp.status, resp.getheader("Content-Type"), body
    finally:
        conn.close()


def until(process, check, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if process.poll() is not None:
            raise AssertionError(f"server exited before readiness: {process.returncode}")
        result = check()
        if result is not None:
            return result
        time.sleep(0.1)
    raise AssertionError("readiness or scrape deadline")


def stop_process(process, stop):
    if process.poll() is None:
        stop()
    try:
        return process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)
        raise AssertionError("server failed to stop")


def fixture_ports(log):
    for line in log.read_text().splitlines():
        if line.startswith("READY "):
            key, data, admin = line.split()
            return int(data), int(admin)
    return None


def query(port, expr):
    status, _, body = get(port, "/api/v1/query?" + urlencode({"query": expr}))
    if status != 200:
        raise OSError("query not ready")
    result = json.loads(body)
    assert result["status"] == "success" and result["data"]["resultType"] == "vector"
    rows = result["data"]["result"]
    by_job = {r["metric"]["job"]: float(r["value"][1]) for r in rows}
    assert len(by_job) == len(rows), "unexpected duplicate per job"
    return by_job


def real_scrape(args, admin_port):
    with socket.socket() as reserve:
        reserve.bind(("127.0.0.1", 0))
        api = reserve.getsockname()[1]
    args.scratch.mkdir(parents=True, exist_ok=True)
    config = args.scratch / "fixture.yml"
    jobs = []
    for job, path, protocol in (
        ("fang_text", "/metrics", "PrometheusText0.0.4"),
        ("fang_om", "/openmetrics", "OpenMetricsText1.0.0"),
    ):
        jobs.append(f"""  - job_name: {job}
    metrics_path: {path}
    scrape_protocols: [{protocol}]
    authorization:
      type: Bearer
      credentials: fang-fixture-token
    static_configs:
      - targets: ["127.0.0.1:{admin_port}"]
""")
    config.write_text("global:\n  scrape_interval: 1s\n  scrape_timeout: 800ms\nscrape_configs:\n" + "".join(jobs))
    with (args.output / "prometheus.log").open("w") as log:
        proc = subprocess.Popen(
            [str(args.prometheus), f"--config.file={config}", f"--storage.tsdb.path={args.scratch / 'data'}",
             f"--web.listen-address=127.0.0.1:{api}", "--storage.tsdb.retention.time=1h"],
            stdout=log, stderr=subprocess.STDOUT, env={**os.environ, "GOMAXPROCS": "2"})
        try:
            def check():
                try:
                    up = query(api, 'up{job=~"fang_.*"}')
                    counts = query(api, 'fang_dispatch_requests_total{pattern="/items/:id",status_class="2xx"}')
                    if up != dict.fromkeys(JOBS, 1.0) or counts != dict.fromkeys(JOBS, 9.0):
                        return None
                    buckets = query(api, 'fang_dispatch_duration_seconds_bucket{pattern="/items/:id",le="+Inf"}')
                    totals = query(api, 'fang_dispatch_duration_seconds_count{pattern="/items/:id"}')
                    sums = query(api, 'fang_dispatch_duration_seconds_sum{pattern="/items/:id"}')
                    assert buckets == totals == counts
                    assert set(sums) == set(JOBS) and all(v >= 0 for v in sums.values())
                    return dict(up=up, counts=counts, inf_buckets=buckets, counts_histogram=totals, sums_seconds=sums)
                except (OSError, http.client.HTTPException):
                    return None
            return until(proc, check)
        finally:
            stop_process(proc, proc.terminate)


def exercise(args, data, admin, report):
    for i in range(8):
        assert get(data, f"/items/private-capture-{i}?private-query=value", auth=True)[0] == 200
    assert [get(data, "/fail")[0] for _ in range(2)] == [500, 500]
    assert get(data, "/encoded/%22")[0] == 200
    assert get(admin, "/metrics")[0] == 403
    text = get(admin, "/metrics", auth=True)
    om = get(admin, "/openmetrics", auth=True)
    assert text[:2] == (200, "text/plain; version=0.0.4; charset=utf-8")
    assert om[:2] == (200, "application/openmetrics-text; version=1.0.0; charset=utf-8")
    assert not text[2].endswith(b"# EOF\n") and om[2].endswith(b"# EOF\n")
    for body, name in [(text[2], "prometheus"), (om[2], "openmetrics")]:
        assert not any(v in body for v in (b"private-capture", b"private-query", b"fang-fixture-token"))
        assert b'pattern="/encoded/%2522"' in body
        assert b'pattern="/items/:id",status_class="2xx"} 8\n' in body
        (args.output / (name + ".txt")).write_bytes(body)
    lint = subprocess.run([str(args.promtool), "check", "metrics"], input=text[2],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20)
    (args.output / "promtool.log").write_bytes(lint.stdout)
    assert lint.returncode == 0
    limited = get(admin, "/limited", auth=True)
    assert (limited[0], limited[2]) == (503, b"Metrics unavailable\n")
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(pool.map(lambda _: get(admin, "/rate", auth=True)[0], range(2)))
        assert statuses == [200, 429]
    # Bounded experiment: data traffic remains serviceable; no assertion about kernel write blocking.
    time.sleep(.02)
    with socket.socket() as slow:
        slow.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
        slow.settimeout(3)
        slow.connect(("127.0.0.1", admin))
        slow.sendall(b"GET /metrics HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer fang-fixture-token\r\nConnection: close\r\n\r\n")
        time.sleep(.05)
        assert get(data, "/items/still-serving")[0] == 200
    time.sleep(.25)
    assert get(admin, "/metrics", auth=True)[0] == 200
    report.update(authorization=403, limited=503, concurrent_rate=statuses, data_isolation=True,
                  text_bytes=len(text[2]), openmetrics_bytes=len(om[2]), promtool_exit=lint.returncode)
    report["real_scrape"] = real_scrape(args, admin)


def main():
    parser = argparse.ArgumentParser()
    for key in ("fixture", "prometheus", "promtool", "output", "scratch"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / "fixture.stdout.log"
    report = {"status": "failed"}
    with path.open("w") as out, (args.output / "fixture.stderr.log").open("w") as err:
        proc = subprocess.Popen([str(args.fixture)], stdin=subprocess.PIPE, stdout=out, stderr=err)
        try:
            data, admin = until(proc, lambda: fixture_ports(path))
            exercise(args, data, admin, report)
            report["status"] = "passed"
        finally:
            try:
                code = stop_process(proc, proc.stdin.close)
                report["fixture_exit"] = code
                assert code == 0
            finally:
                if proc.returncode != 0:
                    report["status"] = "failed"
                (args.output / "report.json").write_text(json.dumps(report, indent=2) + "\n")

if __name__ == "__main__":
    main()
