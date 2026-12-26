#!/usr/bin/env python3
"""Separate, bounded #565 owner/queue observation. No production attribution."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import run
import rss_measure as prior
import rss_observe as proc

PHASES = ("idle-listener-ready", "post-warm", "active-client-window-1",
          "active-client-window-2", "post-drain", "quiescent-1s")
CELLS = prior.CELLS[:3]
ARMS = ("base-U0", "owned-U0", "observed-I0",
        "base-U1", "owned-U1", "observed-I1")
IMAGE = {arm: arm.split("-")[0] for arm in ARMS}
REPS = 2
SNAP_LIMIT = 8192
OWNER_FIELDS = ("sequence", "queued", "capacity", "submitted", "taken", "max_queued",
                "completed", "checkpoint", "failed", "closed", "job_size", "job_align",
                "sender_size", "sender_align", "response_size", "body_size")
# All rows and refusal reasons retained, even the never-ranking 8k cohort.
# Original 512-client cohort/wire/generator shape are unchanged.
MAX_SUBMISSIONS = 1_000_000
BODY_BYTES = 27
NETNS_NAME = "fang-565-passive-owner-residency"


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def json_write(path, data):
    path.write_text(json.dumps(data, sort_keys=True, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def strict_json(data):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            need(key not in result, "duplicate JSON key")
            result[key] = value
        return result
    def reject_constant(_):
        raise ValueError("nonfinite JSON constant")
    return json.loads(data, object_pairs_hook=unique, parse_constant=reject_constant)


def read_json(path, cap=64 * (1 << 20)):
    return strict_json(proc.read_bounded(path, cap))


NET_META=("FANG_RESEARCH_INIT_NET_NS","FANG_RESEARCH_EXPECT_NET_NS","FANG_RESEARCH_UID","FANG_RESEARCH_GID")
CAPS=("CapPrm","CapEff","CapAmb")


def net_need(ok):
    need(ok,"fixed passive owner network isolation evidence refused")


def validate_process_network(initial,expected,current,uid,gid,credentials,capabilities):
    net_need(all(type(v) is str and re.fullmatch(r"net:\[[1-9][0-9]*\]",v) is not None
             for v in (initial,expected,current)) and current==expected and current!=initial)
    net_need(type(uid) is int and uid>0 and type(gid) is int and gid>0
         and type(credentials) is tuple and len(credentials)==4
         and all(type(v) is int for v in credentials) and credentials==(uid,uid,gid,gid)
         and type(capabilities) is dict and set(capabilities)==set(CAPS)
         and all(v=="0000000000000000" for v in capabilities.values()))
    return {"network_namespace":current,"init_network_namespace":initial,
            "runner_uid":uid,"runner_gid":gid,
            "capabilities":capabilities,"no_permitted_effective_ambient_caps":True}

def validate_network(initial,expected,current,links,routes4,routes6,uid,gid,credentials,capabilities):
    process=validate_process_network(initial,expected,current,uid,gid,credentials,capabilities)
    net_need(type(links) is list and len(links)==1 and type(links[0]) is dict
         and links[0].get("ifname")=="lo" and type(links[0].get("flags")) is list
         and all(type(v) is str for v in links[0]["flags"])
         and {"UP","LOOPBACK"}<=set(links[0]["flags"]) and routes4==[] and routes6==[])
    # Only the single validated loopback's flags, no addresses or unrelated host data.
    return {"process":process,"namespace_name":NETNS_NAME,"loopback_only":True,
            "links":[{"ifname":"lo","flags":sorted(links[0]["flags"])}],
            "nonlocal_routes4":routes4,"nonlocal_routes6":routes6}

def expected_net_values():
    initial,expected,uid,gid=[os.environ[k] for k in NET_META]
    net_need(all(re.fullmatch(r"[1-9][0-9]*",v) is not None for v in (uid,gid)))
    return initial,expected,int(uid),int(gid)

def status_caps(status):
    pairs=re.findall(r"(?m)^(CapPrm|CapEff|CapAmb):[ \t]+([0-9a-f]{16})$",status)
    net_need(len(pairs)==len({k for k,_ in pairs})==3)
    return dict(pairs)

def process_witness(pid=None):
    initial,expected,uid,gid=expected_net_values()
    if pid is None:
        root=Path("/proc/self")
        credentials=(os.getuid(),os.geteuid(),os.getgid(),os.getegid())
        status=root.joinpath("status").read_text()
    else:
        net_need(type(pid) is int and pid>0)
        root=Path(f"/proc/{pid}")
        status=root.joinpath("status").read_text()
        pairs=re.findall(r"(?m)^(Uid|Gid):[ \t]+([0-9]+)[ \t]+([0-9]+)[ \t]+([0-9]+)[ \t]+([0-9]+)$",status)
        net_need(len(pairs)==len({p[0] for p in pairs})==2)
        identities={p[0]:tuple(int(x) for x in p[1:]) for p in pairs}
        net_need(identities=={"Uid":(uid,uid,uid,uid),"Gid":(gid,gid,gid,gid)})
        credentials=identities["Uid"][:2]+identities["Gid"][:2]
    current=os.readlink(root/"ns/net")
    return validate_process_network(initial,expected,current,uid,gid,credentials,status_caps(status))

def network_observation(output,init_cgroup_ns):
    initial,expected,uid,gid=expected_net_values()
    process=process_witness()
    links=strict_json(subprocess.check_output(["ip","-j","link","show"],timeout=10))
    routes4=strict_json(subprocess.check_output(["ip","-4","-j","route","show"],timeout=10))
    routes6=strict_json(subprocess.check_output(["ip","-6","-j","route","show"],timeout=10))
    network=validate_network(initial,expected,process["network_namespace"],links,routes4,routes6,uid,gid,
                             (os.getuid(),os.geteuid(),os.getgid(),os.getegid()),process["capabilities"])
    prep_path=output/"network-preparation.json"
    prep=read_json(prep_path,1024*1024)
    net_need(prep=={"schema":"fang-565-passive-network-preparation-v1.1",
                "research_commit":os.environ["GITHUB_SHA"],"run_id":os.environ["GITHUB_RUN_ID"],
                "attempt":os.environ["GITHUB_RUN_ATTEMPT"],"namespace_name":NETNS_NAME,
                "init_cgroup_ns":init_cgroup_ns,"init_network_namespace":initial,
                "network_namespace":expected,"uid":uid,"gid":gid,"prepared":True}
         and type(prep["uid"]) is int and type(prep["gid"]) is int and prep["prepared"] is True)
    return {**network,"network_preparation_sha256":prior.digest(prep_path)}

def bound_network(pid):
    parent=process_witness()
    server=process_witness(pid)
    net_need(parent==server)
    return {"parent":parent,"server":server}


def validate_row_network(row):
    initial,expected,uid,gid=expected_net_values()
    process=validate_process_network(initial,expected,expected,uid,gid,
                                     (uid,uid,gid,gid),{k:"0000000000000000" for k in CAPS})
    pair={"parent":process,"server":process}
    net_need(row["server_network_witness_before"]==row["server_network_witness_after"]==pair
             and row["warmup_tcp"]["network_before"]==row["warmup_tcp"]["network_after"]==pair
             and row["tcp"]["network_before"]==row["tcp"]["network_after"]==pair)
    return process["network_namespace"]


def queue_capacity(peak, size):
    need(type(peak) is int and 0 <= peak <= 1023 and type(size) is int and size > 1,
         "wrong bounded fixture queue layout")
    if peak == 0:
        return 0
    cap = 4 if size <= 1024 else 1
    while cap < peak:
        cap *= 2
    return cap


def arm_mode(arm):
    need(arm in ARMS, "wrong named diagnostic arm")
    return arm.endswith("1"), arm.startswith("observed-")


def schedule():
    # Complete same-rate blocks with mirror order and rotated cell order.
    # No retry, rate adjustment or outlier filtering.
    for rep in range(1, REPS + 1):
        order = ARMS if rep == 1 else tuple(reversed(ARMS))
        cells = CELLS if rep == 1 else tuple(reversed(CELLS))
        for cell in cells:
            for arm in order:
                yield rep, cell, arm


def parse_owner(line, sequence, maximum):
    need(type(line) is str and len(line) <= 1024 and
         re.fullmatch(r"RSS-OWNER 1 (?:0|[1-9][0-9]{0,6})(?: (?:0|[1-9][0-9]{0,6})){15}", line)
         is not None, "malformed fixed owner receipt")
    row = dict(zip(OWNER_FIELDS, map(int, line.split()[2:])))
    need(row["sequence"] == sequence and 1 <= sequence <= 6, "wrong owner receipt sequence")
    need(row["failed"] == row["closed"] == 0, "observed fixture failed or was closed")
    for size, align in ((row["job_size"], row["job_align"]), (row["sender_size"], row["sender_align"])):
        need(0 < size <= 65536 and 0 < align <= 4096 and align & (align - 1) == 0
             and size % align == 0, "invalid actual fixture type layout")
    need(row["job_size"] >= row["sender_size"] and 0 < row["response_size"] <= 65536
         and row["body_size"] == BODY_BYTES, "invalid actual fixture layout/body size")
    need(0 <= row["queued"] <= row["max_queued"] <= 1023
         and row["capacity"] == queue_capacity(row["max_queued"], row["job_size"])
         and row["queued"] == row["submitted"] - row["taken"]
         and 0 <= row["completed"] <= row["taken"] <= row["submitted"] <= min(maximum, MAX_SUBMISSIONS)
         and row["taken"] - row["completed"] in (0, 1)
         and ((row["checkpoint"] == 0) == (row["taken"] == row["completed"]))
         and 0 <= row["checkpoint"] <= 4, "incoherent queue/producer checkpoint")
    # Requested storage is not allocator class or resident bytes. Phase4 means
    # append succeeded; publish may already move the Response into the Cell.
    return row | {
        "requested_queue_slot_bytes_not_rss": row["capacity"] * row["job_size"],
        "queued_job_type_bytes_not_initialized_or_rss": row["queued"] * row["job_size"],
        "queued_response_body_bytes_source_bound": 0,
        "last_producer_append_checkpoint_bytes_not_current_owner":
            BODY_BYTES if row["checkpoint"] == 4 else 0,
        "successful_published_body_bytes_cumulative": row["completed"] * BODY_BYTES,
        "taken_not_yet_successful_finish_receipt": row["taken"] - row["completed"],
        "actual_receiver_charge_count": None, "actual_receiver_charge_bytes": None,
        "actual_body_header_wire_allocator_capacities": None,
        "scope": "application FIFO and last producer checkpoint only; no live receiver/last owner proof",
    }


def stdout_lines(path):
    raw = proc.read_bounded(path, SNAP_LIMIT)
    need(raw.isascii() and all(32 <= x <= 126 or x == 10 for x in raw), "noncanonical fixture stdout")
    # A writer may have appended a partial last line while we read; do
    # not parse it. The bounded wait below requires a full LF record.
    complete = raw[:raw.rfind(b"\n") + 1]
    return complete.decode("ascii").splitlines(), raw


def exact_ready(line):
    need(re.fullmatch(r"READY [1-9][0-9]{0,4}", line) is not None
         and 1 <= int(line[6:]) <= 65535, "unexpected fixture readiness")
    return int(line[6:])


def receive_owner(process, binary, start, stdout, port, sequence, maximum, previous):
    proc.same_process(process, binary, start)
    before = time.monotonic_ns()
    lines, raw = stdout_lines(stdout)
    need(lines == [f"READY {port}", *previous] and raw.endswith(b"\n"),
         "unexpected or stale owner receipt before command")
    need(process.stdin.write(b"S") == 1, "short fixed owner observation command")
    process.stdin.flush()
    deadline = before + 500_000_000
    while time.monotonic_ns() <= deadline:
        lines, raw = stdout_lines(stdout)
        need(lines[:sequence] == [f"READY {port}", *previous]
             and len(lines) <= sequence + 1, "unexpected owner stdout roster")
        if len(lines) == sequence + 1 and raw.endswith(b"\n"):
            value = parse_owner(lines[-1], sequence, maximum)
            proc.same_process(process, binary, start)
            after = time.monotonic_ns()
            need(before <= after <= deadline, "owner observation exceeded fixed deadline")
            previous.append(lines[-1])
            return {"started_ns": before, "finished_ns": after, "record": value}
        need(process.poll() is None, "fixture exited during owner observation")
        time.sleep(0.005)
    raise ValueError("fixed owner observation deadline missed")


def validate_phase(row, raw, clients, per_client, batch, delay):
    count = clients * per_client
    indices = prior.class_partition(raw, clients, per_client)
    latency = raw["latency_ns"]
    need(row["status"] == "passed" and row["client_exit_code"] == 0 and
         row["expected_requests"] == row["successes"] == count == len(latency)
         and row["errors"] == row["unattempted"] == 0 and raw["errors"] == []
         and row["connections"] == row["expected_connections"] == raw["connections"]
         == clients * math.ceil(per_client / batch)
         and type(raw["elapsed_ns"]) is int and raw["elapsed_ns"] > 0
         and not any(k in raw for k in ("cpu_ns", "blocked_ns", "late_ns", "dial_ns", "heartbeat_ns",
                                         "heartbeat_expirations", "heartbeat_error", "workers")),
         "unpaced readiness/warmup refused exact wire/count")
    all_tails = prior.tails(latency)
    need(all(row["latency_ms"][f"p{q}"] == all_tails[f"p{q}_ms"] for q in (50, 95, 99)),
         "unpaced raw tails mismatch")
    need(row["mixed_latency"] == {
        name: {"successes":len(values),
               "p99_ms": prior.tails([latency[i] for i in values])["p99_ms"] if values else None}
        for name, values in indices.items()}, "unpaced ordered mixed class mismatch")
    need(all(latency[i] >= (delay - 1) * 1_000_000 for i in indices["waiting"]),
         "unpaced waiting response early")
    return len(indices["waiting"])


def switches(pid):
    value=run.context_switches(pid)
    if value["status"] != "measured":
        return {"status":"unavailable","value":None,"reason":"context-switch-counters-unavailable"}
    return value


def measured_result(row, raw, cell):
    label, workload, delay, rate, clients, requests = cell
    need(row["client_exit_code"] == 0 and raw["errors"] == []
         and raw["connections"] == run.rated_connections(clients, requests // clients, prior.BATCH)
         and len(raw["latency_ns"]) == requests and
         type(raw["elapsed_ns"]) is int and raw["elapsed_ns"] > 0
         and not any(k in raw for k in ("heartbeat_error", "workers")),
         "measured diagnostic wire/count refused")
    indices = prior.class_partition(raw, clients, requests // clients)
    need(len(indices["waiting"]) == len(indices["fast"]) == requests // 2, "wrong measured class partition")
    classes = prior.measured_class_load(raw, indices, delay)
    load = run.rate_metrics(raw, rate, 2)
    window = row["cpu_window"]
    before, after = window["before"], window["after"]
    need(type(before[0]) is type(after[0]) is int and 0 <= before[0] < after[0]
         and all(type(x[1]) in (int,float) and math.isfinite(x[1]) for x in (before,after))
         and before[1] < after[1] and type(window["ticks_per_second"]) is int
         and window["ticks_per_second"] > 0, "missing actual process CPU window")
    cpu = (after[0] - before[0]) / window["ticks_per_second"]
    share = cpu / (after[1] - before[1]) / 2
    need(0 < share <= 1.05, "invalid actual process CPU share")
    tcp_scope=validate_row_network(row)
    delta = proc.tcp_delta(row["tcp"]["before"], row["tcp"]["after"])
    warm_delta = proc.tcp_delta(row["warmup_tcp"]["before"], row["warmup_tcp"]["after"])
    flags = prior.eligibility_flags(load, classes, share, delta)
    if not load["rate_met"]:
        flags.append("offered-rate-missed")
    # A stronger diagnostic safeguard: independently retain warmup noise too.
    if any(warm_delta.values()):
        flags.append("warmup-tcp-noise")
    switch = row["context_switches"]
    need(all(switch[x]["status"] == "measured" and type(switch[x]["value"]) is int for x in ("before","after"))
         and 0 <= switch["before"]["value"] < switch["after"]["value"], "missing context-switch window")
    rss = row["peak_rss"]
    need(rss["status"] == "measured" and type(rss["value"]) is int and rss["value"] > 0,
         "missing process RSS high-water")
    lat = raw["latency_ns"]
    return {"class_counts": {name:len(rs) for name,rs in indices.items()},
            "classes": classes, "load": load, "tcp_deltas": delta,
            "warmup_tcp_deltas": warm_delta, "tcp_network_namespace":tcp_scope,
            "flags": flags, "server_cpu_share": share,
            "metrics": {"rps": requests * 1e9/raw["elapsed_ns"],
                "server_cpu_us_per_request": cpu * 1e6/requests,
                "client_cpu_us_per_request": raw["cpu_ns"]/1000/requests,
                "peak_rss_mib": rss["value"]/(1<<20),
                "server_switches_per_request": (switch["after"]["value"] - switch["before"]["value"])/requests,
                **{f"{name}_p{q}_ms": prior.tails([lat[i] for i in rs])[f"p{q}_ms"]
                   for name,rs in indices.items() for q in (99,99.9)}},
            "not_a_ranking_or_production_timing": True}


def validate_maps(snap):
    projection = snap["map_projection"]
    records = projection["records"]
    need(type(records) is list and 0 < len(records) <= proc.MAX_MAPS
         and set(projection["categories"])==set(proc.CATEGORIES),
         "wrong sanitized memory map roster")
    for record in records:
        need(set(record)=={"category","perms","fields_bytes"}
             and record["category"] in proc.CATEGORIES
             and re.fullmatch(r"[r-][w-][x-][ps]",record["perms"]) is not None
             and set(record["fields_bytes"])==set(proc.MAP_FIELDS),
             "bad retained sanitized map")
        f=record["fields_bytes"]
        need(all(type(v) is int and v >= 0 and v % 1024 == 0 for v in f.values())
             and f["Size"] >= f["Rss"] >= max(f["Pss"],f["Anonymous"]),
             "bad retained map byte metrics")
    def totals(rows):
        return {"mappings":len(rows), **{k:sum(r["fields_bytes"][k] for r in rows) for k in proc.MAP_FIELDS}}
    need(projection["total"]==totals(records)
         and all(projection["categories"][name]==totals([r for r in records if r["category"]==name])
                 for name in proc.CATEGORIES), "detached map category sums")
    status,rollup=snap["status_bytes_except_threads"],snap["smaps_rollup_bytes"]
    need(set(status)==set(proc.STATUS_FIELDS) and set(rollup)==set(proc.ROLLUP_FIELDS)
         and all(type(v) is int and v>=0 for v in (*status.values(),*rollup.values()))
         and status["Threads"]>0 and status["VmHWM"]>=status["VmRSS"]
         and snap["rollup_minus_vma_bytes"]=={k:rollup[k]-projection["total"][k] for k in proc.ROLLUP_FIELDS}
         and re.fullmatch(r"[0-9a-f]{64}",snap["smaps_sha256"]) is not None,
         "wrong retained memory status/rollup scope")
    stack=snap["sampled_stack_vmas_nonexclusive"]
    need(stack["status"] in ("measured","unavailable"), "unknown passive stack evidence status")
    if stack["status"]=="measured":
        value=stack["value"]
        coverage=value["coverage"]
        need(all(type(value[k]) is int and value[k]>=0 for k in
                 ("size_bytes","rss_bytes","pss_bytes","private_dirty_bytes"))
             and 0 < value["unique_mappings"] <= coverage["matched"] <= coverage["sampled"]
             <= coverage["threads"]
             and all(type(v) is int and v>=0 for v in coverage.values()),
             "invalid sampled stack mapping coverage")
        need(value["size_bytes"]>=value["rss_bytes"]>=max(value["pss_bytes"],value["private_dirty_bytes"]),
             "wrong sampled nonexclusive stack metrics")
    else:
        need(stack["value"] is None, "unavailable stack data has numeric value")
    fds=snap["fd_categories"]
    need(fds["not_owned_or_queued_requests"] is True and type(fds["enumerated"]) is int
         and 0 <= fds["enumerated"] <= proc.MAX_FDS
         and set(fds["categories"]) <= {"socket","timerfd","eventfd","epoll","pipe","other",
                                       "vanished_during_snapshot","permission_refused"}
         and all(type(v) is int and v>=0 for v in fds["categories"].values())
         and sum(fds["categories"].values())==fds["enumerated"], "bad retained FD roster")


def validate_observations(row, cell):
    watch, instrumented = arm_mode(row["arm"])
    snapshots = row["snapshots"]
    need([s["phase"] for s in snapshots] == (list(PHASES) if watch else []),
         "wrong exact observation phase roster")
    need(len(row["owner_stdout"]) == (6 if watch and instrumented else 0),
         "wrong complete observed owner receipt count")
    if not watch:
        return
    active = snapshots[2:4]
    need(active[1]["server_cpu_ticks"] > active[0]["server_cpu_ticks"]
         and row["client_spawned_ns"] <= active[0]["capture_started_ns"] <
              active[0]["finished_monotonic_ns"] <= active[1]["capture_started_ns"] <
              active[1]["finished_monotonic_ns"] <= row["client_finished_ns"]
         and all(x["client_alive_at_snapshot_start"] is True and x["client_alive_at_snapshot_end"] is True
                 and 0 <= x["offset_lateness_ns"] <= 500_000_000 for x in active),
         "wrong actual ordered observation window")
    previous = None
    maximum = row["unpaced_waits"] + cell[5] // 2
    for i, snap in enumerate(snapshots, 1):
        need(snap["capture_started_ns"] <= snap["started_monotonic_ns"] <= snap["finished_monotonic_ns"]
             and snap["actual_held_or_queued_request_ownership"] ==
             "unavailable-from-passive-procfs", "wrong passive memory scope")
        validate_maps(snap)
        if not instrumented:
            need(snap["owner"] is None, "original U image claims internal owner")
            continue
        owner = snap["owner"]
        need(snap["capture_started_ns"] <= owner["started_ns"] <= owner["finished_ns"] <= snap["started_monotonic_ns"]
             and owner["finished_ns"] - owner["started_ns"] <= 500_000_000, "wrong fixture receipt window")
        value = owner["record"]
        need(value == parse_owner(row["owner_stdout"][i-1], i, maximum), "detached owner stdout receipt")
        if previous is not None:
            need(all(value[k] >= previous[k] for k in ("capacity","submitted","taken","completed","max_queued"))
                 and all(value[k] == previous[k] for k in ("job_size","job_align","sender_size","sender_align",
                                                             "response_size","body_size")),
                 "owner counters reset or changed layout")
        previous = value
    if instrumented:
        idle, warm, _, _, drained, quiet = [x["owner"]["record"] for x in snapshots]
        need(all(idle[k] == 0 for k in ("queued","capacity","submitted","taken","completed","max_queued","checkpoint"))
             and warm["submitted"] == row["unpaced_waits"]
             and drained["submitted"] == quiet["submitted"] == quiet["taken"] == quiet["completed"] == maximum
             and quiet["queued"] == quiet["checkpoint"] == 0,
             "wrong exact admitted producer completion roster")
        # No such assertion is made for Cell/receiver/allocator ownership.
        need(all(x["owner"]["record"]["actual_receiver_charge_count"] is None for x in snapshots),
             "false internal charge census")


def sample(rep, cell, arm, binary, client_binary, output, env, placement):
    label, workload, delay, rate, clients, requests = cell
    need(cell in CELLS and workload == "mixed" and delay == 20 and clients == 512 and requests % 1024 == 0,
         "wrong exact prospective diagnostic cell")
    watch, instrumented = arm_mode(arm)
    logs = output / f"{rep}-{label}-{arm}"
    logs.mkdir()
    receipt = logs / "owner-memory.json"
    files = {"server":binary, "client":client_binary}
    identity = run.binary_identity(files)
    physical = {k:[p.stat().st_dev,p.stat().st_ino] for k,p in files.items()}
    row = {"schema":"fang-565-passive-owner-v1", "status":"incomplete", "rep":rep, "cell":label,
           "arm":arm, "binary_identity":identity, "physical_files":physical, "placement":placement,
           "offered_rate":rate, "clients":clients, "requests":requests, "batch":prior.BATCH,
           "snapshots":[], "owner_stdout":[], "sample_errors":[], "server_exit_code":None,
           "client_exit_code":None, "not_production_timing":True}
    opts = prior.diagnostic_for(cell, placement, "base-1" if IMAGE[arm]=="base" else "owned-1")
    server = client = None
    max_waits = (clients * max(4,1024//clients) + requests) // 2
    def capture(phase, start, port, client_process=None, offset=None):
        opened = time.monotonic_ns()
        try:
            alive = None if client_process is None else client_process.poll() is None
            need(client_process is None or alive, "client completed before observation")
            owner = receive_owner(server,binary,start,logs/"server.stdout.log",port,
                                  len(row["snapshots"])+1,max_waits,row["owner_stdout"]) if instrumented else None
            snap = proc.snapshot(server,binary,start,phase,alive,offset)
            snap["actual_held_or_queued_request_ownership"] = "unavailable-from-passive-procfs"
            snap.update(capture_started_ns=opened, owner=owner,
                        client_alive_at_snapshot_end=None if client_process is None else client_process.poll() is None)
            if offset is not None:
                scheduled = row["client_spawned_ns"] + int(offset * 1e9)
                snap["offset_lateness_ns"] = opened - scheduled
            row["snapshots"].append(snap)
        except (OSError,ValueError,TypeError,KeyError,IndexError) as error:
            row["sample_errors"].append({"phase":phase,"reason":type(error).__name__})
        json_write(receipt,row)

    try:
        with (logs/"server.stdout.log").open("x") as out,(logs/"server.stderr.log").open("x") as err:
            server_cmd,server_env = run.pinned(run.server_command(binary,opts),env,placement["server"])
            server = subprocess.Popen(server_cmd,stdin=subprocess.PIPE,stdout=out,stderr=err,env=server_env)
            try:
                port = run.await_port(server,logs/"server.stdout.log")
                rows,raw = stdout_lines(logs/"server.stdout.log")
                need(rows == [f"READY {port}"] and raw.endswith(b"\n") and exact_ready(rows[0]) == port,
                     "wrong actual initial ready record")
                start = proc.pid_start(Path("/proc")/str(server.pid))
                proc.same_process(server,binary,start)
                row["server_network_witness_before"] = bound_network(server.pid)
                time.sleep(0.25)
                if watch:
                    capture("idle-listener-ready",start,port)
                warm_scope = bound_network(server.pid)
                row["warmup_tcp"] = {"before":run.tcp_snapshot(),"network_before":warm_scope}
                waits = 0
                for phase,count,workers,batch in (("readiness",1,1,1),
                         ("warmup",max(4,1024//clients),clients,opts["batch"])):
                    result,_ = run.request_phase(client_binary,port,workload,workers,count,batch,logs,phase,env,
                                                 cpus=placement["client"])
                    row[phase] = result
                    waits += validate_phase(result,read_json(logs/(phase+".json")),workers,count,batch,delay)
                    json_write(receipt,row)
                need(waits + requests//2 == max_waits, "unexpected exact unpaced model wait count")
                row["unpaced_waits"] = waits
                row["warmup_tcp"]["after"] = run.tcp_snapshot()
                row["warmup_tcp"]["network_after"] = bound_network(server.pid)
                need(row["warmup_tcp"]["network_after"]==warm_scope,"detached warmup TCP network namespace")
                if watch:
                    capture("post-warm",start,port)
                command = [client_binary,"-port",str(port),"-workload",workload,"-clients",str(clients),
                           "-requests",str(requests//clients),"-batch",str(opts["batch"]),
                           "-stagger","0ms","-rate",str(rate)]
                command,client_env = run.pinned(command,env,placement["client"])
                tcp_scope = bound_network(server.pid)
                row["tcp"] = {"before":run.tcp_snapshot(),"network_before":tcp_scope}
                row["context_switches"] = {"before":switches(server.pid)}
                row["cpu_window"] = {"before":run.cpu_snapshot(server.pid),
                                     "ticks_per_second":os.sysconf("SC_CLK_TCK")}
                with (logs/"measurement.json").open("x") as co,(logs/"measurement.stderr.log").open("x") as ce:
                    spawned = time.monotonic()
                    row["client_spawned_ns"] = int(spawned*1e9)
                    client = subprocess.Popen(command,stdout=co,stderr=ce,env=client_env)
                    try:
                        if watch:
                            for fraction,phase in ((1/3,PHASES[2]),(2/3,PHASES[3])):
                                offset = requests/rate*fraction
                                time.sleep(max(0,spawned+offset-time.monotonic()))
                                capture(phase,start,port,client,offset)
                        row["client_exit_code"] = client.wait(timeout=max(1,run.CLIENT_TIMEOUT-(time.monotonic()-spawned)))
                        row["client_finished_ns"] = time.monotonic_ns()
                    finally:
                        if client.poll() is None:
                            client.kill()
                            row["client_exit_code"] = client.wait(timeout=10)
                row["cpu_window"]["after"] = run.cpu_snapshot(server.pid)
                row["tcp"]["after"] = run.tcp_snapshot()
                row["context_switches"]["after"] = switches(server.pid)
                row["peak_rss"] = run.peak_rss(server.pid)
                proc.same_process(server,binary,start)
                row["tcp"]["network_after"] = bound_network(server.pid)
                need(row["tcp"]["network_after"]==tcp_scope,"detached measured TCP network namespace")
                if watch:
                    capture("post-drain",start,port)
                time.sleep(1.0)
                if watch:
                    capture("quiescent-1s",start,port)
                row["server_network_witness_after"] = bound_network(server.pid)
                row["validated"] = measured_result(row,read_json(logs/"measurement.json"),cell)
                need(not row["sample_errors"], "one or more exact observations failed")
                validate_observations(row,cell)
            finally:
                server.stdin.close()
                try:
                    row["server_exit_code"] = server.wait(timeout=run.SERVER_TIMEOUT)
                except subprocess.TimeoutExpired:
                    server.kill()
                    row["server_exit_code"] = server.wait(timeout=10)
                    row["sample_errors"].append({"phase":"shutdown","reason":"forced-kill"})
        need(row["server_exit_code"] == 0 and all((logs/name).is_file() and not (logs/name).is_symlink()
             and (logs/name).stat().st_size==0 for name in
             ("server.stderr.log","readiness.stderr.log","warmup.stderr.log","measurement.stderr.log")),
             "fixture shutdown or stderr refused")
        lines,raw = stdout_lines(logs/"server.stdout.log")
        need(raw.endswith(b"\n") and lines == [f"READY {port}", *row["owner_stdout"]]
             and len(row["owner_stdout"]) == (6 if watch and instrumented else 0),
             "wrong final exact stdout/owner protocol roster")
        row["stdout_sha256"] = hashlib.sha256(raw).hexdigest()
        row["status"] = "observed-load-refused" if row["validated"]["flags"] else "observed-diagnostic"
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,IndexError,subprocess.TimeoutExpired) as error:
        row["status"] = "refused-diagnostic"
        row["sample_errors"].append({"phase":"diagnostic","reason":type(error).__name__})
    finally:
        if client is not None and client.poll() is None:
            client.kill()
            row["client_exit_code"] = client.wait(timeout=10)
        if server is not None and server.poll() is None:
            server.kill()
            row["server_exit_code"] = server.wait(timeout=10)
            row["status"] = "refused-diagnostic"
    need(run.binary_identity(files)==identity and physical=={k:[p.stat().st_dev,p.stat().st_ino] for k,p in files.items()},
         "sample source binary identity changed")
    row["raw_files"] = {name:{"bytes":(logs/name).stat().st_size,"sha256":prior.digest(logs/name)}
                        for name in ("server.stdout.log","server.stderr.log","readiness.json","readiness.stderr.log",
                                     "warmup.json","warmup.stderr.log","measurement.json","measurement.stderr.log")
                        if (logs/name).is_file() and not (logs/name).is_symlink()}
    json_write(receipt,row)
    return {"rep":rep,"cell":label,"arm":arm,"status":row["status"],"receipt":str(receipt.relative_to(output)),
            "receipt_sha256":prior.digest(receipt),"binary_identity":identity,"flags":row.get("validated",{}).get("flags"),
            "sample_errors":row["sample_errors"]}


def replay_sample(output, descriptor, rep, cell, arm, identity):
    label=cell[0]
    directory=output/f"{rep}-{label}-{arm}"
    path=directory/"owner-memory.json"
    need(descriptor["receipt"] == str(path.relative_to(output)) and descriptor["receipt_sha256"] == prior.digest(path)
         and descriptor["rep"] == rep and descriptor["cell"] == label and descriptor["arm"] == arm,
         "detached exact sample receipt")
    row=read_json(path)
    need(row["schema"]=="fang-565-passive-owner-v1" and row["rep"]==rep and row["cell"]==label
         and row["arm"]==arm and row["binary_identity"]==identity==descriptor["binary_identity"]
         and row["offered_rate"]==cell[3] and row["clients"]==cell[4] and row["requests"]==cell[5]
         and row["batch"]==prior.BATCH and row["not_production_timing"] is True
         and row["status"]==descriptor["status"] and row["sample_errors"]==descriptor["sample_errors"],
         "wrong exact row identity")
    paths=list(directory.iterdir())
    need(all(p.is_file() and not p.is_symlink() for p in paths), "nonregular retained sample member")
    need(row["raw_files"] == {p.name:{"bytes":p.stat().st_size,"sha256":prior.digest(p)}
         for p in paths if p.name!="owner-memory.json"}, "wrong retained raw sample file inventory")
    if row["status"] == "refused-diagnostic":
        need(row["sample_errors"], "silent refused diagnostic")
        return row
    need(row["status"] in ("observed-diagnostic","observed-load-refused") and not row["sample_errors"]
         and row["server_exit_code"]==row["client_exit_code"]==0 and set(row["raw_files"])=={
            "server.stdout.log","server.stderr.log","readiness.json","readiness.stderr.log","warmup.json",
            "warmup.stderr.log","measurement.json","measurement.stderr.log"},
         "incomplete positive diagnostic sample")
    lines,raw=stdout_lines(directory/"server.stdout.log")
    need(exact_ready(lines[0]) > 0 and raw.endswith(b"\n")
         and lines[1:]==row["owner_stdout"] and hashlib.sha256(raw).hexdigest()==row["stdout_sha256"]
         and all((directory/name).stat().st_size==0 for name in row["raw_files"] if name.endswith("stderr.log")),
         "detached exact fixture stdout or unexpected stderr")
    waits=validate_phase(row["readiness"],read_json(directory/"readiness.json"),1,1,1,cell[2])
    waits+=validate_phase(row["warmup"],read_json(directory/"warmup.json"),cell[4],max(4,1024//cell[4]),prior.BATCH,cell[2])
    need(waits==row["unpaced_waits"], "wrong raw unpaced wait count")
    result=measured_result(row,read_json(directory/"measurement.json"),cell)
    need(row["validated"]==result and descriptor["flags"]==result["flags"]
         and (row["status"]=="observed-load-refused")==bool(result["flags"]),
         "wrong raw diagnostic load replay")
    validate_observations(row,cell)
    return row
