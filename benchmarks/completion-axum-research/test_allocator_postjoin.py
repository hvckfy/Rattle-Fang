"""Finite hosted-only exact post-scope marker, barrier, and comparison refusals."""
import copy
from pathlib import Path
import sys
import stat
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parent))
import allocator_observe as observe
import allocator_measure as measure
import strict_build_inputs as source
import check_native as native

COUNT=9216
QUIET={"capacity":512,"submitted":COUNT,"taken":COUNT,"max_queued":512,
       "completed":COUNT,"checkpoint":0,"queued":0,"closed":0,"failed":0}
IDENTITY={"pid":42,"start":456,"proc":[7,11],"exe":[8,12],"stdin_pipe":[9,13]}
NET={"parent":{"network_namespace":"net:[34]"},"server":{"network_namespace":"net:[34]"}}
BASE_TIME=10_000_000_000


def marker(stage):
    return f"RSS-POSTJOIN 1 {stage} 512 {COUNT} {COUNT} 512 {COUNT} 0 0 1 0"


def snapshot(phase,at):
    witness={"identity":IDENTITY,"threads":[42],"status_threads":1,"fd_ids":[0,1,2],
             "fd_kinds":["control-pipe","stdout-file","stderr-file"],"stdin_same_pipe":True,"network":NET}
    snap={"phase":phase,"actual_held_or_queued_request_ownership":"unavailable-from-passive-procfs",
          "status_bytes_except_threads":{"Threads":1},
          "fd_categories":{"enumerated":3,"categories":{"pipe":1,"other":2},
                           "not_owned_or_queued_requests":True},
          "started_monotonic_ns":at,"finished_monotonic_ns":at+100}
    return {"phase":phase,"before":copy.deepcopy(witness),"after":copy.deepcopy(witness),"snapshot":snap,
            "capture_started_ns":at-10,"capture_finished_ns":at+110,
            "capture_duration_ns":120,"snapshot_duration_ns":100}


def valid_row(arm="allocator-R"):
    a=observe.TREATMENT[arm]
    d={"command":"D","sent_ns":BASE_TIME+100,"seen_ns":BASE_TIME+200,
       "marker":marker(1),"record":observe.parse_joined(marker(1),1,QUIET,COUNT)}
    t={"command":a,"sent_ns":BASE_TIME+500,"seen_ns":BASE_TIME+600,
       "marker":marker(2),"record":observe.parse_joined(marker(2),2,QUIET,COUNT)}
    phases=[snapshot(observe.JOINED_PHASES[0],BASE_TIME+300),
            snapshot(observe.JOINED_PHASES[1],BASE_TIME+700),
            snapshot(observe.JOINED_PHASES[2],BASE_TIME+800+1_000_000_000)]
    x={"command":"X","sent_ns":BASE_TIME+1000+1_000_000_000}
    return {"arm":arm,"client_exit_code":0,"unpaced_waits":1024,
            "server_process_identity":copy.deepcopy(IDENTITY),"physical_files":{"server":[8,12]},
            "client_finished_ns":BASE_TIME-100,"server_network_witness_after":copy.deepcopy(NET),
            "snapshots":[{"finished_monotonic_ns":BASE_TIME,"owner":{"record":copy.deepcopy(QUIET)}}],
            "intervention":{"commands":[d,t,x],"snapshots":phases,
                            "timing":{"action_marker_to_post_snapshot_start_ns":100,
                                      "capture_durations_ns":[120]*3,"snapshot_durations_ns":[100]*3}}}


def memory(n):
    f={"Rss":n,"Pss":n,"Anonymous":n,"Private_Dirty":n}
    return {"smaps_rollup_bytes":f,"map_projection":{"categories":{"private_anon_writable":f}}}


class AllocatorPostjoinControls(unittest.TestCase):
    def test_exact_closed_marker(self):
        for stage in (1,2):
            good=observe.parse_joined(marker(stage),stage,QUIET,COUNT)
            self.assertEqual(good["closed"],1)
            self.assertEqual(good["completed"],COUNT)
        fields=marker(1).split(" ")
        for index,value in ((2,"2"),(3,"513"),(4,"9215"),(5,"9217"),(6,"511"),
                            (7,"9215"),(8,"1"),(9,"1"),(10,"0"),(11,"1")):
            bad=fields.copy();bad[index]=value
            with self.subTest(index=index),self.assertRaises(ValueError):
                observe.parse_joined(" ".join(bad),1,QUIET,COUNT)
        for malformed in (marker(1)+" 0",marker(1)+" ",marker(1)+"\n",
                          marker(1).replace("RSS-POSTJOIN 1","RSS-POSTJOIN 2"),
                          marker(1).replace(" 512"," 0512",1),marker(1).replace(" 512"," -1",1)):
            with self.subTest(malformed=malformed),self.assertRaises(ValueError):
                observe.parse_joined(malformed,1,QUIET,COUNT)
        with self.assertRaises(ValueError):
            observe.parse_joined(marker(1),1,QUIET,COUNT+1)

    def test_exact_owning_control_pipe(self):
        fifo=SimpleNamespace(st_mode=stat.S_IFIFO|0o600,st_dev=9,st_ino=13)
        self.assertEqual(observe.same_control_pipe(fifo,fifo),[9,13])
        for fields in ({"st_dev":10},{"st_ino":14},{"st_mode":stat.S_IFREG|0o600}):
            altered=SimpleNamespace(**(vars(fifo)|fields))
            with self.subTest(fields=fields,direction="parent"),self.assertRaises(ValueError):
                observe.same_control_pipe(altered,fifo)
            with self.subTest(fields=fields,direction="child"),self.assertRaises(ValueError):
                observe.same_control_pipe(fifo,altered)
        bad=SimpleNamespace(st_mode=stat.S_IFIFO|0o600,st_dev=9,st_ino=0)
        with self.assertRaises(ValueError):observe.same_control_pipe(bad,bad)

    def test_exact_postjoin_barrier_and_command_order(self):
        cell=observe.CELLS[0]
        # Original map projection controls remain in test_owner_observe.
        # Isolate the newly added witness/time predicates here.
        with mock.patch.object(observe,"validate_maps"):
            for arm in observe.TREATMENT:
                observe.validate_intervention(valid_row(arm),cell)
            for key,mutate in (
                ("repeat",lambda r:r["intervention"]["commands"].append(r["intervention"]["commands"][1])),
                ("early",lambda r:r["intervention"]["commands"][0].update(sent_ns=BASE_TIME-1)),
                ("wrong-choice",lambda r:r["intervention"]["commands"][1].update(command="C")),
                ("wrong-end",lambda r:r["intervention"]["commands"][2].update(command="R")),
                ("missing-marker",lambda r:r["intervention"]["commands"][1].pop("marker")),
                ("stale-count",lambda r:r["intervention"]["commands"][1]["record"].update(completed=1)),
                ("future-scope",lambda r:r["intervention"]["snapshots"][0]["snapshot"].update(finished_monotonic_ns=BASE_TIME+900)),
                ("early-one-second",lambda r:r["intervention"]["snapshots"][2]["snapshot"].update(started_monotonic_ns=BASE_TIME+999)),
                ("extra-kernel-thread",lambda r:r["intervention"]["snapshots"][0]["before"].update(threads=[42,43])),
                ("extra-fd",lambda r:r["intervention"]["snapshots"][1]["after"].update(fd_ids=[0,1,2,3])),
                ("socket",lambda r:r["intervention"]["snapshots"][1]["snapshot"]["fd_categories"].update(categories={"pipe":1,"socket":1,"other":1})),
                ("changed-pid",lambda r:r["intervention"]["snapshots"][2]["after"]["identity"].update(pid=43)),
                ("detached-exe",lambda r:r["physical_files"].update(server=[8,13])),
                ("detached-pipe",lambda r:r["intervention"]["snapshots"][1]["after"]["identity"].update(stdin_pipe=[9,14])),
                ("pipe-not-bound",lambda r:r["intervention"]["snapshots"][0]["before"].update(stdin_same_pipe=False)),
                ("forged-duration",lambda r:r["intervention"]["snapshots"][1].update(snapshot_duration_ns=1)),
                ("forged-immediate",lambda r:r["intervention"]["timing"].update(action_marker_to_post_snapshot_start_ns=101)),
                ("wrong-net",lambda r:r["intervention"]["snapshots"][2]["after"]["network"]["server"].update(network_namespace="net:[12]")),
                ("failed-client",lambda r:r.update(client_exit_code=1)),
            ):
                row=valid_row()
                mutate(row)
                with self.subTest(key=key),self.assertRaises((ValueError,KeyError)):
                    observe.validate_intervention(row,cell)
        # Internally consistent but too-late observation must fail the fixed
        # immediate bound, not a malformed receipt/order check.
        row=valid_row()
        shift=observe.IMMEDIATE_LIMIT_NS+1
        for record in row["intervention"]["snapshots"][1:]:
            record["capture_started_ns"]+=shift;record["capture_finished_ns"]+=shift
            record["snapshot"]["started_monotonic_ns"]+=shift
            record["snapshot"]["finished_monotonic_ns"]+=shift
        row["intervention"]["commands"][2]["sent_ns"]+=shift
        row["intervention"]["timing"]["action_marker_to_post_snapshot_start_ns"]+=shift
        with mock.patch.object(observe,"validate_maps"):
            with self.assertRaises(ValueError):
                observe.validate_intervention(row,cell)
        # Internally consistent but overly long snapshot/capture is refused.
        record=snapshot(observe.JOINED_PHASES[0],BASE_TIME)
        shift=observe.SNAPSHOT_LIMIT_NS
        record["snapshot"]["finished_monotonic_ns"]+=shift
        record["capture_finished_ns"]+=shift
        record["capture_duration_ns"]+=shift;record["snapshot_duration_ns"]+=shift
        with mock.patch.object(observe,"validate_maps"),self.assertRaises(ValueError):
            observe.validate_joined_snapshot(record,IDENTITY,NET)
        observe.validate_intervention({"arm":"base-U1","intervention":None,"server_process_identity":None},cell)
        with self.assertRaises(ValueError):
            observe.validate_intervention({"arm":"owned-U1","intervention":{},"server_process_identity":None},cell)

    def test_same_image_two_pairs_no_refusal_rescue(self):
        rows=[]
        for rep,cell,arm in observe.schedule():
            row={"rep":rep,"cell":cell[0],"arm":arm,"status":"observed-diagnostic",
                 "validated":{"flags":[]},"snapshots":[memory(16384)]}
            if arm in observe.TREATMENT:
                delta=1024 if arm=="allocator-C" else 4096
                row.update(binary_identity={"server":{"sha256":"same"}},physical_files={"server":[1,2 if arm=="allocator-C" else 3]},
                           intervention={"snapshots":[{"snapshot":memory(8192)},
                               {"snapshot":memory(8192-delta)},{"snapshot":memory(8192-delta)}]})
            rows.append(row)
        self.assertEqual(len(rows),16)
        result=measure.comparison(rows)
        for cell in observe.CELLS:
            good=result[cell[0]]
            self.assertEqual(good["status"],"descriptive-paired-postjoin-memory-only")
            self.assertEqual(len(good["post_scope_allocator_pairs"]),2)
            self.assertEqual(len(good["original_U_references"]),4)
            self.assertEqual(good["post_scope_allocator_pairs"][0]["release_minus_noop_action_delta"]["rollup_Rss"],-3072)
        bad=copy.deepcopy(rows)
        bad[0]["status"]="observed-load-refused"
        bad[0]["validated"]["flags"]=["tcp-noise"]
        result=measure.comparison(bad)
        self.assertEqual(result["mixed-20-1000"]["status"],"whole-cell-refused-no-allocator-comparison")
        self.assertNotIn("post_scope_allocator_pairs",result["mixed-20-1000"])
        alias=copy.deepcopy(rows)
        for r in alias:
            if r["arm"]=="allocator-R":
                r["physical_files"]["server"]=[1,2]
        with self.assertRaises(ValueError):
            measure.comparison(alias)

    def test_additive_exact_fixture_role(self):
        repo=Path(__file__).resolve().parents[2]
        fixture=Path(__file__).with_name("owned_allocator_postjoin_server.rt").resolve()
        old=Path(__file__).with_name("owned_observed_server.rt").resolve()
        role="owned-allocator-postjoin"
        self.assertTrue(native.exact_arm(native.HEAD,native.HEAD_TREE,role))
        self.assertFalse(native.exact_arm(native.BASE,native.BASE_TREE,role))
        self.assertEqual(source.digest(source.fixture_bytes(role,repo,fixture))["sha256"],
                         source.FIXTURE_PINS[role]["sha256"])
        with self.assertRaises(ValueError):
            source.fixture_bytes(role,repo,old)
        with self.assertRaises(ValueError):
            source.fixture_bytes("owned-observed",repo,fixture)
        self.assertEqual([x[0] for x in observe.EARLY_CONTROLS],
                         ["eof","early-d","early-c","early-r","early-x","unknown","seventh-s"])


if __name__=="__main__":
    unittest.main()
