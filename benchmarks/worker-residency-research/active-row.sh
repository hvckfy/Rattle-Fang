#!/usr/bin/env bash
# One fixed fresh per-row active qualification namespace; never enter/delete an existing handle.
set -euo pipefail
[[ $# -eq 1 && "$1" =~ ^([1-9]|1[0-2])$ ]]
index="$1"
printf -v ordinal '%02d' "$index"
output="$RUNNER_TEMP/231/output/row-$ordinal"
test ! -e "$output" && test ! -L "$output"
mkdir "$output"
init_ns="$(sudo -n readlink /proc/1/ns/cgroup)"
init_net="$(sudo -n readlink /proc/1/ns/net)"
[[ "$init_ns" =~ ^cgroup:\[[1-9][0-9]*\]$ ]]
[[ "$init_net" =~ ^net:\[[1-9][0-9]*\]$ ]]
test "$(readlink /proc/self/ns/net)" = "$init_net"
uid="$(id -u)"; gid="$(id -g)"
[[ "$uid" =~ ^[1-9][0-9]*$ && "$gid" =~ ^[1-9][0-9]*$ ]]
# Capture the ordinary runner's exact four Linux limit pairs.
original_rlimits="$(python3 -I -B -c 'import json,resource; print(json.dumps({name:dict(zip(("soft","hard"),resource.getrlimit(getattr(resource,"RLIMIT_"+name)))) for name in ("STACK","AS","NPROC","NOFILE")},sort_keys=True,separators=(",",":")))')"
ns="fang-231-active-$ordinal"
nsfile="/run/netns/$ns"
expected_net=""
# Add must succeed after actual absence: no enter/delete of a pre-existing namespace.
[[ ! -e "$nsfile" && ! -L "$nsfile" ]]
sudo -n timeout --signal=TERM --kill-after=2s 10s ip netns add "$ns"
cleanup() {
  local status=$? removed=false empty=false roster_read=false identity_verified=false children observed
  trap - EXIT
  # Refuse to detach the namespace name from an unknown/live
  # roster. Preserve the handle on identity/read failure or
  # any nonempty roster; do not kill arbitrary PIDs.
  if [[ "$expected_net" =~ ^net:\[[1-9][0-9]*\]$ ]] &&
     observed="$(sudo -n timeout --signal=TERM --kill-after=2s 10s /usr/bin/nsenter --net="$nsfile" /usr/bin/readlink /proc/self/ns/net)" &&
     [[ "$observed" = "$expected_net" ]]; then
    identity_verified=true
    if children="$(sudo -n timeout --signal=TERM --kill-after=2s 10s ip netns pids "$ns")"; then
      roster_read=true
      if [[ -z "$children" ]]; then
        empty=true
        if observed="$(sudo -n timeout --signal=TERM --kill-after=2s 10s /usr/bin/nsenter --net="$nsfile" /usr/bin/readlink /proc/self/ns/net)" &&
           [[ "$observed" = "$expected_net" ]]; then
          if sudo -n timeout --signal=TERM --kill-after=2s 10s ip netns del "$ns" && [[ ! -e "$nsfile" && ! -L "$nsfile" ]]; then
            removed=true
          fi
        else
          identity_verified=false
        fi
      fi
    fi
  fi
  if ! python3 -I -B - "$output" "$status" "$removed" "$empty" "$identity_verified" "$roster_read" "$expected_net" "$ns" "$index" <<'PY'
import json,os,sys
from pathlib import Path
output,status,removed,empty,identity_verified,roster_read,expected,ns,index=sys.argv[1:]
if index not in tuple(str(i) for i in range(1,13)) or ns!=f"fang-231-active-{int(index):02d}": raise ValueError("wrong fixed active qualification namespace")
value={"schema":"fang-231-active-network-cleanup-v1","research_commit":os.environ["GITHUB_SHA"],
       "run_id":os.environ["GITHUB_RUN_ID"],"attempt":os.environ["GITHUB_RUN_ATTEMPT"],
       "namespace_name":ns,"row_index":int(index),"network_namespace":expected or None,"removed":removed=="true",
       "fresh_handle_absent_before_add":True,
       "namespace_empty":empty=="true","namespace_identity_verified":identity_verified=="true",
       "namespace_roster_read_success":roster_read=="true","measurement_step_exit":int(status)}
with (Path(output)/"network-cleanup.json").open("x",encoding="utf-8") as file:
    file.write(json.dumps(value,sort_keys=True,indent=2)+"\n")
PY
  then
    exit 1
  fi
  if [[ "$removed" != true || "$empty" != true || "$identity_verified" != true || "$roster_read" != true ]]; then exit 1; fi
  exit "$status"
}
trap cleanup EXIT
expected_net="$(sudo -n timeout --signal=TERM --kill-after=2s 10s /usr/bin/nsenter --net="$nsfile" /usr/bin/readlink /proc/self/ns/net)"
[[ "$expected_net" =~ ^net:\[[1-9][0-9]*\]$ && "$expected_net" != "$init_net" ]]
sudo -n timeout --signal=TERM --kill-after=2s 10s ip -n "$ns" link set lo up
python3 -I -B - "$output" "$init_ns" "$init_net" "$expected_net" "$uid" "$gid" "$ns" "$original_rlimits" "$index" <<'PY'
import json,os,sys
from pathlib import Path
output,cgroup,initial,expected,uid,gid,ns,limits,index=sys.argv[1:]
if index not in tuple(str(i) for i in range(1,13)) or ns!=f"fang-231-active-{int(index):02d}": raise ValueError("wrong fixed active qualification namespace")
value={"schema":"fang-231-network-preparation-v1","research_commit":os.environ["GITHUB_SHA"],
       "run_id":os.environ["GITHUB_RUN_ID"],"attempt":os.environ["GITHUB_RUN_ATTEMPT"],
       "namespace_name":ns,"init_cgroup_ns":cgroup,"init_network_namespace":initial,
       "network_namespace":expected,"uid":int(uid),"gid":int(gid),
       "original_rlimits":json.loads(limits),"prepared":True}
with (Path(output)/"network-preparation.json").open("x",encoding="utf-8") as file:
    file.write(json.dumps(value,sort_keys=True,indent=2)+"\n")
PY
# Restore only the exact original unprivileged runner's limit
# pairs if sudo changes them. No different stack size or extra
# allowance; host checks all four original pairs after dropping.
# The transient privileged wrapper has no user token, performs
# no observation, and immediately execs fixed nsenter.
run_ns() {
  sudo -n /usr/bin/python3 -I -B -c 'import json,os,resource,sys; limits=json.loads(sys.argv[1]); names=("STACK","AS","NPROC","NOFILE"); assert set(limits)==set(names); [(resource.setrlimit(getattr(resource,"RLIMIT_"+name),(limits[name]["soft"],limits[name]["hard"]))) for name in names]; os.execv(sys.argv[2],sys.argv[2:])' "$original_rlimits" \
    /usr/bin/nsenter --net="$nsfile" --setuid "$uid" --setgid "$gid" \
    /usr/bin/env -i "PATH=$PATH" "HOME=$HOME" "LANG=C.UTF-8" "LC_ALL=C.UTF-8" "TZ=UTC" \
    "GITHUB_ACTIONS=$GITHUB_ACTIONS" "RUNNER_ENVIRONMENT=$RUNNER_ENVIRONMENT" "RUNNER_TEMP=$RUNNER_TEMP" \
    "RUNNER_OS=$RUNNER_OS" "RUNNER_ARCH=$RUNNER_ARCH" \
    "GITHUB_REPOSITORY=$GITHUB_REPOSITORY" "GITHUB_REPOSITORY_ID=$GITHUB_REPOSITORY_ID" \
    "GITHUB_ACTOR=$GITHUB_ACTOR" "GITHUB_TRIGGERING_ACTOR=$GITHUB_TRIGGERING_ACTOR" "GITHUB_ACTOR_ID=$GITHUB_ACTOR_ID" \
    "GITHUB_EVENT_NAME=$GITHUB_EVENT_NAME" "GITHUB_REF=$GITHUB_REF" "GITHUB_EVENT_PATH=$GITHUB_EVENT_PATH" \
    "GITHUB_SHA=$GITHUB_SHA" "GITHUB_RUN_ID=$GITHUB_RUN_ID" "GITHUB_RUN_ATTEMPT=$GITHUB_RUN_ATTEMPT" \
    "BASE=$BASE" "BASE_TREE=$BASE_TREE" "RATTLE_COMMIT=$RATTLE_COMMIT" "RATTLE_WORKSPACE=$RATTLE_WORKSPACE" \
    "GOTOOLCHAIN=$GOTOOLCHAIN" "GOOS=$GOOS" "GOARCH=$GOARCH" "GOAMD64=$GOAMD64" "CGO_ENABLED=$CGO_ENABLED" \
    "ImageVersion=${ImageVersion:-}" "FANG_RESEARCH_INIT_CGROUP_NS=$init_ns" \
    "FANG_RESEARCH_INIT_NET_NS=$init_net" "FANG_RESEARCH_EXPECT_NET_NS=$expected_net" \
    "FANG_RESEARCH_UID=$uid" "FANG_RESEARCH_GID=$gid" "FANG_RESEARCH_RLIMITS=$original_rlimits" \
    "FANG_RESEARCH_ROW=$index" "$@"
}
run_ns python3 -I -B benchmarks/worker-residency-research/active_measure.py --row "$index"
