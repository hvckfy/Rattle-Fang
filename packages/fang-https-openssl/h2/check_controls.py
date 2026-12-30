"""Finite hosted-only mutations of each actual selected graph.
No invented positive graph is used to qualify the conditional executable.
"""
import copy

def controls(value, target, head, sources, baseline, Witness, verify, Graph, require):
    expected = Witness(value, target, head, sources)
    records = baseline["records"]
    counts = []

    def clone_action(candidate, i):
        found = [a for a in candidate["actions"] if i in {int(x) for x in a.get("outputIds", [])}]
        require(len(found) == 1, "canary must name one real output")
        return found[0]

    def reject(name, modify):
        changed = copy.deepcopy(value)
        modify(changed)
        try:
            verify(changed, target, head, sources)
        except (AssertionError, KeyError, ValueError):
            counts.append(name)
            return
        raise AssertionError("accepted exact graph corruption: " + name)

    def set_args(candidate, out, change):
        action = clone_action(candidate, out)
        words = Graph(candidate).command(action)
        action["arguments"] = change(list(words))
        action.pop("paramFiles", None)

    def change_inputs(candidate, out, fn):
        action = clone_action(candidate, out)
        ids = Graph(candidate).inputs(action)
        fn(ids)
        dep = max(int(item["id"]) for item in candidate["depSetOfFiles"]) + 1
        candidate["depSetOfFiles"].append({"id": dep, "directArtifactIds": sorted(ids)})
        action["inputDepSetIds"] = [dep]

    verdict = records["verdict"]["artifact_id"]
    publication = records["publication"]["artifact_id"]
    ledger_id = records["ledger"]["artifact_id"]
    compiler = records["compiler"]["artifact_id"]
    cache_id = records["verdict"]["cache_id"]
    image = records["image"]["artifact_id"]
    hash_id = records["compiler_hash"]["artifact_id"]
    logic_id = records["core_logic"]["artifact_id"]
    linux_id = records["linux_logic"]["artifact_id"]
    source_role = expected.selected + ".contracts"
    source_id = records[source_role]["sources"][0]
    contract = records[source_role]["artifact_id"]
    reject("detached-compiler", lambda c: change_inputs(c, verdict, lambda ids: ids.remove(compiler)))
    reject("detached-actual-source", lambda c: change_inputs(c, contract, lambda ids: ids.remove(source_id)))
    handshake = expected.exact(str(expected.directory / "h2/generated/handshake.rt")
                               if expected.package else "src/handshake.rt")
    reject("detached-handshake-contract-source", lambda c: change_inputs(c, contract,
               lambda ids: ids.remove(handshake)))
    reject("fallback-weakened", lambda c: set_args(c, verdict, lambda args:
                                 [a for a in args if a != "--no-fallback"]))
    reject("wrong-publication-verdict", lambda c: change_inputs(c, publication, lambda ids: ids.remove(verdict)))
    reject("wrong-publication-command", lambda c: set_args(c, publication, lambda args:
                                          args[:-2] + [expected.graph.path(records["image"]["artifact_id"]), args[-1]]))
    reject("missing-verdict-ledger", lambda c: clone_action(c, verdict).__setitem__(
                                     "outputIds", [i for i in clone_action(c, verdict)["outputIds"] if int(i) != ledger_id]))
    reject("compiler-maker-no-op", lambda c: set_args(c, compiler, lambda args: args[:2] + ["true"]))
    reject("compiler-maker-detached-source", lambda c: change_inputs(c, compiler,
               lambda ids: ids.remove(records["compiler"]["source_id"])))
    reject("compiler-maker-detached-setup", lambda c: change_inputs(c, compiler,
               lambda ids: ids.remove(records["compiler"]["setup_id"])))
    reject("compiler-maker-extra-input", lambda c: change_inputs(c, compiler, lambda ids: ids.add(image)))
    reject("compiler-maker-wrong-env", lambda c: clone_action(c, compiler).__setitem__(
               "environmentVariables", [{"key": "PATH", "value": "/tmp"}]))
    reject("compiler-maker-duplicate-env", lambda c: clone_action(c, compiler)["environmentVariables"].append(
               {"key": "PATH", "value": "/bin:/usr/bin:/usr/local/bin"}))
    reject("missing-untracked-root-flag", lambda c: set_args(c, contract, lambda argv: argv[:-2] + argv[-1:]))
    reject("duplicate-untracked-root-flag", lambda c: set_args(c, contract, lambda argv:
               argv[:-2] + ["--untracked"] + argv[-2:]))
    reject("substituted-untracked-root", lambda c: set_args(c, contract, lambda argv:
               argv[:-1] + [expected.graph.path(records["compiler"]["source_id"])]))
    reject("nonfinal-untracked-root", lambda c: set_args(c, contract, lambda argv:
               argv[:2] + argv[-2:] + argv[2:-2]))
    reject("duplicate-verdict-cache-maker", lambda c: c["actions"].append(
        dict(clone_action(c, verdict), outputIds=[cache_id])))
    reject("publication-extra-image", lambda c: change_inputs(c, publication, lambda ids: ids.add(image)))
    reject("hash-runner-no-op", lambda c: set_args(c, hash_id, lambda args: ["/bin/true", "-c", args[2]]))
    reject("hash-command-tail", lambda c: set_args(c, hash_id, lambda args: args[:2] + [args[2] + "\ntrue"]))
    def reorder_hash(args):
        lines = args[2].splitlines()
        for i, line in enumerate(lines):
            if line.startswith("bash "):
                items = line.split()
                items[-1], items[-2] = items[-2], items[-1]
                lines[i] = " ".join(items)
                break
        return args[:2] + ["\n".join(lines)]
    reject("hash-source-order", lambda c: set_args(c, hash_id, reorder_hash))
    for label, identity in (("ordinary", logic_id), ("linux", linux_id)):
        reject(label + "-checked-logic-early-exit",
               lambda c, i=identity: set_args(c, i, lambda args: args[:2] + ["exit 0\n" + args[2]] + args[3:]))
        reject(label + "-checked-logic-extra-tail",
               lambda c, i=identity: set_args(c, i, lambda args: args[:2] + [args[2] + "\ntrue"] + args[3:]))
        reject(label + "-checked-logic-wrong-env",
               lambda c, i=identity: clone_action(c, i).__setitem__(
                   "environmentVariables", [{"key": "GLIBC_TUNABLES", "value": "changed"}]))
        reject(label + "-checked-logic-extra-input",
               lambda c, i=identity: change_inputs(c, i, lambda ids: ids.add(image)))
    core_sources = records["core.contracts"]["sources"]
    omitted = next(i for i in core_sources if not expected.graph.path(i).endswith("/src/lib.rt"))
    def correlated_omission(candidate):
        # Remove the same real immutable standard source from every selected
        # producer, so consistency across roles alone cannot detect it.
        old = Graph(candidate)
        next_id = max(int(item["id"]) for item in candidate["depSetOfFiles"]) + 1
        found = 0
        for action in candidate["actions"]:
            inputs = old.inputs(action)
            if omitted in inputs:
                inputs.remove(omitted)
                candidate["depSetOfFiles"].append({"id": next_id, "directArtifactIds": sorted(inputs)})
                action["inputDepSetIds"] = [next_id]
                next_id += 1
                found += 1
        require(found >= 4, "correlated omission did not target all real source roles")
    reject("correlated-standard-source-deletion", correlated_omission)
    def drop_named_contract(candidate):
        identity = records["core.contracts"]["artifact_id"]
        action = clone_action(candidate, identity)
        argv = Graph(candidate).command(action)
        index = argv.index("--antt")
        path = argv[index+1].split("=", 1)[1]
        artifact = expected.exact(path)
        # Keep argv and input set in agreement while deleting a real
        # standard named proof from its pinned inventory.
        args = argv[:index] + argv[index+2:]
        set_args(candidate, identity, lambda _: args)
        change_inputs(candidate, identity, lambda ids: ids.remove(artifact))
    reject("correlated-pinned-standard-named-spec-deletion", drop_named_contract)
    if expected.package:
        projection = records["exact_projection"]["artifact_id"]
        reject("projection-command-no-op", lambda c: set_args(c, projection, lambda args: args[:2] + ["true"]))
        def split(candidate):
            action = clone_action(candidate, projection)
            another = copy.deepcopy(action)
            another["outputIds"] = [action["outputIds"].pop()]
            candidate["actions"].append(another)
        reject("split-projection-maker", split)
        original = records["exact_projection"]["source_ids"][0]
        reject("detached-projection-source", lambda c: change_inputs(c, projection, lambda ids: ids.remove(original)))
        reject("detached-handshake-projection-source", lambda c: change_inputs(c, projection,
                   lambda ids: ids.remove(expected.exact("src/handshake.rt"))))
        reject("detached-projection-setup", lambda c: change_inputs(c, projection,
                   lambda ids: ids.remove(records["exact_projection"]["setup_id"])))
        reject("projection-extra-input", lambda c: change_inputs(c, projection, lambda ids: ids.add(image)))
        reject("projection-wrong-env", lambda c: clone_action(c, projection).__setitem__(
                   "environmentVariables", [{"key": "PATH", "value": "/tmp"}]))

    equivalent = copy.deepcopy(value)
    equivalent["actions"].reverse()
    require(verify(equivalent, target, head, sources) == baseline, "reordered graph is not equivalent")
    return counts + ["action-order-equivalent"]
