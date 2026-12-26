#!/usr/bin/env python3
"""Fresh-namespace, one-readiness-request worker/slot residency only."""
import argparse
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import tempfile
import time

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import measure as m
import host
import observe as obs
import verify_owner

# Two mirrored order pairs. Four rows per geometry and every pair appears
# in each order twice, not a fully balanced ordinal-position Latin square.
BLOCKS=("ABC","CBA","BCA","ACB")
ROWS=12
PHASES=("P0","P1")
ZERO_TCP={key:0 for key in obs.TCP_FIELDS}
SERVER={"bytes":600704,"sha256":"1fe51b2cf9f7a5d8296e93b58668d6031026d0b9efa1fe99281279c151c09215"}
CLIENT={"bytes":5964531,"sha256":"fe05da81d8b3d86dcdde845d5c52e267d77ca13df7391dff199591077e5fa8e3"}

def schedule():
    result=[]
    for block,order in enumerate(BLOCKS,1):
        for geometry in order:
            workers,queue=m.GEOMETRIES[geometry]
            result.append({"index":len(result)+1,"block":block,"geometry":geometry,
                           "wait_ms":0,"workers":workers,"queue_capacity":queue,
                           "total_slots":workers+queue,"clients":1,"requests_per_client":1,"batch":1})
    return result

def entry_at(index):
    m.need(type(index) is int and 1<=index<=ROWS,"idle-row-index")
    return schedule()[index-1]

def namespace(entry):
    m.need(entry==entry_at(entry["index"]),"idle-exact-entry")
    return f"fang-231-idle-{entry['index']:02d}"

def row_context(entry):
    return {**m.context(),"row_index":entry["index"],"namespace_name":namespace(entry)}

def strict_images(out,root):
    bound=m.images(out,root)
    m.need(bound["server"]==SERVER and bound["client"]==CLIENT,
           "idle-historical-image-byte-identity")
    return bound

def expected_prep(out,entry):
    value=m.json_read(out/"network-preparation.json")
    expected={"schema","research_commit","run_id","attempt","namespace_name","init_cgroup_ns",
              "init_network_namespace","network_namespace","uid","gid","original_rlimits","prepared"}
    ctx=row_context(entry)
    m.need(type(value) is dict and set(value)==expected
           and value["schema"]=="fang-231-network-preparation-v1"
           and all(value[key]==ctx[key] for key in ("research_commit","run_id","attempt","namespace_name"))
           and value["prepared"] is True
           and type(value["init_cgroup_ns"]) is str and re.fullmatch(r"cgroup:\[[1-9][0-9]*\]",value["init_cgroup_ns"]) is not None
           and type(value["network_namespace"]) is type(value["init_network_namespace"]) is str
           and all(re.fullmatch(r"net:\[[1-9][0-9]*\]",value[key]) is not None
                   for key in ("network_namespace","init_network_namespace"))
           and value["network_namespace"]!=value["init_network_namespace"]
           and type(value["uid"]) is type(value["gid"]) is int and value["uid"]>0 and value["gid"]>0,
           "idle-network-preparation")
    limits=value["original_rlimits"]
    m.need(type(limits) is dict and set(limits)=={"STACK","AS","NPROC","NOFILE"}
           and all(type(pair) is dict and set(pair)=={"soft","hard"}
                   and all(type(v) is int and v>=-1 for v in pair.values()) for pair in limits.values()),
           "idle-network-resource-limits")
    return value

def clean_namespace_record(cleanup,prep,entry,status):
    ctx=row_context(entry)
    m.need(type(status) is int and 0<=status<=255
           and type(cleanup) is dict and set(cleanup)=={"schema","research_commit","run_id","attempt",
              "row_index","namespace_name","network_namespace","removed","namespace_empty",
              "namespace_identity_verified","namespace_roster_read_success","measurement_step_exit",
              "fresh_handle_absent_before_add"}
           and cleanup["schema"]=="fang-231-idle-network-cleanup-v1"
           and all(cleanup[key]==ctx[key] for key in ("research_commit","run_id","attempt","row_index","namespace_name"))
           and type(cleanup["row_index"]) is type(cleanup["measurement_step_exit"]) is int
           and cleanup["network_namespace"]==prep["network_namespace"]
           and cleanup["measurement_step_exit"]==status
           and all(cleanup[key] is True for key in ("removed","namespace_empty","namespace_identity_verified",
                      "namespace_roster_read_success","fresh_handle_absent_before_add")),
           "idle-network-cleanup")
    return cleanup

def check_cleanup(out,entry,status=None):
    prep=expected_prep(out,entry)
    value=m.json_read(out/"network-cleanup.json")
    clean_namespace_record(value,prep,entry,value["measurement_step_exit"] if status is None else status)
    ns=Path("/run/netns",namespace(entry))
    m.need(os.readlink("/proc/self/ns/net")==prep["init_network_namespace"]
           and (os.getuid(),os.geteuid(),os.getgid(),os.getegid())==(prep["uid"],prep["uid"],prep["gid"],prep["gid"])
           and not ns.exists() and not ns.is_symlink(),"idle-outer-namespace-cleanup")
    return value

def parked_p1(process,binary,start,cpus,workers,listener,stdin_link,origin,page0,sink):
    # Reuse the exact original *parked* P3 observer, not its active P1
    # observer. This is a distinct post-one-request quiet observation.
    retained={}
    try:
        value,private=m.snapshot(process,binary,start,cpus,workers,listener,stdin_link,"P3",
                                 origin=origin,page0=page0,sink=retained)
        return {**value,"phase":"P1"},private
    finally:
        if "P3" in retained:sink["P1"]={**retained["P3"],"phase":"P1"}

def perform(d,entry,root,placement,bound,tcp_initial):
    row_start=time.monotonic_ns()
    row={"schema":"fang-231-idle-row-v1","context":row_context(entry),"entry":entry,"image":bound,
         "status":"refused","failure_stage":None,"phases":{},"client_phases":{},"cleanup":None}
    workers=entry["workers"]; main_binary=root/"bin/base"; client=root/"bin/client"
    sc,cc=placement["server"],placement["client"]
    process=None; stage="preflight"; cleanup_safe=True
    with tempfile.TemporaryFile() as server_err:
        try:
            m.need(m.identity(main_binary)==bound["server"] and m.identity(client)==bound["client"],
                   "immutable-live-image")
            parent_witness=host.process_witness()
            tcp0=obs.tcp_snapshot()
            row["tcp_initial"]=tcp0
            m.need(tcp_initial==tcp0==ZERO_TCP,"idle-fresh-calibrated-tcp")
            stage="startup"
            argv=m.pinned((main_binary,f"--workers={workers}",f"--queue={entry['queue_capacity']}",
                           "--wait-ms=0"),sc)
            process=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=server_err,
                                     env=dict(os.environ),start_new_session=True,bufsize=0)
            startup_deadline=row_start+m.START_CAP
            port=m.ready_port(process,startup_deadline)
            proc=Path("/proc")/str(process.pid); start=host.pid_start(proc)
            stdin_link=os.readlink(Path("/proc/self/fd")/str(process.stdin.fileno()))
            m.need(re.fullmatch(r"pipe:\[[0-9]+\]",stdin_link) is not None,"controller-stdin-pipe")
            listener,row["listener_before"]=m.listener_identity(process,main_binary,start,port,sc)
            row["network_before"]=host.bound_network(process.pid)
            m.need(row["network_before"]["parent"]==parent_witness,"namespace-parent-changed")
            initial=m.complete_park(proc,process,main_binary,start,sc,workers,listener,stdin_link,startup_deadline)
            stage="P0"
            p0,a=m.snapshot(process,main_binary,start,sc,workers,listener,stdin_link,"P0",initial,
                            row_start,sink=row["phases"])
            row["phases"]["P0"]=p0
            row["tcp_before_first_request"]=obs.tcp_snapshot()
            m.need(obs.tcp_delta(tcp0,row["tcp_before_first_request"])==ZERO_TCP,"startup-tcp-noise")
            stage="readiness"
            v,end,_,original=m.phase_run(client,cc,port,1,1,1,5)
            row["readiness_end_offset_ns"]=end-row_start
            m.write_phase(d,"readiness",v,row,original)
            stage="P1"
            target=end+m.QUIET
            wait_ns=target-time.monotonic_ns()
            if wait_ns>0:time.sleep(wait_ns/m.SEC)
            p1,b=parked_p1(process,main_binary,start,sc,workers,listener,stdin_link,row_start,a,row["phases"])
            row["phases"]["P1"]=p1
            row["quiet_target_offset_ns"]=target-row_start
            row["quiet_start_lateness_ns"]=p1["offset_ns"]-row["quiet_target_offset_ns"]
            m.need(0<=row["quiet_start_lateness_ns"]<=m.QUIET_SLACK,"quiet-start-outside-window")
            row["quiet_same_cohort_fd_wait_identities"]=obs.same_quiet(a,b)
            row["activity"]=obs.task_activity(a["tasks"],b["tasks"],workers,a["parked"]["controller"],process.pid)
            row["page_neighborhood"]=obs.page_summary(a["flags"],b["flags"],workers)
            row["tcp_final"]=obs.tcp_snapshot()
            row["tcp_total_delta"]=obs.tcp_delta(tcp0,row["tcp_final"])
            m.need(row["tcp_total_delta"]==ZERO_TCP,"whole-row-tcp-noise")
            final_listener,receipt=m.listener_identity(process,main_binary,start,port,sc)
            row["listener_after"]=receipt
            row["network_after"]=host.bound_network(process.pid)
            m.need(final_listener==listener and row["network_after"]==row["network_before"],
                   "final-listener-or-namespace-changed")
            m.need(m.identity(main_binary)==bound["server"] and m.identity(client)==bound["client"],
                   "final-immutable-image")
            row["status"]="passed"
        except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError,OverflowError) as error:
            row.update(status="refused",failure_stage=stage,failure_class=type(error).__name__,
                       failure_reason=m.safe_failure(error))
        finally:
            if process is not None:
                try:
                    row["cleanup"]=m.close_server(process,server_err)
                    m.need(row["cleanup"]["reaped"] is True,"server-cleanup-failed")
                    if not clean_server(row["cleanup"]):
                        row.update(status="refused",failure_stage=row["failure_stage"] or "shutdown")
                except (OSError,ValueError,subprocess.SubprocessError) as error:
                    cleanup_safe=process.poll() is not None
                    row.update(status="refused",failure_stage="shutdown",failure_class=type(error).__name__,
                               failure_reason=m.safe_failure(error))
            try:
                row["tcp_after_server_cleanup"]=obs.tcp_snapshot()
                if "tcp_initial" in row:
                    row["tcp_through_cleanup_delta"]=obs.tcp_delta(row["tcp_initial"],row["tcp_after_server_cleanup"])
                    m.need(row["tcp_through_cleanup_delta"]==ZERO_TCP,"idle-cleanup-tcp-noise")
                else:m.need(False,"idle-no-startup-tcp")
            except (OSError,ValueError,TypeError,KeyError) as error:
                row.update(status="refused",failure_stage=row["failure_stage"] or "shutdown",
                           failure_class=type(error).__name__,failure_reason=m.safe_failure(error))
            row["row_wall_ns"]=time.monotonic_ns()-row_start
            if row["row_wall_ns"]>m.ROW_CAP:
                row.update(status="refused",failure_stage=row["failure_stage"] or "budget")
            m.save(d/"row.json",row)
    m.need(cleanup_safe,"child-cleanup-not-proven")
    return row

def clean_server(value):
    return (type(value) is dict and set(value)=={"reaped","forced","exit","stdout_drain_status","stdout_eof","stdout_tail_bytes","stdout_tail_sha256","stderr_bytes","stderr_sha256"}
            and value["reaped"] is True and value["forced"] is False
            and value["stdout_drain_status"]=="eof" and value["stdout_eof"] is True
            and type(value["exit"]) is type(value["stdout_tail_bytes"]) is type(value["stderr_bytes"]) is int
            and value["exit"]==value["stdout_tail_bytes"]==value["stderr_bytes"]==0
            and value["stdout_tail_sha256"]==value["stderr_sha256"]==m.sha(b""))

def validate_wire(d,row,passed):
    phases=row["client_phases"]
    m.need(type(phases) is dict and set(phases)<={"readiness"} and (not passed or set(phases)=={"readiness"}),
           "idle-one-readiness-phase")
    for name,record in phases.items():
        path=d/"readiness.json"; value=m.json_read(path); original=d/"readiness-stdout.json"
        m.need(record["file"]==path.name and record["identity"]==m.identity(path),"idle-readiness-identity")
        if record["original_stdout"] is not None:
            data=m.raw(original,m.RAW_CAP)
            m.need(record["original_stdout"]==value["raw_client_stdout"]==m.strict.digest(data),
                   "idle-original-readiness-binding")
            original_projection=m.phase_shape(m.strict.exact_json(data),1,1,1,value["client_exit"],value["outer_wall_ns"])
            m.need(all(value[key]==val for key,val in original_projection.items()),"idle-readiness-projection")
        else:
            m.need(not original.exists() and not original.is_symlink(),"idle-unexpected-original-readiness")
        if passed:
            m.need(record["original_stdout"] is not None and record["summary"]==m.validate_client(value,1,1,1)
                   and value["stderr_sha256"]==m.sha(b""),"idle-exact-readiness-wire")
        m.need("server_cpu" not in value,"idle-no-timed-server-cpu")
    expected={"network-preparation.json","network-cleanup.json","admission.json","row.json"}
    if phases:
        expected.add("readiness.json")
        if phases["readiness"]["original_stdout"] is not None:expected.add("readiness-stdout.json")
    m.need({p.name for p in d.iterdir()}==expected,"idle-row-file-roster")

def validate_host_replay(profile,placement,prep):
    keys={"schema","cpu_affinity","cpu_model","topology","effective_cpu_capacity","quota_chain",
          "actual_host_init_cgroup_namespace","runner_image","kernel","limits"}
    m.need(type(profile) is dict and set(profile)==keys and profile["schema"]=="fang-231-worker-residency-host-v1"
           and type(profile["cpu_affinity"]) is list and all(type(v) is int for v in profile["cpu_affinity"])
           and len(profile["cpu_affinity"])==len(set(profile["cpu_affinity"]))==4
           and set(profile["topology"])=={str(v) for v in profile["cpu_affinity"]}
           and host.complete_whole_cores(profile["topology"],placement)
           and profile["effective_cpu_capacity"]==4.0 and profile["actual_host_init_cgroup_namespace"] is True,
           "idle-host-profile-roster")
    quota=profile["quota_chain"]
    m.need(type(quota) is list and quota and quota[0]=={"cpu_max":None,"scope":"v2-root-unlimited"},
           "idle-host-quota-root")
    for row in quota[1:]:
        m.need(type(row) is dict and set(row)=={"cpu_max","scope"} and row["scope"]=="v2-non-root"
               and type(row["cpu_max"]) is str,"idle-host-quota-ancestor")
        match=re.fullmatch(r"(max|[1-9][0-9]*) ([1-9][0-9]*)",row["cpu_max"])
        m.need(match is not None and (match[1]=="max" or int(match[1])>=4*int(match[2])),
               "idle-host-quota-capacity")
    limits=profile["limits"]; rl=limits["rlimits"]
    m.need(type(limits) is dict and set(limits)=={"rlimits","pids_ancestors","memory_ancestors",
                  "address_space_budget_floor","limits_unchanged"}
           and limits["limits_unchanged"] is True and rl==prep["original_rlimits"],
           "idle-host-resource-roster")
    stack=rl["STACK"]["soft"]
    floor=max(8*1024*1024,stack if stack!=-1 else 8*1024*1024)*1026+1024**3
    m.need(rl["NOFILE"]["soft"]==-1 or rl["NOFILE"]["soft"]>=1200,"idle-host-fd-limit")
    m.need(rl["NPROC"]["soft"]==-1 or rl["NPROC"]["soft"]>=2048,"idle-host-process-limit")
    m.need(stack==-1 or 64*1024<=stack<=64*1024*1024,"idle-host-stack-limit")
    m.need(rl["AS"]["soft"]==-1 or rl["AS"]["soft"]>=floor,"idle-host-address-space-limit")
    m.need(type(limits["address_space_budget_floor"]) is int and limits["address_space_budget_floor"]==floor,
           "idle-host-address-space-floor")
    for key,margin in (("pids_ancestors",1152),("memory_ancestors",128*1024**2)):
        values=limits[key]
        m.need(type(values) is list and len(values)==len(quota)-1,"idle-host-resource-ancestor-roster")
        for value in values:
            m.need(type(value) is dict and set(value)=={"max","current"} and type(value["current"]) is int
                   and value["current"]>=0 and (value["max"] is None or
                       type(value["max"]) is int and value["max"]-value["current"]>=margin),
                   "idle-host-resource-headroom")

def validate_admission(d,entry,bound):
    value=m.json_read(d/"admission.json")
    host_profile=value["host"]; placement=value["placement"]; net=value["network"]
    prep=expected_prep(d,entry)
    calib=value["calibration"]
    validate_host_replay(host_profile,placement,prep)
    m.need(value["context"]==row_context(entry) and value["exact_images"]==bound and value["entry"]==entry
           and value["no_production_changes"] is True and value["fresh_namespace_per_row"] is True
           and value["page_size"]==4096 and type(value["page_size"]) is int
           and value["tcp_before_calibration"]==value["tcp_after_calibration"]==ZERO_TCP
           and host.complete_whole_cores(host_profile["topology"],placement)
           and host_profile["effective_cpu_capacity"]==4.0
           and host_profile["actual_host_init_cgroup_namespace"] is True
           and host_profile["limits"]["limits_unchanged"] is True
           and host_profile["limits"]["rlimits"]==prep["original_rlimits"]
           and net["namespace_name"]==namespace(entry) and net["loopback_only"] is True
           and net["nonlocal_routes4"]==net["nonlocal_routes6"]==[]
           and net["links"] and len(net["links"])==1 and net["links"][0]["ifname"]=="lo"
           and {"UP","LOOPBACK"}<=set(net["links"][0]["flags"])
           and net["network_preparation_sha256"]==m.identity(d/"network-preparation.json")["sha256"]
           and net["process"]["network_namespace"]==prep["network_namespace"]
           and net["process"]["init_network_namespace"]==prep["init_network_namespace"]
           and net["process"]["runner_uid"]==prep["uid"] and net["process"]["runner_gid"]==prep["gid"]
           and net["process"]["no_permitted_effective_ambient_caps"] is True
           and net["process"]["capabilities"]=={key:"0000000000000000" for key in host.CAPS}
           and calib["scope"]=="actual-isolated-ss-calibration-socket-inode-matched"
           and calib["requested_backlog"]==4096 and type(calib["somaxconn"]) is int and calib["somaxconn"]>=4096
           and calib["probes"]==[{"requested":n,"send_q":n,"receive_q":0} for n in (64,256)],
           "idle-exact-admission")
    return value

def validate_passed(d,row,entry,bound,admission,cleanup):
    m.need(row["context"]==row_context(entry) and row["entry"]==entry and row["image"]==bound
           and row["schema"]=="fang-231-idle-row-v1" and row["status"]=="passed"
           and row["failure_stage"] is None and type(row["row_wall_ns"]) is int and 0<row["row_wall_ns"]<=m.ROW_CAP
           and set(row["phases"])==set(PHASES) and cleanup["measurement_step_exit"]==0,
           "idle-complete-row")
    workers=entry["workers"]; p0,p1=(row["phases"][phase] for phase in PHASES)
    m.validate_phase(p0,"P0",workers)
    m.need(p1["phase"]=="P1","idle-quiet-phase-name")
    m.validate_phase({**p1,"phase":"P3"},"P3",workers)
    m.need(type(row["readiness_end_offset_ns"]) is type(row["quiet_target_offset_ns"]) is type(row["quiet_start_lateness_ns"]) is int
           and p0["offset_ns"]+p0["duration_ns"]<=row["readiness_end_offset_ns"]<p1["offset_ns"]
           and row["quiet_target_offset_ns"]==row["readiness_end_offset_ns"]+m.QUIET
           and row["quiet_start_lateness_ns"]==p1["offset_ns"]-row["quiet_target_offset_ns"]
           and 0<=row["quiet_start_lateness_ns"]<=m.QUIET_SLACK
           and p1["offset_ns"]+p1["duration_ns"]<=row["row_wall_ns"]
           and row["quiet_same_cohort_fd_wait_identities"] is True and p0["fd_types"]==p1["fd_types"]
           and row["tcp_initial"]==admission["tcp_after_calibration"]==ZERO_TCP
           and obs.tcp_delta(row["tcp_initial"],row["tcp_before_first_request"])==ZERO_TCP
           and row["tcp_total_delta"]==obs.tcp_delta(row["tcp_initial"],row["tcp_final"])==ZERO_TCP
           and row["tcp_through_cleanup_delta"]==obs.tcp_delta(row["tcp_initial"],row["tcp_after_server_cleanup"])==ZERO_TCP
           and row["listener_before"]==row["listener_after"]
           and row["network_before"]==row["network_after"]=={"parent":admission["network"]["process"],
                                                               "server":admission["network"]["process"]}
           and clean_server(row["cleanup"]),"idle-exact-quiet-cohort-wire-cleanup")
    host.verify_listener_receipt(row["listener_before"])
    m.validate_activity(row["activity"],workers)
    m.validate_page_cross(p0,{**p1,"phase":"P3"},row["page_neighborhood"],workers)
    validate_wire(d,row,True)
    wire=m.json_read(d/"readiness.json")
    m.need(wire["tcp_before"]==wire["tcp_after"]==ZERO_TCP
           and p0["offset_ns"]+p0["duration_ns"]+wire["outer_wall_ns"]<=row["readiness_end_offset_ns"],
           "idle-exact-one-request-order")

def comparable_host(admission):
    host_profile=admission["host"]
    # Cgroup *current* occupancy is a retained per-row observation, not
    # required equal. Limits/topology/placement/kernel/image must match.
    limits=host_profile["limits"]
    return {"host":{key:value for key,value in host_profile.items() if key!="limits"},
            "limits":{**{k:v for k,v in limits.items() if k not in ("pids_ancestors","memory_ancestors")},
                      **{k:[row["max"] for row in limits[k]] for k in ("pids_ancestors","memory_ancestors")}},
            "placement":admission["placement"],"calibration":admission["calibration"]}

def contrasts(rows):
    groups=[]; paired=[]; mirrored=[]
    for geometry in m.GEOMETRIES:
        items=[r for r in rows if r["entry"]["geometry"]==geometry]
        m.need(len(items)==4,"idle-complete-geometry-group")
        groups.append({"geometry":geometry,"rows":[r["entry"]["index"] for r in items],
             "phase_median_bytes":{p:{k:statistics.median(m.metric(r,p)[k] for r in items)
                                       for k in m.metric(items[0],p)} for p in PHASES},
             "P1_minus_P0_rss_bytes":[m.metric(r,"P1")["rss_bytes"]-m.metric(r,"P0")["rss_bytes"] for r in items],
             "stack_containing_vma_rss_bytes":{p:[r["phases"][p]["stack_pointer_containing_vmas"]["metrics"]["Rss"]
                                                 for r in items] for p in PHASES},
             "page_neighborhood_coverage":[{"status":r["page_neighborhood"]["status"],
                                             "workers":r["page_neighborhood"]["coverage"]} for r in items]})
        for a,b in (items[:2],items[2:]):
            mirrored.append({"geometry":geometry,"rows":[a["entry"]["index"],b["entry"]["index"]],
                 "phase_rss_difference_bytes":{p:m.metric(b,p)["rss_bytes"]-m.metric(a,p)["rss_bytes"] for p in PHASES}})
    for block in range(1,len(BLOCKS)+1):
        items={r["entry"]["geometry"]:r for r in rows if r["entry"]["block"]==block}
        m.need(set(items)==set(m.GEOMETRIES),"idle-complete-block")
        for left,right,scope in (("A","B","fixed-total-slots"),("B","C","fixed-workers")):
            a,b=items[left],items[right]
            paired.append({"block":block,"contrast":left+"-to-"+right,"scope":scope,
                 "phase_difference_bytes":{p:{k:m.metric(b,p)[k]-m.metric(a,p)[k]
                                              for k in m.metric(a,p)} for p in PHASES}})
    return {"groups":groups,"paired_configurations":paired,"mirrored_same_geometry_repeat_noise":mirrored,
            "scope":"idle and one-request quiet configuration effects only; stack-containing VMA overlaps other mapping classes; no per-stack byte or causal allocator inference; no active load, throughput, Axum or production comparison"}

def inspect_all(out,bound):
    retained=[]; rows=[]; host_keys=[]; structural=True
    expected={m.row_dir(out,entry).name for entry in schedule()}
    if not {p.name for p in out.glob("row-*")}<=expected:structural=False
    for entry in schedule():
        d=m.row_dir(out,entry)
        receipt={"entry":entry,"status":"not-observed","row":None,"admission":None,"network_cleanup":None}
        if d.exists() or d.is_symlink():
            try:
                m.need(d.is_dir() and not d.is_symlink(),"idle-row-directory")
                for name,key in (("row.json","row"),("admission.json","admission"),("network-cleanup.json","network_cleanup")):
                    path=d/name
                    if path.exists() or path.is_symlink():receipt[key]=m.identity(path)
                cleanup=check_cleanup(d,entry)
                row=m.json_read(d/"row.json")
                m.need(row["context"]==row_context(entry) and row["entry"]==entry and row["image"]==bound,
                       "idle-retained-row-association")
                admission=validate_admission(d,entry,bound)
                if row["status"]=="passed":
                    validate_passed(d,row,entry,bound,admission,cleanup)
                    host_keys.append(comparable_host(admission));rows.append(row)
                    receipt["status"]="passed"
                else:
                    m.need(row["status"]=="refused" and cleanup["measurement_step_exit"]!=0,"idle-refusal-terminal")
                    validate_wire(d,row,False)
                    receipt["status"]="refused"
            except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError,OverflowError) as error:
                receipt.update(status="structural-refusal",failure_class=type(error).__name__,
                               failure_reason=m.safe_failure(error))
                structural=False
        retained.append(receipt)
    same_host=len(host_keys)==ROWS and all(key==host_keys[0] for key in host_keys)
    eligible=structural and len(rows)==ROWS and same_host
    return {"schema":"fang-231-idle-summary-v1","context":m.context(),"schedule":schedule(),
            "expected_rows":ROWS,"attempted_rows":sum(r["status"]!="not-observed" for r in retained),
            "passed_rows":len(rows),"all_fixed_host_profiles_match":same_host,
            "complete_eligible_comparison":eligible,"complete_exact_readiness_requests":ROWS if eligible else None,
            "raw_rows":retained,"comparison":contrasts(rows) if eligible else None}

def run_one(d,entry,bound,root):
    m.need(os.sysconf("SC_PAGE_SIZE")==4096,"unsupported-host-page-size")
    host_profile=host.host_identity()
    placement=host.run.placements(host_profile["cpu_affinity"])["split"]
    m.need(host.complete_whole_cores(host_profile["topology"],placement),"exact-whole-core-2plus2")
    network=host.network_observation(d,os.environ["FANG_RESEARCH_INIT_CGROUP_NS"],namespace(entry))
    before=obs.tcp_snapshot()
    calibration=host.calibrate_queue()
    after=obs.tcp_snapshot()
    m.save(d/"admission.json",{"context":row_context(entry),"entry":entry,"host":host_profile,
         "placement":placement,"network":network,"calibration":calibration,"page_size":4096,
         "exact_images":bound,"tcp_before_calibration":before,"tcp_after_calibration":after,
         "fresh_namespace_per_row":True,"no_production_changes":True})
    m.need(before==after==ZERO_TCP,"idle-fresh-calibration-tcp")
    row=perform(d,entry,root,placement,bound,after)
    m.need(row["status"]=="passed","idle-row-refused")

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--row",type=int)
    group.add_argument("--cleanup",type=int,nargs=2,metavar=("ROW","STATUS"))
    group.add_argument("--replay",action="store_true")
    args=parser.parse_args()
    root=Path(os.environ["RUNNER_TEMP"])/"231"; out=root/"output"
    verify_owner.main()
    if args.cleanup is not None:
        index,status=args.cleanup;entry=entry_at(index)
        check_cleanup(m.row_dir(out,entry),entry,status)
        return
    bound=strict_images(out,root)
    if args.replay:
        value=inspect_all(out,bound)
        m.save(out/"idle-independent-replay.json",value)
        m.need(value["complete_eligible_comparison"] is True,"idle-no-complete-eligible-comparison")
        print("Exact whole 12-row idle residency replay PASS; no active workload comparison.")
        return
    entry=entry_at(args.row)
    m.need(os.environ["FANG_RESEARCH_ROW"]==str(args.row),"idle-wrapper-row-index")
    d=m.row_dir(out,entry)
    expected_prep(d,entry)
    run_one(d,entry,bound,root)

if __name__=="__main__":
    try:main()
    except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError,OverflowError) as error:
        print("Idle worker residency refused: "+type(error).__name__,file=sys.stderr)
        raise SystemExit(1) from None
