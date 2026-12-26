"""Finite hosted-only malformed owner, source-role and whole-cell controls."""
import copy
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parent))
import owner_observe as observe
import owner_measure as measure
import strict_build_inputs as source
import check_native as native

BASE = [3,3,4,12,9,4,8,3,0,0,176,8,160,8,96,27]


def line(values):
    return "RSS-OWNER 1 "+" ".join(map(str,values))


class OwnerObservationControls(unittest.TestCase):
    def test_exact_scalar_owner_checkpoint(self):
        val=observe.parse_owner(line(BASE),3,20)
        self.assertEqual(val["requested_queue_slot_bytes_not_rss"],704)
        self.assertEqual(val["queued_job_type_bytes_not_initialized_or_rss"],528)
        self.assertEqual(val["taken_not_yet_successful_finish_receipt"],1)
        self.assertEqual(val["last_producer_append_checkpoint_bytes_not_current_owner"],0)
        self.assertIsNone(val["actual_receiver_charge_count"])
        appended=BASE.copy()
        appended[7]=4
        self.assertEqual(observe.parse_owner(line(appended),3,20)
                         ["last_producer_append_checkpoint_bytes_not_current_owner"],27)
        idle=[1,0,0,0,0,0,0,0,0,0,176,8,160,8,96,27]
        self.assertEqual(observe.parse_owner(line(idle),1,0)["capacity"],0)
        quiet=[6,0,16,12,12,9,12,0,0,0,176,8,160,8,96,27]
        self.assertEqual(observe.parse_owner(line(quiet),6,12)["capacity"],16)

    def test_reject_fields_and_grammar(self):
        for index,value in ((0,6),(1,4),(1,1024),(2,8),(2,3),(3,21),(4,10),(5,2),
                            (6,10),(6,7),(7,0),(7,5),(8,1),(9,1),(10,16001),(10,64),
                            (11,3),(12,177),(13,3),(14,0),(15,26)):
            mutant=BASE.copy()
            mutant[index]=value
            with self.subTest(index=index,value=value),self.assertRaises(ValueError):
                observe.parse_owner(line(mutant),3,20)
        for malformed in (line(BASE)+" ",line(BASE)+" 0",line(BASE).replace("RSS-OWNER 1","RSS-OWNER 2"),
                          line(BASE).replace(" 3 3"," 03 3",1),line(BASE).replace(" 3 3"," -3 3",1),
                          line(BASE).replace(" 3 3"," 3\t3",1),line(BASE)+"\n",
                          "READY 123",line(BASE).replace(" 27"," /secret",1)):
            with self.subTest(malformed=malformed),self.assertRaises(ValueError):
                observe.parse_owner(malformed,3,20)
        for peak,size,cap in ((0,176,0),(1,176,4),(4,176,4),(5,176,8),(1023,176,1024),
                              (1,2048,1),(3,2048,4)):
            self.assertEqual(observe.queue_capacity(peak,size),cap)

    def network(self):
        initial,private="net:[12]","net:[34]"
        links=[{"ifname":"lo","flags":["LOOPBACK","UP","LOWER_UP"]}]
        creds=(1001,1001,1001,1001)
        caps={k:"0000000000000000" for k in ("CapPrm","CapEff","CapAmb")}
        args=(initial,private,private,links,[],[],1001,1001,creds,caps)
        return args,observe.validate_network(*args)

    def test_exact_isolated_network_shape(self):
        args,good=self.network()
        self.assertEqual(good["namespace_name"],"fang-565-passive-owner-residency")
        self.assertTrue(good["loopback_only"])
        self.assertEqual(good["nonlocal_routes4"],[])
        self.assertEqual(good["nonlocal_routes6"],[])
        self.assertEqual(good["links"],[{"ifname":"lo","flags":["LOOPBACK","LOWER_UP","UP"]}])
        self.assertEqual(good["process"]["network_namespace"],"net:[34]")
        caps=args[-1];links=args[3]
        for index,value in (
            (0,"net:[34]"),(1,"net:[56]"),(2,"net:[12]"),(2,"net:[0]"),(2,"net:[34] extra"),
            (3,[]),(3,[*links,{"ifname":"eth0","flags":["UP"]}]),
            (3,[{"ifname":"eth0","flags":["UP","LOOPBACK"]}]),
            (3,[{"ifname":"lo","flags":["LOOPBACK"]}]),(3,[{"ifname":"lo","flags":"UP"}]),
            (4,[{"dst":"default"}]),(5,[{"dst":"2001:db8::/64"}]),
            (6,0),(7,0),(8,(0,0,1001,1001)),(8,(1001,1002,1001,1001)),
            (9,{k:v for k,v in caps.items() if k!="CapAmb"}),
            (9,{**caps,"CapEff":"0000000000000001"}),
            (9,{**caps,"CapPrm":"0000000000000001"}),
            (9,{**caps,"CapAmb":"0000000000000001"})):
            bad=list(args);bad[index]=value
            with self.assertRaises(ValueError,msg=str(index)):observe.validate_network(*bad)
        status="CapPrm:\t0000000000000000\nCapEff:\t0000000000000000\nCapAmb:\t0000000000000000\n"
        self.assertEqual(observe.status_caps(status),caps)
        with self.assertRaises(ValueError):observe.status_caps(status+"CapEff:\t0000000000000000\n")

    def test_row_network_bound_all_actual_phase_parent_and_server(self):
        _,network=self.network();w=network["process"]
        pair={"parent":w,"server":w}
        row={"server_network_witness_before":pair,
             "server_network_witness_after":pair,
             "warmup_tcp":{"network_before":pair,"network_after":pair},
             "tcp":{"network_before":pair,"network_after":pair}}
        env={"FANG_RESEARCH_INIT_NET_NS":"net:[12]","FANG_RESEARCH_EXPECT_NET_NS":"net:[34]",
             "FANG_RESEARCH_UID":"1001","FANG_RESEARCH_GID":"1001"}
        with mock.patch.dict(os.environ,env):
            self.assertEqual(observe.validate_row_network(row),"net:[34]")
            for role,key,part in (("parent","server_network_witness_before",None),
                                  ("server","server_network_witness_after",None),
                                  ("parent","warmup_tcp","network_before"),
                                  ("server","warmup_tcp","network_after"),
                                  ("parent","tcp","network_before"),
                                  ("server","tcp","network_after")):
                bad=copy.deepcopy(row)
                target=bad[key] if part is None else bad[key][part]
                # Replace a leaf rather than mutating shared synthetic aliases.
                detached={**target,role:{**target[role],"network_namespace":"net:[12]"}}
                if part is None:
                    bad[key]=detached
                else:
                    bad[key][part]=detached
                with self.subTest(role=role,key=key,part=part),self.assertRaises(ValueError):
                    observe.validate_row_network(bad)

    def test_cleanup_exact_identity_and_named_absence(self):
        _,network=self.network()
        prep={"schema":"fang-565-passive-network-preparation-v1.1","network_namespace":"net:[34]",
              "init_network_namespace":"net:[12]","research_commit":"head","run_id":"run","attempt":"1",
              "namespace_name":observe.NETNS_NAME,"prepared":True,"uid":1001,"gid":1001,"init_cgroup_ns":"cgroup:[42]"}
        cleanup={"schema":"fang-565-passive-network-cleanup-v1.1","research_commit":"head","run_id":"run",
                 "attempt":"1","namespace_name":observe.NETNS_NAME,"network_namespace":"net:[34]",
                 "removed":True,"measurement_step_exit":0}
        args=(prep,cleanup,network,"net:[12]",True,"head","run","1")
        measure.clean_namespace(*args)
        for index,value in ((0,{**prep,"prepared":False}),(0,{**prep,"uid":0}),(0,{**prep,"init_cgroup_ns":"cgroup:[0]"}),
                            (1,{**cleanup,"removed":False}),(1,{**cleanup,"measurement_step_exit":False}),
                            (1,{**cleanup,"measurement_step_exit":1}),(1,{**cleanup,"network_namespace":"net:[56]"}),
                            (1,{**cleanup,"run_id":"other"}),(3,"net:[34]"),(4,False),(4,1)):
            bad=list(args);bad[index]=value
            with self.subTest(index=index,value=value),self.assertRaises(ValueError):
                measure.clean_namespace(*bad)

    def test_exact_fixture_role_and_bytes(self):
        repo=Path(__file__).resolve().parents[2]
        original=Path(__file__).with_name("owned_server.rt").resolve()
        observed=Path(__file__).with_name("owned_observed_server.rt").resolve()
        self.assertTrue(native.exact_arm(native.HEAD,native.HEAD_TREE,"owned-observed"))
        self.assertFalse(native.exact_arm(native.BASE,native.BASE_TREE,"owned-observed"))
        self.assertFalse(native.exact_arm(native.HEAD,native.BASE_TREE,"owned-observed"))
        self.assertEqual(source.digest(source.fixture_bytes("owned-observed",repo,observed))["sha256"],
                         source.FIXTURE_PINS["owned-observed"]["sha256"])
        for role,fixture in (("owned-observed",original),("owned",observed),("owned-observed",None),
                             ("ordinary",observed)):
            with self.subTest(role=role),self.assertRaises(ValueError):
                source.fixture_bytes(role,repo,fixture)
        with tempfile.TemporaryDirectory() as temp:
            fake=Path(temp)/"owned_observed_server.rt"
            fake.write_bytes(observed.read_bytes()+b"\n")
            with self.assertRaises(ValueError):
                source.fixture_bytes("owned-observed",repo,fake)
            fake.unlink()
            fake.symlink_to(observed)
            with self.assertRaises(ValueError):
                source.fixture_bytes("owned-observed",repo,fake)

    def test_whole_cell_not_rescued(self):
        rows=[{"rep":rep,"cell":cell[0],"arm":arm,"status":"observed-diagnostic",
               "validated":{"flags":[],"metrics":{k:1.0 for k in measure.METRICS}}}
              for rep,cell,arm in observe.schedule()]
        self.assertEqual(len(rows),36)
        result=measure.overhead(rows)
        self.assertEqual(result["mixed-20-1000"]["status"],
                         "descriptive-paired-overhead-not-performance-acceptance")
        self.assertEqual(len(result["mixed-20-1000"]["overhead"]),5)
        self.assertNotIn("overhead",result["mixed-20-8000"])
        altered=copy.deepcopy(rows)
        altered[0]["status"]="observed-load-refused"
        altered[0]["validated"]["flags"]=["tcp-noise"]
        result=measure.overhead(altered)
        self.assertEqual(result["mixed-20-1000"]["status"],"whole-cell-refused-no-overhead-comparison")
        self.assertNotIn("overhead",result["mixed-20-1000"])


if __name__=="__main__":
    unittest.main()
