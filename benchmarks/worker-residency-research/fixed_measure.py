#!/usr/bin/env python3
"""Fresh-namespace qualification of the sole fixed 1600/s synchronous 20 ms schedule."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import measure as m
import idle_measure as idle
import host
import observe as obs
import verify_owner
import fixed_client_phase as f
from measure import (need,identity,save,sha,safe_failure,pinned,ready_port,listener_identity,
                     complete_park,snapshot,phase_run,write_phase,close_server,
                     SEC,ROW_CAP,START_CAP,CORE_CAP,QUIET,QUIET_SLACK,CLIENTS,
                     REQUESTS_PER_CLIENT,BATCH,WARMUP_PER_CLIENT,PHASES)

# Two mirrored complete 20 ms blocks, every geometry exactly twice.
# This is a new qualification, not a comparison or historical subset.
BLOCKS=(((20,"CBA"),),((20,"ABC"),))
ROWS=6
ZERO_TCP={key:0 for key in obs.TCP_FIELDS}

def schedule():
    result=[]
    for block,parts in enumerate(BLOCKS,1):
        for delay,order in parts:
            for geometry in order:
                workers,queue=m.GEOMETRIES[geometry]
                result.append({"index":len(result)+1,"block":block,"geometry":geometry,
                               "wait_ms":delay,"workers":workers,"queue_capacity":queue,
                               "total_slots":workers+queue,"clients":CLIENTS,
                               "requests_per_client":REQUESTS_PER_CLIENT,"batch":BATCH})
    return result

def entry_at(index):
    m.need(type(index) is int and 1<=index<=ROWS,"active-row-index")
    return schedule()[index-1]

def namespace(entry):
    m.need(entry==entry_at(entry["index"]),"active-exact-entry")
    return f"fang-231-fixed-{entry['index']:02d}"

def row_context(entry):
    return {**m.context(),"row_index":entry["index"],"namespace_name":namespace(entry)}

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
           "active-network-preparation")
    limits=value["original_rlimits"]
    m.need(type(limits) is dict and set(limits)=={"STACK","AS","NPROC","NOFILE"}
           and all(type(pair) is dict and set(pair)=={"soft","hard"}
                   and all(type(v) is int and v>=-1 for v in pair.values()) for pair in limits.values()),
           "active-network-resource-limits")
    return value

def clean_namespace_record(cleanup,prep,entry,status):
    ctx=row_context(entry)
    m.need(type(status) is int and 0<=status<=255
           and type(cleanup) is dict and set(cleanup)=={"schema","research_commit","run_id","attempt",
              "row_index","namespace_name","network_namespace","removed","namespace_empty",
              "namespace_identity_verified","namespace_roster_read_success","measurement_step_exit",
              "fresh_handle_absent_before_add"}
           and cleanup["schema"]=="fang-231-fixed-network-cleanup-v1"
           and all(cleanup[key]==ctx[key] for key in ("research_commit","run_id","attempt","row_index","namespace_name"))
           and type(cleanup["row_index"]) is type(cleanup["measurement_step_exit"]) is int
           and cleanup["network_namespace"]==prep["network_namespace"]
           and cleanup["measurement_step_exit"]==status
           and all(cleanup[key] is True for key in ("removed","namespace_empty","namespace_identity_verified",
                      "namespace_roster_read_success","fresh_handle_absent_before_add")),
           "active-network-cleanup")
    return cleanup

def check_cleanup(out,entry,status=None):
    prep=expected_prep(out,entry)
    value=m.json_read(out/"network-cleanup.json")
    clean_namespace_record(value,prep,entry,value["measurement_step_exit"] if status is None else status)
    ns=Path("/run/netns",namespace(entry))
    m.need(os.readlink("/proc/self/ns/net")==prep["init_network_namespace"]
           and (os.getuid(),os.geteuid(),os.getgid(),os.getegid())==(prep["uid"],prep["uid"],prep["gid"],prep["gid"])
           and not ns.exists() and not ns.is_symlink(),"active-outer-namespace-cleanup")
    return value

def perform(d,entry,root,placement,bound,tcp_initial):
    row_start=time.monotonic_ns()
    row={"schema":"fang-231-fixed-rate-qualification-row-v1","context":row_context(entry),"entry":entry,"image":bound,
         "status":"refused","failure_stage":None,"phases":{},"client_phases":{},"cleanup":None,"cleanup_failure":None}
    workers=entry["workers"]; main_binary=root/"bin/base"; client=root/"bin/client"; fixed_client=root/"bin/fixed-client"
    sc,cc=placement["server"],placement["client"]
    process=None; stage="preflight"; cleanup_safe=True
    with tempfile.TemporaryFile() as server_err:
        try:
            need(identity(main_binary)==bound["server"] and identity(client)==bound["client"]
                 and identity(fixed_client)==bound["fixed_client"],"immutable-live-image")
            parent_witness=host.process_witness()
            tcp0=obs.tcp_snapshot()
            row["tcp_initial"]=tcp0
            need(tcp_initial==tcp0==ZERO_TCP,"active-fresh-calibrated-tcp")
            stage="startup"
            argv=pinned((main_binary,f"--workers={workers}",f"--queue={entry['queue_capacity']}",f"--wait-ms={entry['wait_ms']}"),sc)
            process=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=server_err,
                                     env=dict(os.environ),start_new_session=True,bufsize=0)
            startup_deadline=row_start+START_CAP
            port=ready_port(process,startup_deadline)
            proc=Path("/proc")/str(process.pid); start=host.pid_start(proc)
            stdin_link=os.readlink(Path("/proc/self/fd")/str(process.stdin.fileno()))
            need(re.fullmatch(r"pipe:\[[0-9]+\]",stdin_link) is not None,"controller-stdin-pipe")
            listener,row["listener_before"]=listener_identity(process,main_binary,start,port,sc)
            row["network_before"]=host.bound_network(process.pid)
            need(row["network_before"]["parent"]==parent_witness,"namespace-parent-changed")
            initial=complete_park(proc,process,main_binary,start,sc,workers,listener,stdin_link,startup_deadline)
            stage="P0"
            p0,a=snapshot(process,main_binary,start,sc,workers,listener,stdin_link,"P0",initial,row_start,sink=row["phases"])
            row["phases"]["P0"]=p0
            row["tcp_before_first_request"]=obs.tcp_snapshot()
            need(obs.tcp_delta(tcp0,row["tcp_before_first_request"])=={k:0 for k in obs.TCP_FIELDS},"startup-tcp-noise")
            stage="readiness"
            v,end,_,original=phase_run(client,cc,port,1,1,1,5,stagger_ms=0)
            row["readiness_end_offset_ns"]=end-row_start
            write_phase(d,"readiness",v,row,original)
            need(v["tcp_before"]==v["tcp_after"]==ZERO_TCP,"active-readiness-tcp-noise")
            stage="P1"
            p1,b=snapshot(process,main_binary,start,sc,workers,listener,stdin_link,"P1",origin=row_start,sink=row["phases"])
            row["phases"]["P1"]=p1
            stage="warmup"
            clock=host.process_clock(process,main_binary,start)
            v,end,_,original=f.phase_run(fixed_client,cc,port,WARMUP_PER_CLIENT,15,process,main_binary,start,clock)
            row["warmup_end_offset_ns"]=end-row_start
            f.write_phase(d,"warmup",v,row,original,WARMUP_PER_CLIENT)
            need(v["tcp_before"]==v["tcp_after_preconnect"]==v["tcp_pre_go"]==v["tcp_after"]==ZERO_TCP,
                 "fixed-warmup-tcp-noise")
            stage="measurement"
            clock=host.process_clock(process,main_binary,start)
            before_tasks=obs.read_cohort(proc,process.pid,workers,sc,time.monotonic_ns()+CORE_CAP,roles=False)
            need(obs.task_ids(before_tasks)==a["parked"]["ids"],"before-measured-roster-changed")
            def after_measured(end):
                need(time.monotonic_ns()-end<=500_000_000,"P2-start-too-late")
                return snapshot(process,main_binary,start,sc,workers,listener,stdin_link,"P2",origin=row_start,sink=row["phases"])
            v,end,p2_pair,original=f.phase_run(fixed_client,cc,port,REQUESTS_PER_CLIENT,45,
                                              process,main_binary,start,clock,after_measured)
            row["measurement_end_offset_ns"]=end-row_start
            if p2_pair is not None:
                p2,c=p2_pair; row["phases"]["P2"]=p2
            f.write_phase(d,"measured",v,row,original,REQUESTS_PER_CLIENT)
            need(v["tcp_before"]==v["tcp_after_preconnect"]==v["tcp_pre_go"]==v["tcp_after"]==ZERO_TCP,
                 "fixed-measured-tcp-noise")
            row["measured_cpu"]=v["server_cpu"]["result"]
            row["measured_client_cpu_ns"]=v["child_cpu_ns"]
            row["measured_inner_client_cpu_ns"]=v["inner_client_cpu_ns"]
            need(p2_pair is not None,"missing-P2-observation")
            row["activity"]=obs.task_activity(before_tasks,c["tasks"],workers,a["parked"]["controller"],process.pid)
            stage="P3"
            target=end+QUIET
            wait_ns=target-time.monotonic_ns()
            if wait_ns>0:time.sleep(wait_ns/SEC)
            p3,q=snapshot(process,main_binary,start,sc,workers,listener,stdin_link,"P3",origin=row_start,page0=a,sink=row["phases"])
            row["phases"]["P3"]=p3
            row["quiet_target_offset_ns"]=target-row_start
            row["quiet_start_lateness_ns"]=p3["offset_ns"]-row["quiet_target_offset_ns"]
            need(0<=row["quiet_start_lateness_ns"]<=QUIET_SLACK,"quiet-start-outside-window")
            row["quiet_same_cohort_fd_wait_identities"]=obs.same_quiet(a,q)
            row["page_neighborhood"]=obs.page_summary(a["flags"],q["flags"],workers)
            row["tcp_final"]=obs.tcp_snapshot()
            row["tcp_total_delta"]=obs.tcp_delta(tcp0,row["tcp_final"])
            need(row["tcp_total_delta"]=={k:0 for k in obs.TCP_FIELDS},"whole-row-tcp-noise")
            final_listener,receipt=listener_identity(process,main_binary,start,port,sc)
            row["listener_after"]=receipt
            row["network_after"]=host.bound_network(process.pid)
            need(final_listener==listener and row["network_after"]==row["network_before"],"final-listener-or-namespace-changed")
            need(identity(main_binary)==bound["server"] and identity(client)==bound["client"]
                 and identity(fixed_client)==bound["fixed_client"],"final-immutable-image")
            row["status"]="passed"
        except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError,OverflowError) as error:
            row.update(status="refused",failure_stage=stage,failure_class=type(error).__name__,
                       failure_reason=safe_failure(error))
        finally:
            if process is not None:
                try:
                    row["cleanup"]=close_server(process,server_err)
                    need(row["cleanup"]["reaped"] is True,"server-cleanup-failed")
                    if not idle.clean_server(row["cleanup"]):
                        row.update(status="refused",failure_stage=row["failure_stage"] or "shutdown",
                                   cleanup_failure={"class":"Refused","reason":"fixed-server-cleanup"})
                except (OSError,ValueError,subprocess.SubprocessError) as error:
                    cleanup_safe=process.poll() is not None
                    row.update(status="refused",failure_stage=row["failure_stage"] or "shutdown",
                               cleanup_failure={"class":type(error).__name__,"reason":safe_failure(error)})
            try:
                row["tcp_after_server_cleanup"]=obs.tcp_snapshot()
                if "tcp_initial" in row:
                    row["tcp_through_cleanup_delta"]=obs.tcp_delta(row["tcp_initial"],row["tcp_after_server_cleanup"])
                    need(row["tcp_through_cleanup_delta"]==ZERO_TCP,"fixed-cleanup-tcp-noise")
                else:need(False,"active-no-startup-tcp")
            except (OSError,ValueError,TypeError,KeyError) as error:
                row.update(status="refused",failure_stage=row["failure_stage"] or "shutdown",
                           cleanup_failure={"class":type(error).__name__,"reason":safe_failure(error),
                                            "previous":row["cleanup_failure"]})
            row["row_wall_ns"]=time.monotonic_ns()-row_start
            if row["row_wall_ns"]>ROW_CAP:
                row.update(status="refused",failure_stage=row["failure_stage"] or "budget")
            save(d/"row.json",row)
    need(cleanup_safe,"child-cleanup-not-proven")
    return row

def validate_admission(d,entry,bound):
    value=m.json_read(d/"admission.json")
    host_profile=value["host"]; placement=value["placement"]; net=value["network"]
    prep=expected_prep(d,entry)
    calib=value["calibration"]
    idle.validate_host_replay(host_profile,placement,prep)
    m.need(value["context"]==row_context(entry) and value["exact_images"]==bound and value["entry"]==entry
           and value["no_production_changes"] is True and value["fresh_namespace_per_row"] is True
           and value["page_size"]==4096 and type(value["page_size"]) is int
           and value["tcp_before_calibration"]==value["tcp_after_calibration"]==ZERO_TCP
           and f.exactly(value["profile"],f.run_profile())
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
           "active-exact-admission")
    return value

def validate_wire(d,row,passed):
    phases=row["client_phases"]
    dims={"readiness":1,"warmup":WARMUP_PER_CLIENT,"measured":REQUESTS_PER_CLIENT}
    m.need(type(phases) is dict and set(phases)<=set(dims) and (not passed or set(phases)==set(dims)),
           "fixed-exact-client-phase-roster")
    expected={"network-preparation.json","network-cleanup.json","admission.json","row.json"}
    values={}
    for name,record in phases.items():
        path=d/(name+".json"); value=m.json_read(path); original=d/(name+"-stdout.json")
        count=dims[name]
        profile=m.phase_launch("client",1,1,1,1,0)[1] if name=="readiness" else f.profile(count)
        m.need(type(record) is dict and set(record)=={"file","identity","summary","original_stdout"}
               and record["file"]==path.name and record["identity"]==m.identity(path)
               and f.exactly(value["launch_profile"],profile),"fixed-exact-launch-and-row-identity")
        expected.add(path.name);values[name]=value
        if record["original_stdout"] is not None:
            data=m.raw(original,m.RAW_CAP)
            m.need(record["original_stdout"]==value["raw_client_stdout"]==m.strict.digest(data),
                   "fixed-original-wire-binding")
            if name=="readiness":
                projection=m.phase_shape(m.strict.exact_json(data),1,1,1,value["client_exit"],value["outer_wall_ns"])
            else:
                projection,safe=f.project(data,count,value["client_exit"],value["outer_wall_ns"])
                m.need(safe==data,"fixed-retained-wire-projection-safety")
            m.need(f.exactly({key:value[key] for key in projection},projection),"fixed-wire-projection")
            expected.add(original.name)
        else:
            m.need(not original.exists() and not original.is_symlink(),"fixed-unexpected-original-wire")
        if passed or record["summary"] is not None:
            m.need(record["original_stdout"] is not None and value["stderr_sha256"]==m.sha(b""),
                   "fixed-original-success-physical")
            summary=m.validate_client(value,1,1,1) if name=="readiness" else f.eligible(value,count)
            m.need(record["summary"]==summary,"fixed-exact-phase-wire")
        if passed:
            if name=="readiness":
                m.need(value["tcp_before"]==value["tcp_after"]==ZERO_TCP and "server_cpu" not in value,
                       "fixed-readiness-absolute-tcp")
            else:
                m.need(value["tcp_before"]==value["tcp_after_preconnect"]==value["tcp_pre_go"]==value["tcp_after"]==ZERO_TCP,
                       "fixed-phase-absolute-tcp")
    m.need({p.name for p in d.iterdir()}==expected,"fixed-row-file-roster")
    return values

def validate_phase_order(row,values):
    p0,p1,p2,p3=(row["phases"][phase] for phase in PHASES)
    fields=("readiness_end_offset_ns","warmup_end_offset_ns","measurement_end_offset_ns",
            "quiet_target_offset_ns","quiet_start_lateness_ns")
    m.need(all(type(row[k]) is int for k in fields)
           and p0["offset_ns"]+p0["duration_ns"]+values["readiness"]["outer_wall_ns"]<=row["readiness_end_offset_ns"]<=p1["offset_ns"]
           and p1["offset_ns"]+p1["duration_ns"]+values["warmup"]["outer_wall_ns"]<=row["warmup_end_offset_ns"]
           and row["warmup_end_offset_ns"]+values["measured"]["outer_wall_ns"]<=row["measurement_end_offset_ns"]<=p2["offset_ns"]
           and p2["offset_ns"]+p2["duration_ns"]<=p3["offset_ns"]
           and p3["offset_ns"]+p3["duration_ns"]<=row["row_wall_ns"]
           and row["quiet_target_offset_ns"]==row["measurement_end_offset_ns"]+QUIET
           and row["quiet_start_lateness_ns"]==p3["offset_ns"]-row["quiet_target_offset_ns"]
           and 0<=row["quiet_start_lateness_ns"]<=QUIET_SLACK
           and 0<=p2["offset_ns"]-row["measurement_end_offset_ns"]<=500_000_000,
           "active-exact-phase-order")

def validate_passed(d,row,entry,bound,admission,cleanup):
    m.need(row["context"]==row_context(entry) and row["entry"]==entry and row["image"]==bound
           and row["schema"]=="fang-231-fixed-rate-qualification-row-v1" and row["status"]=="passed"
           and row["failure_stage"] is None and row["cleanup_failure"] is None and type(row["row_wall_ns"]) is int and 0<row["row_wall_ns"]<=ROW_CAP
           and list(sorted(row["phases"]))==list(PHASES) and cleanup["measurement_step_exit"]==0,
           "active-complete-row")
    workers=entry["workers"]
    for phase in PHASES:m.validate_phase(row["phases"][phase],phase,workers)
    p0,p1,p2,p3=(row["phases"][phase] for phase in PHASES)
    values=validate_wire(d,row,True)
    validate_phase_order(row,values)
    m.need(row["quiet_same_cohort_fd_wait_identities"] is True and p0["fd_types"]==p3["fd_types"]
           and row["tcp_initial"]==admission["tcp_after_calibration"]==ZERO_TCP
           and obs.tcp_delta(row["tcp_initial"],row["tcp_before_first_request"])==ZERO_TCP
           and row["tcp_total_delta"]==obs.tcp_delta(row["tcp_initial"],row["tcp_final"])==ZERO_TCP
           and row["tcp_through_cleanup_delta"]==obs.tcp_delta(row["tcp_initial"],row["tcp_after_server_cleanup"])==ZERO_TCP
           and row["listener_before"]==row["listener_after"]
           and row["network_before"]==row["network_after"]=={"parent":admission["network"]["process"],
                                                               "server":admission["network"]["process"]}
           and idle.clean_server(row["cleanup"]),"active-exact-phase-order-cohort-cleanup")
    host.verify_listener_receipt(row["listener_before"])
    m.validate_activity(row["activity"],workers)
    m.validate_page_cross(p0,p3,row["page_neighborhood"],workers)
    c=values["measured"]["server_cpu"];r=c["result"]
    m.need(r==host.cpu_delta(c["before"],c["after"],r["ticks_per_second"],r["clock_nominal_resolution_ns"],
                            CLIENTS*REQUESTS_PER_CLIENT,2)
           and row["measured_cpu"]==r and row["measured_client_cpu_ns"]==values["measured"]["child_cpu_ns"]
            and row["measured_inner_client_cpu_ns"]==values["measured"]["inner_client_cpu_ns"],
           "active-exact-measured-cpu-bracket")

def inspect_all(out,bound):
    retained=[]; rows=[];host_keys=[]; structural=True
    expected={m.row_dir(out,entry).name for entry in schedule()}
    if not {p.name for p in out.glob("row-*")}<=expected:structural=False
    for entry in schedule():
        d=m.row_dir(out,entry)
        receipt={"entry":entry,"status":"not-observed","row":None,"admission":None,"network_cleanup":None}
        if d.exists() or d.is_symlink():
            try:
                m.need(d.is_dir() and not d.is_symlink(),"active-row-directory")
                for name,key in (("row.json","row"),("admission.json","admission"),("network-cleanup.json","network_cleanup")):
                    path=d/name
                    if path.exists() or path.is_symlink():receipt[key]=m.identity(path)
                cleanup=check_cleanup(d,entry)
                row=m.json_read(d/"row.json")
                m.need(row["context"]==row_context(entry) and row["entry"]==entry and row["image"]==bound,
                       "active-retained-row-association")
                admission=validate_admission(d,entry,bound)
                host_keys.append(idle.comparable_host(admission))
                if row["status"]=="passed":
                    validate_passed(d,row,entry,bound,admission,cleanup)
                    rows.append(row)
                    receipt["status"]="passed"
                else:
                    m.need(row["status"]=="refused" and cleanup["measurement_step_exit"]!=0,"active-refusal-terminal")
                    validate_wire(d,row,False)
                    receipt["status"]="refused"
            except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError,OverflowError) as error:
                receipt.update(status="structural-refusal",failure_class=type(error).__name__,
                               failure_reason=m.safe_failure(error))
                structural=False
        retained.append(receipt)
    same_host=len(host_keys)==ROWS and all(key==host_keys[0] for key in host_keys)
    eligible=structural and len(rows)==ROWS and same_host
    # Qualification exclusively. No phase medians, A/B difference, partial
    # comparison, throughput or performance ranking are produced here.
    return {"schema":"fang-231-fixed-rate-qualification-summary-v1","context":m.context(),"schedule":schedule(),
            "expected_rows":ROWS,"attempted_rows":sum(r["status"]!="not-observed" for r in retained),
            "passed_rows":len(rows),"all_fixed_host_profiles_match":same_host,
            "complete_qualified_schedule":eligible,
            "complete_exact_readiness_requests":ROWS if eligible else None,
            "complete_exact_warmup_requests":ROWS*CLIENTS*WARMUP_PER_CLIENT if eligible else None,
            "complete_exact_measured_requests":ROWS*CLIENTS*REQUESTS_PER_CLIENT if eligible else None,
            "complete_exact_total_requests":ROWS*(1+CLIENTS*(WARMUP_PER_CLIENT+REQUESTS_PER_CLIENT)) if eligible else None,
            "raw_rows":retained,"comparison":None,
            "scope":"fixed 1600/s synchronous 20 ms qualification only, no active memory or performance comparison"}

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
         "profile":f.run_profile(),
         "fresh_namespace_per_row":True,"no_production_changes":True})
    m.need(before==after==ZERO_TCP,"active-fresh-calibration-tcp")
    row=perform(d,entry,root,placement,bound,after)
    m.need(row["status"]=="passed","active-row-refused")

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--row",type=int)
    group.add_argument("--cleanup",type=int,nargs=2,metavar=("ROW","STATUS"))
    group.add_argument("--replay",action="store_true")
    group.add_argument("--record-build",action="store_true")
    args=parser.parse_args()
    root=Path(os.environ["RUNNER_TEMP"])/"231"; out=root/"output"
    verify_owner.main()
    if args.record_build:
        f.record_build(out,root)
        return
    if args.cleanup is not None:
        index,status=args.cleanup;entry=entry_at(index)
        check_cleanup(m.row_dir(out,entry),entry,status)
        return
    bound=f.images(out,root)
    if args.replay:
        value=inspect_all(out,bound)
        m.save(out/"fixed-rate-qualification-independent-replay.json",value)
        m.need(value["complete_qualified_schedule"] is True,"active-no-complete-qualified-schedule")
        print("Exact whole six-row fixed 1600/s qualification PASS; no active comparison or performance claim.")
        return
    entry=entry_at(args.row)
    m.need(os.environ["FANG_RESEARCH_ROW"]==str(args.row),"active-wrapper-row-index")
    d=m.row_dir(out,entry)
    expected_prep(d,entry)
    run_one(d,entry,bound,root)

if __name__=="__main__":
    try:main()
    except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError,OverflowError) as error:
        print("Fixed 1600/s worker residency qualification refused: "+type(error).__name__,file=sys.stderr)
        raise SystemExit(1) from None
