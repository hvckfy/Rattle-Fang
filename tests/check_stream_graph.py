"""What Fang's own proof steps read beside the sources that a chain names, for the response stream slice.

Hosted CI only, as a supplement to `check_proof_graph.py` and on the same
action graph. That checker requires that the named sources reach both
verdicts. It does not refuse one more proof, specification or contract beside
them. This one requires the whole set, for the five steps of `//:fang` and
`//:fang.tests` that make contracts and theorems:

- the sources that a step reads are every `src/**/*.rt` of the checkout, the
  four specifications where a step takes specifications and the five proof
  files where it takes proofs, and beside them only the pinned compiler's;
- the command selects exactly those `.antt` files, each once, under its own
  name and with the flag of its step, and each is one source artifact that the
  step reads. So no file is selected and not read, or read and not selected;
- the contracts of Fang that a theorem takes are those of its own crate, all
  from the one action that makes them with its side files, and no other
  product of Fang is an input;
- in the command, Fang's products are those contracts and, once, as the value
  of `--output`, the step's own output. That is the only exception.

Of every verdict in the graph it requires the linked theorem or the typing of
its crate and one `--no-fallback`. No step of Fang's targets has another flag
of the shared checker's forbidden list, with one exception. The pinned test
rule builds a second program for tests with input or output, which ends at
once if there are none. Three steps of that program, named here by their
output, have `--if-io-tests` with three pinned values, and no other step may.

It also reads the text of the stream's sources. It lists what they may do with
the latch and refuses everything else: the writer declares the type and its
one field, opens one latch where it makes itself, and calls the four other
checked methods. A new use fails until it is listed here. This is a check of
text and not a proof. The compiler keeps the type and its flag private to the
module `stream`, so no other module can reach them.
"""
import argparse
import collections
import importlib.util
import json
from pathlib import Path
import re

_SPEC = importlib.util.spec_from_file_location("check_proof_graph", Path(__file__).with_name("check_proof_graph.py"))
shared = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(shared)

ROOT = Path(__file__).resolve().parents[1]
SPECS = ("specs/Framing.antt", "specs/HeadLines.antt", "specs/Lib.antt", "specs/StreamFrame.antt")
PROOFS = ("proofs/Framing.antt", "proofs/HeadLines.antt", "proofs/Invariants.antt", "proofs/Lib.antt",
          "proofs/StreamFrame.antt")
# The writer that calls the helpers, the helpers, their tests, and the other checked modules of the crate. Every
# other source of the crate must be read as well; a step without one of these would say nothing about a stream.
CALLERS = ("src/stream.rt", "src/stream/frame.rt", "src/stream/frame_tests.rt", "src/stream_tests.rt",
           "src/protocol/head_lines.rt", "src/protocol/framing.rt")

# Each step: its output, its target, its kind, the flag that selects a specification, whether it takes the proofs,
# and the output whose contracts it takes. Then the side files that its action makes.
Step = collections.namedtuple("Step", "output owner mnemonic specs proofs contracts beside")
CONTRACTS = (".layouts", ".below", ".records", ".cache")
STEPS = (
    Step("fang.tests.contracts", "//:fang.tests", "RattleContracts", "--antt", False, None, CONTRACTS),
    Step("fang.tests.theorem", "//:fang.tests", "RattleTheorem", "--spec", True, None, (".cache",)),
    Step("fang.tests.linked-theorem", "//:fang.tests", "RattleTheorem", None, True, "fang.tests.contracts", (".cache",)),
    Step("fang.contracts", "//:fang", "RattleContracts", "--antt", False, None, CONTRACTS),
    Step("fang.theorem", "//:fang", "RattleTheorem", None, True, "fang.contracts", (".cache",)),
)
# Where the compiler's own sources lie: its repository and the table that its build adds to it. Every other source that a
# step reads must be Fang's.
COMPILER_SOURCES = (f"external/{shared.COMPILER_REPOSITORY}/", f"external/{shared.COMPILER_REPOSITORY}+call_table+call_table/")
# The side files of the contracts that a theorem reads. It has no use for the layouts.
READ_BESIDE = (".below", ".records")

# Every verdict in the graph: its output, its target and what it takes of Fang.
VERDICTS = (
    ("protocol_test_harness.verdict", "//:protocol_test_harness", "fang.tests.linked-theorem"),
    ("protocol_test_io_harness.verdict", "//:protocol_test_io_harness", "fang.tests.linked-theorem"),
    ("tests/exchange_loopback.verdict", "//tests:exchange_loopback", "fang.typing"),
)
# The only steps with a flag of the forbidden list: the theorem and the verdict of the program for tests with input or
# output, and the theorem of the same program with its own tests, which the graph has too. None is a step of `//:fang`
# or `//:fang.tests`. Each has the flag with these values and has no other flag of the list.
IO_STEPS = {
    "protocol_test_io_harness.theorem": ("//:protocol_test_io_harness", "RattleTheorem"),
    "protocol_test_io_harness.verdict": ("//:protocol_test_io_harness", "RattleVerdict"),
    "protocol_test_io_harness.tests.theorem": ("//:protocol_test_io_harness.tests", "RattleTheorem"),
}
IO_VALUES = ("external/rattle+/library/core/core.rti", "external/rattle+/library/std/std.rti", "fang.tests.rti")

# The latch in the stream's sources. `METHODS` are its checked methods, all in `frame.rt`.
WRITER, HELPERS, HELPER_TESTS = "src/stream.rt", "src/stream/frame.rt", "src/stream/frame_tests.rt"
METHODS = ("open", "is_shut", "close", "took", "ending")


def refuse_unless(holds, what):
    if not holds:
        raise AssertionError(what)


def difference(found, wanted):
    found, wanted = collections.Counter(found), collections.Counter(wanted)
    return f"unexpected {sorted((found - wanted).elements())}, missing {sorted((wanted - found).elements())}"


def same(found, wanted, what):
    found, wanted = list(found), list(wanted)
    refuse_unless(collections.Counter(found) == collections.Counter(wanted), f"{what}: {difference(found, wanted)}")


def flag_values(arguments, flag):
    return [arguments[index + 1] for index, word in enumerate(arguments[:-1]) if word == flag]


def forbidden(arguments):
    """The flags of the shared checker's forbidden list in a command. `--no-fallback` with a value is one."""
    return {flag for flag in shared.FORBIDDEN for word in arguments
            if word == flag or word.startswith(flag if flag.endswith("=") else flag + "=")}


def is_fang(graph, action):
    return not graph.owner(action).startswith("@@")


def check_step(graph, directory, step, code):
    """Check what one step reads and selects, and return it for the record."""
    def made(output):
        return graph.only_artifact(f"{directory}/{output}", output)

    own = made(step.output)
    action = graph.only_producer(own, step.output)
    refuse_unless((graph.owner(action), action["mnemonic"]) == (step.owner, step.mnemonic),
                  f"unexpected producer of {step.output}: {graph.owner(action)} {action['mnemonic']}")
    same([graph.paths[int(output)] for output in action["outputIds"]],
         [f"{directory}/{step.output}{ending}" for ending in ("", *step.beside)], f"the files that make {step.output}")

    # The sources: by id, each path once, and none that an action makes.
    inputs, arguments = graph.inputs(action), graph.arguments(action)
    sources = {identifier: graph.paths[identifier] for identifier in inputs
               if not graph.producers.get(identifier) and not graph.paths[identifier].startswith(COMPILER_SOURCES)}
    selected = [("--spec" if step.specs == "--spec" else "--antt", path) for path in SPECS if step.specs]
    selected += [("--antt", path) for path in PROOFS if step.proofs]
    same(sources.values(), [*code, *(path for _, path in selected)], f"the sources of {step.output}")

    # The selected proofs and specifications, each bound to the one artifact that its value names.
    antt = {path: identifier for identifier, path in sources.items() if path.endswith(".antt")}
    values = [(flag, value) for flag in ("--antt", "--spec") for value in flag_values(arguments, flag)]
    same(values, [(flag, f"{path.split('/', 1)[1]}={path}") for flag, path in selected],
         f"the proofs and specifications that {step.output} selects")
    bound = [(flag, value.partition("=")[2], antt[value.partition("=")[2]]) for flag, value in values]
    refuse_unless(len({identifier for _, _, identifier in bound}) == len(antt), f"{step.output} selects a source twice")

    # What Fang's own actions made: the contracts of this crate with their side files, from one action.
    contracts = [step.contracts, *(step.contracts + ending for ending in READ_BESIDE)] if step.contracts else []
    products = [identifier for identifier in inputs if graph.producers.get(identifier) and not all(
        graph.owner(producer).startswith(f"@@{shared.COMPILER_REPOSITORY}//") for producer in graph.producers[identifier])]
    same([graph.paths[identifier] for identifier in products], [f"{directory}/{output}" for output in contracts],
         f"what {step.output} reads of Fang's products, or of another repository's")
    # The step that makes these contracts is checked too, and it makes all of them. Nothing else may.
    for output in contracts:
        graph.only_producer(made(output), output)

    # In the command: those contracts once, and the step's own output once, as `--output`. Nothing else of Fang's.
    named = [word for word in arguments for path in [word.rpartition("=")[2]]
             if path.startswith(directory + "/") and not path.startswith(f"{directory}/external/")]
    same(named, [graph.paths[own], *([f"{directory}/{step.contracts}"] if step.contracts else [])],
         f"the products of Fang in the command of {step.output}")
    same(flag_values(arguments, "--output"), [graph.paths[own]], f"the output of {step.output}")
    taken = flag_values(arguments, "--contracts")
    for path in taken:
        maker = graph.only_producer(graph.only_artifact(path, "contracts"), "contracts")
        refuse_unless(graph.only_artifact(path, "contracts") in inputs and maker["mnemonic"] == "RattleContracts"
                      and (path == f"{directory}/{step.contracts}"
                           or graph.owner(maker).startswith(f"@@{shared.COMPILER_REPOSITORY}//library/")),
                      f"{step.output} takes contracts that are neither its crate's nor the compiler's library's: {path}")
    refuse_unless(len(set(taken)) == len(taken), f"{step.output} takes contracts twice")
    return {"output": step.output, "id": own, "owner": step.owner, "code": len(code),
            "selected": [{"as": flag, "path": path, "id": identifier} for flag, path, identifier in bound],
            "contracts": [{"path": output, "id": made(output)} for output in contracts]}


def check_verdicts(graph, directory):
    verdicts = [action for action in graph.actions if action["mnemonic"] == "RattleVerdict"]
    outputs = {f"{directory}/{output}": (owner, taken) for output, owner, taken in VERDICTS}
    found = [path for action in verdicts for path in (graph.paths[int(item)] for item in action["outputIds"])
             if not path.endswith(".cache")]
    same(found, outputs, "the verdicts of the graph")
    theorems = {graph.only_artifact(f"{directory}/{name}", name): name for name in
                ("fang.theorem", "fang.typing", "fang.tests.theorem", "fang.tests.linked-theorem")}
    for action in verdicts:
        path = next(path for path in (graph.paths[int(item)] for item in action["outputIds"]) if path in outputs)
        owner, taken = outputs[path]
        arguments, inputs = graph.arguments(action), graph.inputs(action)
        refuse_unless(graph.owner(action) == owner, f"unexpected producer of {path}: {graph.owner(action)}")
        same([name for identifier, name in theorems.items() if identifier in inputs], [taken], f"what {path} takes of Fang")
        refuse_unless(arguments.count(f"{directory}/{taken}") == 1, f"{path} does not name {taken} once")
        refuse_unless(arguments.count("--no-fallback") == 1, f"{path} needs --no-fallback once")
    allowed = {f"{directory}/{output}": made_by for output, made_by in IO_STEPS.items()}
    weakened = []
    for action in graph.actions:
        if not is_fang(graph, action) or "arguments" not in action:
            continue
        arguments, owner = graph.arguments(action), graph.owner(action)
        weak, outputs = forbidden(arguments), [graph.paths[int(item)] for item in action["outputIds"]]
        if weak == {"--if-io-tests"} and (owner, action["mnemonic"]) == allowed.get(outputs[0]):
            same(flag_values(arguments, "--if-io-tests"), [f"{directory}/{value}" for value in IO_VALUES],
                 f"the values of --if-io-tests for {outputs[0]}")
            same([word for word in arguments if word.startswith("--if-io-tests")], ["--if-io-tests"] * len(IO_VALUES),
                 f"how often {outputs[0]} has --if-io-tests")
            weakened.append(outputs[0])
        else:
            refuse_unless(not weak, f"{owner} {action['mnemonic']} is made with {sorted(weak)}")
    same(weakened, allowed, "the steps with --if-io-tests")
    return [{"output": output, "owner": owner, "takes": taken,
             "steps_with_if_io_tests": sorted(name for name, (maker, _) in IO_STEPS.items() if maker == owner)}
            for output, owner, taken in VERDICTS]


def code_of(text):
    """The text of a source with its comments left out and every literal emptied."""
    pieces, place = [], 0
    literal = re.compile(r'(?P<line>//[^\n]*)|(?P<block>/\*)|b?r(?P<hashes>#*)".*?"(?P=hashes)|b?"(?:[^"\\]|\\.)*"'
                         r"|b?'(?:[^'\\\n]|\\(?:x..|u\{[^}]*\}|.))'", re.DOTALL)
    while found := literal.search(text, place):
        pieces.append(text[place:found.start()])
        place = found.end()
        if found["block"]:
            depth = 1
            while depth:
                mark = re.compile(r"/\*|\*/").search(text, place)
                refuse_unless(mark, "a comment has no end")
                depth, place = depth + (1 if mark[0] == "/*" else -1), mark.end()
        pieces.append(" " if found["line"] or found["block"] else '""')
    return " ".join("".join([*pieces, text[place:]]).split())


def check_writer(read, code):
    """Every use of the latch in the stream's sources is one that is listed here. `read` gives the text of a source."""
    def uses(path, listed, words=r"\b(?:latch|Latch|shut)\b"):
        """Take the listed uses out, each as often as it says, and require that no word of the latch is left."""
        text = code_of(read(path))
        for pattern, times in listed:
            text, found = re.subn(pattern, " ", text)
            refuse_unless(times is None or found == times, f"{path} has {found} of the latch's {pattern!r}, not {times}")
        left = re.search(rf"(?:\S+ ){{0,3}}\S*{words}\S*(?: \S+){{0,3}}", text)
        refuse_unless(not left, f"{path} uses the latch in a way that is not listed: {left and left[0]!r}")
        refuse_unless(not path.startswith("src/stream") or not re.search(r"\b(?:unsafe|macro_rules)\b", text),
                      f"{path} could reach the latch past its methods")

    called = "|".join(name for name in METHODS if name != "open")
    uses(WRITER, [(r"(?<![\w)\]] )struct Latch \{ shut: bool,? \}", 1), (r"(?<![\w)\]] )\blatch: Latch\b(?!:| \{)", 1),
                  (r"\blatch: Latch::open\(\)", 1), (rf"\b(?:self|writer)\.latch\.(?:{called})\(", None)])
    # The helpers: only the checked methods, each with its contract, read or set the flag, and only `open` makes a latch.
    text = code_of(read(HELPERS))
    head, opening, rest = text.partition(" impl Latch { ")
    methods = re.split(r"#\[total\] pub\(super\) fn ", rest)
    names = [re.match(r"\w+", method)[0] for method in methods[1:]]
    refuse_unless(opening and not methods[0].strip() and names == list(METHODS), f"{HELPERS}: the latch's methods are {names}")
    refuse_unless(all(re.match(r"\w+\([^()]*(?:\([^()]*\)[^()]*)*\)(?: -> [\w<>]+)? ensures \{", method) for method in methods[1:]),
                  f"{HELPERS}: a method of the latch has no contract")
    refuse_unless(rest.count("{") + 1 == rest.count("}") and rest.endswith("}") and len(re.findall(r"\bfn\b", rest)) == len(METHODS),
                  f"{HELPERS}: more than the latch's methods follows them")
    same(re.findall(r"\b(?:latch|Latch|shut)\b", head), ["Latch"], f"what {HELPERS} names of the latch before its methods")
    refuse_unless("use super::Latch;" in head, f"{HELPERS} does not take the latch from the writer")
    same(re.findall(r"\bLatch\b(?: \{ shut: \w+)?", rest), ["Latch", "Latch { shut: false"], f"where {HELPERS} makes a latch")
    # Their unit tests hold latches of their own, and use the methods only.
    text = code_of(read(HELPER_TESTS))
    refuse_unless(not re.search(r"\.shut\b|\bLatch\b(?!::open\(\)|;)", text), f"{HELPER_TESTS} reads, sets or makes the latch itself")
    for path in set(code) - {WRITER, HELPERS, HELPER_TESTS}:
        uses(path, [], r"\b(?:latch|Latch|shut)\b" if path.startswith("src/stream") else r"\b(?:latch|Latch)\b")


def sources_of(root):
    code = sorted(path.relative_to(root).as_posix() for path in (root / "src").rglob("*.rt"))
    same([path.relative_to(root).as_posix() for path in (root / "specs").rglob("*.antt")], SPECS, "the specifications")
    same([path.relative_to(root).as_posix() for path in (root / "proofs").rglob("*.antt")], PROOFS, "the proofs")
    refuse_unless(set(CALLERS) <= set(code), f"missing sources: {sorted(set(CALLERS) - set(code))}")
    return code


def check(raw, code):
    """Check the graph and return what was bound."""
    graph = shared.Graph(raw)
    ending = "/fang.typing"
    found = [path[:-len(ending)] for path in graph.paths.values()
             if path.endswith(ending) and shared.OUTPUT_DIRECTORY.fullmatch(path[:-len(ending)])]
    refuse_unless(len(found) == 1, "missing or repeated output directory")
    return {"steps": [check_step(graph, found[0], step, code) for step in STEPS],
            "verdicts": check_verdicts(graph, found[0])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("graph", type=Path)
    parser.add_argument("--record", type=Path, help="write what was bound here, as JSON, without any command")
    options = parser.parse_args()
    sources = sources_of(ROOT)
    check_writer(lambda path: (ROOT / path).read_text(encoding="utf-8"), sources)
    record = check(json.loads(options.graph.read_text(encoding="utf-8")), sources)
    for row in record["steps"]:
        print(f"{row['output']}: {row['code']} sources of code; "
              + ", ".join(f"{item['as']} {item['path']} = {item['id']}" for item in row["selected"])
              + "".join(f"; reads {item['path']} = {item['id']}" for item in row["contracts"]), flush=True)
    for row in record["verdicts"]:
        print(f"{row['output']}: takes {row['takes']}, --no-fallback once; steps of its target with "
              f"--if-io-tests: {', '.join(row['steps_with_if_io_tests']) or 'none'}", flush=True)
    if options.record:
        options.record.write_text(json.dumps(shared.scrubbed(record), indent=1, sort_keys=True) + "\n", encoding="utf-8")
