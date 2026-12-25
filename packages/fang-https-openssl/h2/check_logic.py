"""Common pinned Rattle four-stage logic hash/checked-source chain.

The exact chain verification is the same one as the shared conditional
graph path; immutable 41/42-root source inventories are imported from the
shared JOSE checker, never copied or guessed here.
"""
import hashlib
import json
from pathlib import Path

def validate_logic_chain(ctx, shared):
    require, flag_value, values = shared.require, shared.flag_value, shared.values
    logic_root_specs, PINNED_LOGIC_SOURCES = shared.logic_root_specs, shared.PINNED_LOGIC_SOURCES
    graph, directory, compiler, declared, output_producers, records, logic_chain = (
        ctx.graph, ctx.directory, ctx.compiler, ctx.declared, ctx.output_producers,
        ctx.records, ctx.logic_chain)
    repository = ctx.repository
    core, core_id, core_hash, core_hash_id = ctx.logic['core']
    linux, linux_id, linux_hash, linux_hash_id = ctx.logic['linux']
    compiler_hash, compiler_hash_id = ctx.hash_stages['compiler']
    stated_hash, stated_hash_id = ctx.hash_stages['stated']
    # Actual pinned bazel/BUILD.bazel has four logic hash layers
    # (compiler -> stated -> logic -> linux), not two. logic.bzl
    # concatenates only the immediate base hash and hashes only
    # that stage's new sources. The two checked-logic actions then
    # read the complete inherited source inventory and final hash.
    script = "external/" + repository + "/bazel/hash_library.sh"
    all_roots = logic_root_specs(repository, True)
    root_names = tuple(all_roots)
    require(len(root_names) == 42
            and root_names[15] == "RattleRoutines"
            and root_names[16] == "RattleCallTable"
            and root_names[36] == "RattleSwapping"
            and root_names[37] == "text"
            and root_names[40] == "RattleReordering"
            and root_names[41] == "RattleLinuxHost",
            "wrong pinned logic stage partitions")
    stages = (
        ("compiler_hash", "compiler_logic", compiler_hash, compiler_hash_id,
         None, root_names[:16], 494, 494),
        ("stated_hash", "stated_logic", stated_hash, stated_hash_id,
         compiler_hash_id, root_names[16:37], 1017, 1511),
        ("core_hash", "logic", core_hash, core_hash_id,
         stated_hash_id, root_names[37:41], 238, 1749),
        ("linux_hash", "linux_logic", linux_hash, linux_hash_id,
         core_hash_id, root_names[41:], 10, 1759),
    )
    logical_prefix = directory / "external" / repository / "bazel"
    normalize = lambda label: "@@" + label.lstrip("@")
    inherited = set()
    cumulative_roots = []
    final_sources = {}
    for record_name, owner_name, hash_action, hash_id, predecessor, names, added_count, total_count in stages:
        additions = {name: all_roots[name] for name in names}
        hash_path = graph.path(hash_id)
        expected_owner = "@@" + repository + "//bazel:" + owner_name
        require(normalize(graph.owner(hash_action)) == expected_owner
                and hash_path == str(logical_prefix / (owner_name + ".hashes"))
                and {int(i) for i in hash_action["outputIds"]} == {hash_id}
                and hash_id not in graph.inputs(hash_action),
                "wrong exact logical hash producer output role")
        script_id = declared(hash_action, script, source=True)
        hash_args = graph.command(hash_action)
        header = "set -e\nexec > " + hash_path + "\n"
        require(len(hash_args) == 3 and hash_args[:2] == ["/bin/bash", "-c"]
                and hash_args[2].startswith(header)
                and not hash_action.get("environmentVariables", []),
                "wrong exact logical hash action shell")
        commands = hash_args[2][len(header):].splitlines()
        predecessors = {i for i in graph.inputs(hash_action) if graph.path(i).endswith(".hashes")}
        if predecessor is None:
            require(not predecessors, "unexpected compiler logical hash predecessor")
        else:
            require(predecessors == {predecessor} and commands
                    and commands[0] == "cat " + graph.path(predecessor)
                    and len(output_producers.get(predecessor, [])) == 1,
                    "detached exact logical hash predecessor")
            commands = commands[1:]
        require(len(commands) == len(additions), "wrong exact logical hash root count")
        current = set()
        by_root = {}
        for command, (name, place) in zip(commands, additions.items()):
            prefix = "bash " + script + " " + name + " '" + place + "' "
            require(command.startswith(prefix), "wrong exact named logical hash root")
            relpaths = command[len(prefix):].split(" ")
            require(relpaths and len(relpaths) == len(set(relpaths))
                    and all(rel.endswith(".antt") and
                            all(part.replace("_", "").isalnum() for part in rel[:-5].split("/"))
                            for rel in relpaths)
                    and any("/" not in rel for rel in relpaths),
                    "invalid actual logical hash source selector")
            # The pinned AnTT rules use native.glob; its file order is sorted.
            # Do not accept a differently ordered list merely because its set matches.
            require(relpaths == PINNED_LOGIC_SOURCES[name],
                    "wrong exact ordered pinned logical root source inventory")
            ids = {declared(hash_action, place + "/" + rel, source=True) for rel in relpaths}
            require(not current.intersection(ids) and len(ids) == len(relpaths),
                    "competing logical hash sources")
            current.update(ids)
            by_root[name] = sorted(ids)
        expected_hash_inputs = current | {script_id}
        if predecessor is not None:
            expected_hash_inputs.add(predecessor)
        require(graph.inputs(hash_action) == expected_hash_inputs,
                "unexpected or detached complete logical hash input union")
        expected_lines = (["cat " + graph.path(predecessor)] if predecessor is not None else [])
        for name, place in additions.items():
            expected_lines.append("bash " + script + " " + name + " '" + place + "' "
                                  + " ".join(PINNED_LOGIC_SOURCES[name]))
        require(hash_args[2] == header + "\n".join(expected_lines),
                "wrong exact logical hash shell text")
        require(not inherited.intersection(current) and len(current) == added_count,
                "repeated or inconsistent exact stage logical hash source")
        inherited |= current
        cumulative_roots.extend(name + "=" + place for name, place in additions.items())
        require(len(inherited) == total_count, "wrong exact pinned logical source count")
        records[record_name].update(script_id=script_id, source_ids_by_root=by_root,
            predecessor_id=predecessor, added_source_count=added_count,
            cumulative_source_count=total_count, cumulative_root_count=len(cumulative_roots),
            arguments_sha256=hashlib.sha256(json.dumps(hash_args, separators=(",", ":")).encode()).hexdigest())
        if record_name in ("core_hash", "linux_hash"):
            final_sources[record_name] = (set(inherited), list(cumulative_roots))

    # Only the final core and Linux hashes have checked-logic
    # producers. The Linux proof cache copies the exact checked core
    # predecessor, not either of the unhashed/intermediate stages.
    for is_linux, hash_id, logic_action, logic_id, root_name in (
            (False, core_hash_id, core, core_id, "core"),
            (True, linux_hash_id, linux, linux_id, "linux")):
        sources, expected_roots = final_sources[root_name + "_hash"]
        roots = logic_root_specs(repository, is_linux)
        require(expected_roots == [name + "=" + place for name, place in roots.items()]
                and len(roots) == (42 if is_linux else 41)
                and len(sources) == (1759 if is_linux else 1749),
                "wrong complete pinned logical source closure")
        expected_logic_owner = "@@" + repository + "//bazel:" + (
            "checked_linux_logic" if is_linux else "checked_logic")
        require(normalize(graph.owner(logic_action)) == expected_logic_owner
                and graph.path(logic_id) == str(logical_prefix / (
                    "checked_linux_logic" if is_linux else "checked_logic"))
                and {int(i) for i in logic_action["outputIds"]} == {logic_id}
                and logic_id not in graph.inputs(logic_action),
                "wrong exact checked-logic output role")
        logic_args = graph.command(logic_action)
        require(flag_value(logic_args, "--output") == graph.path(logic_id)
                and graph.flag_input(logic_action, logic_args, "--logic-hashes", hash_id) == graph.path(hash_id)
                and {i for i in graph.inputs(logic_action) if graph.path(i).endswith(".hashes")} == {hash_id}
                and values(logic_args, "--logic") == expected_roots
                and sources == {i for i in graph.inputs(logic_action)
                                if graph.path(i).endswith(".antt")},
                "wrong exact checked logic roots or source inputs")
        logic_predecessors = {i for i in graph.inputs(logic_action)
                              if Path(graph.path(i)).name in ("checked_logic", "checked_linux_logic")}
        require(logic_predecessors == ({core_id} if is_linux else set()),
                "wrong exact checked logic predecessor")
        executable, eid = compiler
        # Exact _checked_logic_impl and _prover_action at 3237c1496.
        # Bazel 9.3.1 run_shell pads the command argv with an empty $0
        # only because this action has arguments; the hash action above does not.
        lines = ["set -e"]
        if is_linux:
            lines += ["cp -RL " + graph.path(core_id) + "/. " + graph.path(logic_id),
                      "chmod -R u+w " + graph.path(logic_id)]
        lines += ['exec ' + executable + ' "$@"']
        expected_argv = ["/bin/bash", "-c", "\n".join(lines), "",
                         "logic", "--crate-name", "checked_linux_logic" if is_linux else "checked_logic",
                         "--output", graph.path(logic_id), "--threads", "12",
                         "--logic-hashes", graph.path(hash_id)]
        for root in expected_roots:
            expected_argv.extend(["--logic", root])
        expected_env = [{"key": "GLIBC_TUNABLES",
                         "value": "glibc.malloc.top_pad=67108864:glibc.malloc.hugetlb=1:glibc.malloc.tcache_count=1000"}]
        expected_inputs = sources | {eid, hash_id} | ({core_id} if is_linux else set())
        require(logic_args == expected_argv and logic_action.get("environmentVariables", []) == expected_env
                and graph.inputs(logic_action) == expected_inputs,
                "wrong exact checked logic command/environment/input union")
        logic_chain[is_linux] = {"roots": expected_roots, "sources": sources}
        records[root_name + "_logic"].update(compiler=eid, logic_root_count=len(roots),
            logic_source_ids=sorted(sources), hash_id=hash_id,
            predecessor_id=core_id if is_linux else None)

