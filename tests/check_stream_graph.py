"""What the steps behind the three verdicts are, word for word and file for file, for the response stream slice.

Hosted CI only, as a supplement to `check_proof_graph.py` and on the same
action graph. That checker requires that the named sources reach two of the
verdicts. It does not refuse one more proof, specification or contract beside
them. This one builds the whole command and the whole input set of 21
steps from a table (`roles`) and requires exactly those:

- the interfaces, bodies, contracts, theorems and typing of `//:fang` and
  `//:fang.tests` that a verdict rests on, the bodies and theorems of the
  three programs, the theorem of the one with its own tests, the list of the
  crate's tests, and the three verdicts, which must be the only ones in the
  graph;
- in the command, every word in its place: the compiler, the library's seven
  contracts, the interfaces, the selected `.antt` files under their own names,
  the bodies and theorems of a verdict, the output, and the number of threads
  that the pinned rules give the step on any machine. So no flag can be added, in any form, and none dropped;
- among the inputs, for each word that names a file that file, the side files
  that belong to it, every `src/**/*.rt` of the checkout and the logic, and
  nothing else. Each is the one artifact of its path, and what an action makes
  has the one maker that is listed for it, by target and kind;
- in the environment, the one variable that the pinned rules set;
- the logic by a pinned count and digest of its names and of its paths, and
  the steps that hash and check it, whose commands follow from those lists;
- after each verdict, the step that publishes it as the program, with exactly
  that verdict as its input and the pinned rules' copy as its command; the
  files that its test gets, each from its own maker, with exactly the published
  programs among them; and the test's own step with its environment. The record keeps the paths and artifact ids, and
  `check_stream_frame_proofs.py` compares the two files of each on disk.

In the whole graph no path has two makers or two artifacts, no action reads
what it makes, and every step of the compiler makes its file together with all
that belong beside it, in the environment of the pinned rules.

`--if-io-tests` is a word of three of these steps, with three values that are
also bound as inputs. The pinned test rule builds a second program for tests
with input or output, which is an empty file if there are none. No other step of
Fang's in the graph may have that flag, another of the shared checker's
forbidden list, or one that narrows what is proved.

This says which files the steps read and who makes them. It does not say that
the library's own files or the compiler are right. It does not bind what the
scripts say that start a program in its test, which the graph has no text of.

It also reads the text of the stream's sources. It lists what they may do with
the latch and refuses everything else: the writer declares the type and its
one field, opens one latch where it makes itself, and calls the four other
checked methods. A new use fails until it is listed here. This is a check of
text and not a proof. The compiler keeps the type and its flag private to the
module `stream`, so no other module can reach them.

A refusal is printed in a public log. It repeats only names that these rules or
the sources of the checkout have. Whatever else a graph holds is counted.
"""
import argparse
import collections
import functools
import importlib.util
import json
from pathlib import Path, PurePosixPath
import re

_SPEC = importlib.util.spec_from_file_location("check_proof_graph", Path(__file__).with_name("check_proof_graph.py"))
shared = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(shared)

ROOT = Path(__file__).resolve().parents[1]
SPECS = ("specs/ContextSlots.antt", "specs/Cors.antt", "specs/Framing.antt", "specs/HeadLines.antt",
         "specs/Html.antt", "specs/InputErrors.antt", "specs/Lib.antt", "specs/Mime.antt", "specs/RecordErrors.antt",
         "specs/StreamFrame.antt", "specs/TextInput.antt", "specs/TrustedProxies.antt", "specs/Whitespace.antt")
PROOFS = ("proofs/ContextSlots.antt", "proofs/Cors.antt", "proofs/Framing.antt", "proofs/HeadLines.antt",
          "proofs/Html.antt", "proofs/InputErrors.antt", "proofs/Invariants.antt", "proofs/Lib.antt",
          "proofs/Mime.antt", "proofs/StreamFrame.antt", "proofs/TextInput.antt", "proofs/TrustedProxies.antt",
          "proofs/Whitespace.antt")
# The writer that calls the helpers, the helpers, their tests, and the other checked modules of the crate. Every
# other source of the crate must be read as well; a step without one of these would say nothing about a stream.
CALLERS = ("src/stream.rt", "src/stream/frame.rt", "src/stream/frame_tests.rt", "src/stream_tests.rt",
           "src/protocol/head_lines.rt", "src/protocol/framing.rt")

# Where the compiler's repository is, among the sources and among what the build makes.
RATTLE = f"external/{shared.COMPILER_REPOSITORY}"
# The one folder that the pinned Bazel builds into on the machines that these runs have.
DIRECTORY = "bazel-out/k8-fastbuild/bin"
COMPILER = f"{RATTLE}/rattle"
# The compiler's library, in the order in which every command names it, and who makes each kind of its files.
LIBRARY = ("core", "os", "access", "global", "alloc", "heap", "std")
KINDS = {".rti": "RattleInterface", ".rtb": "RattleBodies", ".contracts": "RattleContracts", ".theorem": "RattleTheorem",
         ".linked-theorem": "RattleTheorem", ".typing": "RattleTyping", ".verdict": "RattleVerdict", ".test-list": "RattleTestList"}
# The logic of the pinned compiler, for a verdict and for every other step: how many `--logic` values a command has and
# how many sources a step reads for them, each with the SHA-256 of the list (`shared.digest`: the values in the order of
# the command, the paths sorted). Another compiler needs new values here, which the refusal prints. This binds which
# files a step reads. What is in them is the compiler's commit, and what they prove is not claimed here.
LOGIC = {
    True: ((42, "6508640f297aa7de2441f5016794834b63c241c5fa92967b48f80a5452e3c62b"),
           (1759, "6fa0bcdcdd81e4f4d5026c731c42084ba9de64c2d5951c402ef5c676f5a712ca")),
    False: ((41, "a0618332cdcdd10a57a5a4e513414619940faae88a44e9078ebc52ecb9b4bd30"),
            (1749, "210fa884a2055fc595ffac68fec96707b03be051e8c97710814bd733ea170b30")),
}

# How the pinned rules hash the logic: four steps, each the one before with so many more of the folders behind it.
HASHES = (("compiler_logic", 16), ("stated_logic", 21), ("logic", 4), ("linux_logic", 1))
# What the shell of the two steps that check the logic runs before the compiler takes its place.
CHECKED = {"checked_logic": "", "checked_linux_logic": "cp -RL {0}/checked_logic/. {0}/checked_linux_logic\nchmod -R u+w {0}/checked_linux_logic\n"}

# The one variable that the pinned rules set for a step, whole. It tunes how the compiler takes memory.
ENVIRONMENT = [("GLIBC_TUNABLES", "glibc.malloc.top_pad=67108864:glibc.malloc.hugetlb=1:glibc.malloc.tcache_count=1000")]
# The only files that two actions make: links that Bazel's rules for Rust set up, 62 of the toolchain and 2 of its empty
# allocator libraries, each by the very same action twice. Pinned like the logic, by one line for each: the kind of
# action, its target and the path, sorted. Another toolchain needs a new value here.
LINKS = (64, "56e5e74039b9764754a03a00dcdba5b5a3422e5d038cd2d1bf74f99787a31471")
# The threads that the pinned rules give each step that proves or checks. A step that reads no logic has one.
PROOF_THREADS = "12"
# The steps that read no logic, each with the second file that it makes and the flag that names it.
SECOND = {"interface": (".rtc", "--codegen-output"), "bodies": (".rtg", "--export-output"), "test-list": (None, None)}
# All files that one step makes, by the ending of the first.
FAMILIES = {".rti": ("", ".rtc"), ".rtb": ("", ".rtg"), ".contracts": ("", ".layouts", ".below", ".records", ".cache")}

# One step whose whole command and inputs are bound: its output, its target, the word after the compiler, its crate and
# the source file it starts from; whether it is the crate with its tests; the interfaces it takes, in order; the crate
# whose contracts it takes beside the library's, with the side files it reads of them; its `.antt` files, each with its
# flag; the sources it reads without naming them; whether it has `--if-io-tests`; and for a verdict or a typing the
# theorems of Fang and of the program, in order, and the crates whose bodies a verdict takes.
Role = collections.namedtuple("Role", "output owner command crate root tested interfaces contracts beside antt reads io "
                              "theorems bodies", defaults=(None, False, (), None, (), (), (), False, (), ()))
IO_TARGET, IO_PROOF = "//:protocol_test_io_harness", f"{RATTLE}/bazel/harness/proofs/Lib.antt"
# The values of `--if-io-tests`, in the order of the command: also the interfaces of the steps that have it.
IO_VALUES = (f"{RATTLE}/library/core/core.rti", "fang.tests.rti", f"{RATTLE}/library/std/std.rti")


def roles(code):
    """Every step that is bound, for these sources of the crate. The three with `io` are the only ones in the graph that
    may have `--if-io-tests`: the program for tests with input or output, which is an empty file if there are none."""
    ends = (f"{RATTLE}/library/core/core.rti", f"{RATTLE}/library/std/std.rti")
    given, spec, proofs = ([(flag, path.split("/", 1)[1], path) for path in paths]
                           for flag, paths in (("--antt", SPECS), ("--spec", SPECS), ("--antt", PROOFS)))
    fang = dict(crate="fang", root="src/lib.rt", interfaces=ends, reads=code)
    tests, own, below = "fang.tests.contracts", (".below", ".records"), (".below",)
    plain = dict(interfaces=IO_VALUES, contracts=tests, beside=below)
    io = plain | dict(crate="protocol_test_io_harness", root=f"{RATTLE}/bazel/harness/with_io.rt", io=True,
                      antt=[("--antt", "Lib.antt", IO_PROOF)],
                      reads=(f"{RATTLE}/bazel/harness/with_io.rt", f"{RATTLE}/bazel/harness/protocol.rt"))
    linked = ("fang.tests.linked-theorem",)
    # What the theorems and verdicts take as interfaces and bodies: made from the same sources, by the same compiler.
    exchange = dict(crate="exchange_loopback", root="tests/exchange.rt", interfaces=(ends[0], "fang.rti", ends[1]), reads=("tests/exchange.rt",))
    harness = dict(crate="protocol_test_harness", root=shared.HARNESS_ROOT, reads=(shared.HARNESS_ROOT, f"{RATTLE}/bazel/harness/protocol.rt"))
    compiled = [
        Role(f"{target[2:].replace(':', '/').lstrip('/')}{ending}", target, command, **given_to, tested=target.endswith(".tests"))
        for target, given_to, made in (
            ("//:fang", fang, (".rti", ".rtb")), ("//:fang.tests", fang, (".rti", ".rtb")),
            ("//:protocol_test_harness", harness | dict(interfaces=IO_VALUES), (".rtb",)),
            (IO_TARGET, {key: io[key] for key in ("crate", "root", "interfaces", "reads")}, (".rtb",)),
            ("//tests:exchange_loopback", exchange, (".rtb",)))
        for ending, command in ((".rti", "interface"), (".rtb", "bodies")) if ending in made]
    return (
        *compiled,
        Role("fang.tests.test-list", "//:fang.tests", "test-list", **fang, tested=True),
        Role("fang.contracts", "//:fang", "contracts", **fang, antt=given),
        Role("fang.tests.contracts", "//:fang.tests", "contracts", **fang, tested=True, antt=given),
        Role("fang.tests.theorem", "//:fang.tests", "theorem", **fang, tested=True, antt=proofs + spec),
        Role("fang.tests.linked-theorem", "//:fang.tests", "theorem", **fang, tested=True, antt=proofs, contracts=tests, beside=own),
        Role("fang.theorem", "//:fang", "theorem", **fang, antt=proofs, contracts="fang.contracts", beside=own),
        Role("fang.typing", "//:fang", "typing", "fang", theorems=("fang.theorem",)),
        Role("protocol_test_harness.theorem", "//:protocol_test_harness", "theorem", **plain, **harness),
        Role("protocol_test_io_harness.theorem", IO_TARGET, "theorem", **io),
        Role("protocol_test_io_harness.tests.theorem", f"{IO_TARGET}.tests", "theorem", **io, tested=True),
        Role("tests/exchange_loopback.theorem", "//tests:exchange_loopback", "theorem", **exchange, contracts="fang.contracts", beside=below),
        Role("protocol_test_harness.verdict", "//:protocol_test_harness", "verdict", "protocol_test_harness",
             theorems=(*linked, "protocol_test_harness.theorem"), bodies=("fang.tests.rtb", "protocol_test_harness.rtb")),
        Role("protocol_test_io_harness.verdict", IO_TARGET, "verdict", "protocol_test_io_harness", io=True,
             theorems=(*linked, "protocol_test_io_harness.theorem"), bodies=("fang.tests.rtb", "protocol_test_io_harness.rtb")),
        Role("tests/exchange_loopback.verdict", "//tests:exchange_loopback", "verdict", "exchange_loopback",
             theorems=("fang.typing", "tests/exchange_loopback.theorem"), bodies=("fang.rtb", "tests/exchange_loopback.rtb")),
    )


# The tests, each with the programs that it runs, by the name of the verdict that each is a copy of, and with what else it
# finds beside its script. A program is published by the copy of the pinned rules, word for word.
TESTS = {"//:protocol_test": (("protocol_test_harness", "protocol_test_io_harness"), ("fang.tests.test-list",), (f"{RATTLE}/bazel/run_tests.sh",)),
         "//tests:exchange_loopback_test": (("tests/exchange_loopback",), (), ())}
COPY = ["/bin/bash", "-c", 'cp "$1" "$2"', ""]
PATH = [{"key": "PATH", "value": "/bin:/usr/bin:/usr/local/bin"}]
SETUP = ("external/bazel_tools/tools/test/generate-xml.sh", "external/bazel_tools/tools/test/test-setup.sh")

# Flags with which a command proves less, or keeps something else, beside the shared checker's forbidden list. The
# commands that are bound here have exactly their own words. This refuses the flags in every other step of Fang.
NARROWING = ("--only", "--trial", "--no-callees", "--records", "--mir")

# The latch in the stream's sources. `METHODS` are its checked methods, all in `frame.rt`.
WRITER, HELPERS, HELPER_TESTS = "src/stream.rt", "src/stream/frame.rt", "src/stream/frame_tests.rt"
METHODS = ("open", "is_shut", "close", "took", "ending")


class Refused(AssertionError):
    """A refusal in the words of this file. None of it comes from what was refused, apart from names that the rules have too."""


def refuse_unless(holds, what):
    if not holds:
        raise Refused(what)


def in_own_words(work):
    """Whatever stops this work ends in a `Refused`. The shared checker puts a value of the graph behind a colon, and an error of
    Python's own can hold one anywhere, so of the first only what is before it is said, and of the second only its kind."""
    @functools.wraps(work)
    def guarded(*given, **more):
        try:
            return work(*given, **more)
        except Refused:
            raise
        except AssertionError as error:
            said = str(error).partition(":")[0]
        except Exception as error:
            said = f"the graph is not built as the pinned Bazel builds one: {type(error).__name__}"
        raise Refused(said)
    return guarded


def difference(found, wanted):
    """What is missing, and what is there too often, by name. What the rules do not have at all is only counted."""
    found, wanted = collections.Counter(found), collections.Counter(wanted)
    more = found - wanted
    return (f"unexpected {sorted(item for item in more.elements() if item in wanted)} and {sum(times for item, times in more.items() if item not in wanted)} "
            f"that the rules do not have, missing {sorted((wanted - found).elements())}")


def same(found, wanted, what):
    found, wanted = list(found), list(wanted)
    refuse_unless(collections.Counter(found) == collections.Counter(wanted), f"{what}: {difference(found, wanted)}")


def weakening(arguments, flags):
    """Which of these flags a command has, alone or with a value after `=`. `--no-fallback` with a value is one."""
    return {flag for flag in flags for word in arguments
            if word == flag or word.startswith(flag if flag.endswith("=") else flag + "=")}


class Graph(shared.Graph):
    """The shared checker's graph, with its paths listed once. A path that two artifacts have is refused as there."""

    def __init__(self, raw):
        super().__init__(raw)
        self.places = collections.defaultdict(list)
        for identifier, path in self.paths.items():
            self.places[path].append(identifier)
        self.read = {}
        # By the identity of their rows: the actions whose whole command was compared, and those of which everything that they
        # read was, a step without a command among them.
        self.compared, self.bound = set(), set()
        self.names = frozenset()

    def told(self, name):
        """A name out of the graph as a refusal may repeat it."""
        return name if type(name) is str and name in self.names else "(a name that the rules do not have)"

    def step(self, action):
        return f"{self.told(self.owner(action))} {self.told(action['mnemonic'])}"

    def inputs(self, action):
        """The same as there, once for each action."""
        if id(action) not in self.read:
            self.read[id(action)] = super().inputs(action)
        return self.read[id(action)]

    def only_artifact(self, path, what):
        """The path is one of the rules', or was compared with theirs."""
        found = self.places.get(path, [])
        refuse_unless(len(found) == 1, f"missing or repeated artifact of {what}: {path}")
        return found[0]

    def only_producer(self, identifier, what):
        found = self.producers.get(identifier, [])
        refuse_unless(len(found) == 1, f"missing or competing producer of {what}: {self.told(self.paths[identifier])}")
        return found[0]


def is_fang(graph, action):
    return not graph.owner(action).startswith("@@")


def maker_of(output):
    """The target and the kind of action that may make a file, by its path below the output directory."""
    hashes = re.fullmatch(rf"{re.escape(RATTLE)}/bazel/(\w+)\.hashes", output)
    if hashes:
        return f"@@{shared.COMPILER_REPOSITORY}//bazel:{hashes[1]}", "Action"
    if output == COMPILER:
        return f"@@{shared.COMPILER_REPOSITORY}//:bootstrapped", "Genrule"
    for linux in shared.LOGIC.values():
        for path, target, mnemonic in linux.values():
            if output == f"{RATTLE}/{path}":
                return f"@@{shared.COMPILER_REPOSITORY}{target}", mnemonic or "Action"
    ending = "." + family(output)[0].rsplit(".", 1)[-1]
    library = re.fullmatch(rf"{re.escape(RATTLE)}/library/(\w+)/(\w+)\..*", output)
    if library:
        refuse_unless(library[1] == library[2] and library[1] in LIBRARY, f"no such library: {output}")
        return f"@@{shared.COMPILER_REPOSITORY}//library/{library[1]}:{library[1]}", KINDS[ending]
    package, _, name = output.rpartition("/")
    name = re.fullmatch(r"(\w+(?:\.tests)?)\.[\w-]+(?:\.\w+)?", name)[1]
    return f"//{package}:{name}", KINDS[ending]


def family(output):
    """Every file that the maker of this one makes, in one action: the file itself and those beside it."""
    first = re.fullmatch(r"(.+?)(\.rti|\.rtc|\.rtb|\.rtg|\.contracts|\.linked-theorem|\.theorem|\.typing|\.verdict)(?:\.\w+)?", output)
    if not first:
        return [output]  # The compiler, the checked logic and the hashes come alone.
    stem, ending = first.groups()
    ending = {".rtc": ".rti", ".rtg": ".rtb"}.get(ending, ending)
    if ending in (".rti", ".rtb"):
        return [stem + ending, stem + FAMILIES[ending][1]]
    return [stem + ending + beside for beside in FAMILIES.get(ending, ("", ".cache"))]


def vocabulary(code):
    """Every path, target and kind of action that the rules name, for these sources of the crate."""
    names = {*KINDS.values(), "Action", "Genrule", "RattlePublish", "TestRunner", "RunfilesTree", "FileWrite", "RepoMappingManifest", "SymlinkTree",
             "SourceSymlinkManifest", *TESTS, *SETUP, "external/bazel_tools/tools/genrule/genrule-setup.sh", f"{RATTLE}/build/rattle", f"{RATTLE}/bazel/hash_library.sh"}
    made = {COMPILER, *(f"{RATTLE}/bazel/{name}.hashes" for name, _ in HASHES), *(f"{RATTLE}/bazel/{name}" for name in CHECKED)}
    for role in roles(code):
        _, sources, products = expected(role, DIRECTORY, [])
        names.update(sources)
        made.update(products, family(role.output))
    for output in sorted(made):
        names.update(maker_of(output))
        made.update(family(output))
    for test, (programs, products, sources) in TESTS.items():
        script = script_of(test)
        names.update(sources)
        made.update(programs, products, (script, f"{script}.repo_mapping", f"{script}.runfiles", f"{script}.runfiles/MANIFEST", f"{script}.runfiles_manifest"))
    return frozenset(names | {f"{DIRECTORY}/{output}" for output in made})


def script_of(test):
    return test[2:].replace(":", "/").lstrip("/") + ".sh"


def makes_all(graph, directory, action, output):
    """The action makes this file with everything beside it, and nothing else."""
    found, wanted = [graph.paths[int(item)] for item in action["outputIds"]], [f"{directory}/{name}" for name in family(output)]
    if f"{directory}/{output}" in graph.names:
        same(found, wanted, f"the files that make {output}")
    # The library has steps that no bound step reads, such as its verdicts. These rules have no name for their files.
    refuse_unless(sorted(found) == sorted(wanted), "the files that make a file that the rules do not name")


def environment(graph, action):
    """The step has the one variable of the pinned rules, once."""
    rows = [(item["key"], item["value"]) for item in action.get("environmentVariables", [])]
    refuse_unless(rows == ENVIRONMENT, f"the environment of {graph.step(action)} is another one")


def check_whole(graph, directory, kept=False):
    """What holds for every action of the graph, also for one whose files nobody reads.

    A path has one maker and one artifact, and no action reads what it makes. Only the pinned links of the Rust toolchain
    have two, which are the very same action. Every step of the compiler makes its file with all that belong beside it,
    and has the pinned rules' environment."""
    links = []
    for identifier, makers in graph.producers.items():
        path = graph.paths[identifier]
        if len(makers) != 1:
            refuse_unless(len(makers) == 2 and makers[0] is not makers[1] and makers[0] == makers[1]
                          and makers[0]["mnemonic"] in ("Symlink", "SolibSymlink"), f"missing or competing producer of {graph.told(path)}")
            links.append(f"{makers[0]['mnemonic']} {graph.owner(makers[0])} {path}")
        refuse_unless(len(graph.places[path]) == 1, f"an action makes {graph.told(path)}, and another artifact has this path")
    # No bound step reads one of those links, so a kept graph has none of them.
    if kept:
        refuse_unless(not links, f"a kept graph has {len(links)} links that two actions make")
    else:
        pinned(sorted(links), LINKS, "the links that two actions make")
    for action in graph.actions:
        refuse_unless(not {int(item) for item in action["outputIds"]} & graph.inputs(action),
                      f"{graph.step(action)} reads what it makes")
        keys = [item["key"] for item in action.get("environmentVariables", [])]
        refuse_unless(len(set(keys)) == len(keys), f"the environment of {graph.step(action)} has a variable twice")
        if not action["mnemonic"].startswith("Rattle") or not action["outputIds"]:
            continue
        output = graph.paths[int(action["outputIds"][0])].removeprefix(directory + "/")
        makes_all(graph, directory, action, output)
        if action["mnemonic"] == "RattlePublish":
            refuse_unless(not keys, f"the environment of a step that publishes a program has {len(keys)} variables")
        else:
            environment(graph, action)


def check_logic(graph, directory):
    """The compiler, the hashes of the logic and the checked logic are made by exactly the pinned rules' commands. The
    folders and the files in them are the pinned ones, so the four scripts follow from them word for word. Every source
    that they read is the one artifact with its path, and nothing makes it. Every product is what the step before made."""
    base, made = f"{directory}/{RATTLE}/bazel", {}

    def maker(name, output):
        """The one action that makes this, and it is the pinned rules'."""
        action = graph.only_producer(graph.only_artifact(output, name), name)
        refuse_unless((graph.owner(action), action["mnemonic"]) == maker_of(output.removeprefix(directory + "/")),
                      f"unexpected producer of {name}: {graph.step(action)}")
        return action

    def step(name, output, command, reads):
        """This command, the inputs that belong to it, and the one output."""
        action = maker(name, output)
        makes_all(graph, directory, action, output.removeprefix(directory + "/"))
        refuse_unless(graph.arguments(action) == command, f"the command that makes {name} is not the pinned rules'")
        graph.compared.add(id(action))
        same([graph.paths[item] for item in graph.inputs(action)], reads, f"what makes {name} reads")
        for item in graph.inputs(action):
            path = graph.paths[item]
            if path.startswith("bazel-out/"):
                refuse_unless(made.get(path) == item, f"what makes {name} reads {path}, which no step before it made")
            else:
                refuse_unless(not graph.producers.get(item) and graph.only_artifact(path, f"a source of {name}") == item,
                              f"what makes {name} reads a source that an action makes: {path}")
        made[output] = int(action["outputIds"][0])
        return action

    action = maker("checked_linux_logic", f"{base}/checked_linux_logic")
    logic = pinned(values_of(graph.arguments(action), "--logic"), LOGIC[True][0], "the logic that checked_linux_logic names")
    folders = [value.partition("=") for value in logic]
    paths = pinned(sorted(graph.paths[item] for item in graph.inputs(action) if graph.paths[item].endswith(".antt")), LOGIC[True][1],
                   "the logic sources of checked_linux_logic")
    files = {folder: [path for path in paths if path.startswith(folder + "/")] for _, _, folder in folders}

    action = step("the compiler", f"{directory}/{COMPILER}", ["/bin/bash", "-c", "source external/bazel_tools/tools/genrule/genrule-setup.sh; "
                                                     f"cp {RATTLE}/build/rattle {directory}/{COMPILER}"],
         ["external/bazel_tools/tools/genrule/genrule-setup.sh", f"{RATTLE}/build/rattle"])
    refuse_unless(action.get("environmentVariables") == PATH,
                  "the environment of the compiler is another one")
    done, before = 0, None
    for name, count in HASHES:
        output, tool = f"{base}/{name}.hashes", f"{RATTLE}/bazel/hash_library.sh"
        lines = ["set -e", f"exec > {output}", *([f"cat {before}"] if before else [])]
        lines += [f"bash {tool} {library} '{folder}' " + " ".join(path[len(folder) + 1:] for path in files[folder])
                  for library, _, folder in folders[done:done + count]]
        action = step(f"{name}.hashes", output, ["/bin/bash", "-c", "\n".join(lines)],
                      [tool, *([before] if before else []), *(path for _, _, folder in folders[done:done + count] for path in files[folder])])
        refuse_unless(not action.get("environmentVariables"), f"the environment of {name}.hashes")
        done, before = done + count, output
    for (name, first), hashes, count in zip(CHECKED.items(), ("logic", "linux_logic"), (len(folders) - 1, len(folders))):
        command = ["/bin/bash", "-c", f"set -e\n{first.format(base)}exec {directory}/{COMPILER} \"$@\"", "", "logic", "--crate-name", name,
                   "--output", f"{base}/{name}", "--threads", PROOF_THREADS, "--logic-hashes", f"{base}/{hashes}.hashes",
                   *(word for value in logic[:count] for word in ("--logic", value))]
        step(name, f"{base}/{name}", command,
             [f"{directory}/{COMPILER}", f"{base}/{hashes}.hashes", *([f"{base}/checked_logic"] if first else []),
              *(path for _, _, folder in folders[:count] for path in files[folder])])


def expected(role, directory, logic):
    """The whole command of a step after the compiler, and the paths of all that it reads: sources, and products."""
    def made(output):
        return f"{directory}/{output}"

    if role.command in SECOND:
        ending, second = SECOND[role.command]
        codegen = [output.removesuffix(".rti") + ".rtc" for output in role.interfaces]
        words = [role.command, "--crate-name", role.crate, *(["--tests"] if role.tested else []), "--threads", "1",
                 "--output", made(role.output)]
        words += [word for output in role.interfaces for word in ("--interface", made(output))]
        words += [word for output in codegen for word in ("--codegen-interface", made(output))]
        words += [*([second, made(role.output.rsplit(".", 1)[0] + ending)] if second else []), role.root]
        return words, list(role.reads), sorted({COMPILER, *role.interfaces, *codegen})

    verdict, step = role.command == "verdict", shared.LOGIC[role.command == "verdict"]
    library = [f"{RATTLE}/library/{name}/{name}" for name in LIBRARY]
    contracts = [] if verdict else [f"{name}.contracts" for name in library]
    words = [role.command, "--crate-name", role.crate]
    words += ["--library-crates", ",".join(LIBRARY)] if role.command == "contracts" else []
    words += ["--tests"] if role.tested else []
    words += ["--output", made(role.output), "--threads", PROOF_THREADS]
    words += ["--logic-hashes", made(f"{RATTLE}/{step['--logic-hashes'][0]}")]
    words += [word for value in logic for word in ("--logic", value)]
    words += ["--checked-logic", made(f"{RATTLE}/{step['--checked-logic'][0]}")]
    words += ["--no-fallback"] if verdict else []
    gates = [word for value in IO_VALUES for word in ("--if-io-tests", made(value))] if role.io else []
    words += gates if verdict else []
    words += [word for output in role.interfaces for word in ("--interface", made(output))]
    taken = contracts + ([role.contracts] if role.contracts else [])
    words += [word for output in taken for word in ("--contracts", made(output))]
    words += [word for flag, name, path in role.antt for word in (flag, f"{name}={path}")]
    words += [] if verdict else gates
    bodies = [*(f"{name}.rtb" for name in library), *role.bodies] if verdict else []
    theorems = [*(f"{name}.theorem" for name in library if verdict), *role.theorems]
    words += [word for output in bodies for word in ("--bodies", made(output))]
    words += [made(output) for output in theorems]
    words += ["--untracked", role.root] if role.root else []

    beside = [output + (".layouts" if role.command == "typing" else ".below") for output in contracts]
    beside += [role.contracts + ending for ending in role.beside]
    products = {COMPILER, *(f"{RATTLE}/{path}" for path, _, _ in step.values()), *role.interfaces, *taken, *beside,
                *bodies, *theorems, *(IO_VALUES if role.io else ())}
    return words, [*role.reads, *(path for _, _, path in role.antt)], sorted(products)


def values_of(arguments, flag):
    return [arguments[index + 1] for index, word in enumerate(arguments[:-1]) if word == flag]


def pinned(found, pin, what):
    """This list is the pinned one, by its length and its digest."""
    refuse_unless((len(found), shared.digest(found)) == pin, f"{what}: {len(found)} with SHA-256 {shared.digest(found)}, not {pin}")
    return found


def check_role(graph, directory, role):
    """One step has exactly its own command, reads exactly what the command stands for, and each file that it reads
    has the one maker that it should have. Returns what was bound, for the record."""
    own = graph.only_artifact(f"{directory}/{role.output}", role.output)
    action = graph.only_producer(own, role.output)
    refuse_unless((graph.owner(action), action["mnemonic"]) == maker_of(role.output) and graph.owner(action) == role.owner,
                  f"unexpected producer of {role.output}: {graph.step(action)}")
    compiled = role.command in SECOND

    # The command, word for word.
    arguments, verdict = graph.arguments(action), role.command == "verdict"
    logic = values_of(arguments, "--logic")
    if not compiled:
        pinned(logic, LOGIC[verdict][0], f"the logic that {role.output} names")
    words, sources, products = expected(role, directory, logic)
    words = [f"{directory}/{COMPILER}", *words]
    same(arguments, words, f"the command of {role.output}")
    refuse_unless(arguments == words, f"the command of {role.output} has its words in another order")
    graph.compared.add(id(action))

    # What it reads: each file once, the products from their own makers, and the sources made by nothing.
    inputs = graph.inputs(action)
    read = {identifier: graph.paths[identifier] for identifier in inputs}
    checked = [path.partition("=")[2] + "/" for path in logic]
    of_logic = {identifier for identifier, path in read.items() if path.endswith(".antt") and path.startswith(tuple(checked))}
    if not compiled:
        pinned(sorted(read[identifier] for identifier in of_logic), LOGIC[verdict][1], f"the logic sources of {role.output}")
    same([path for identifier, path in read.items() if identifier not in of_logic],
         [*sources, *(f"{directory}/{output}" for output in products)], f"what {role.output} reads")
    place = {path: identifier for identifier, path in read.items()}
    for output in products:
        identifier = graph.only_artifact(f"{directory}/{output}", output)
        maker = graph.only_producer(identifier, output)
        refuse_unless(identifier in inputs and (graph.owner(maker), maker["mnemonic"]) == maker_of(output),
                      f"unexpected producer of {output}, which {role.output} reads: {graph.step(maker)}")
    own_sources = [identifier for identifier, path in read.items() if not path.startswith(directory + "/")]
    odd = [read[identifier] for identifier in own_sources
           if graph.producers.get(identifier) or graph.only_artifact(read[identifier], "a source") != identifier]
    refuse_unless(not odd, f"{role.output} reads a source that an action makes: {odd[:3]}")

    if not compiled:
        # The checked logic that it takes was made from these very sources, under the same names.
        maker = graph.only_producer(place[f"{directory}/{RATTLE}/{shared.LOGIC[verdict]['--checked-logic'][0]}"], "the checked logic")
        refuse_unless({identifier for identifier in graph.inputs(maker) if not graph.producers.get(identifier)} == of_logic
                      and values_of(graph.arguments(maker), "--logic") == logic,
                      f"{role.output} does not read the logic that its checked logic was made from")
    return {"output": role.output, "id": own, "owner": role.owner, "words": len(words), "inputs": len(inputs),
            "logic_sources": len(of_logic), "code": sum(path.endswith(".rt") for path in role.reads),
            "if_io_tests": role.io, "selected": [{"as": flag, "path": path, "id": place[path]} for flag, _, path in role.antt],
            "products": [{"path": output, "id": place[f"{directory}/{output}"], "maker": maker_of(output)[0]} for output in products]}


def check_other_steps(graph, directory, bound, kept=False):
    """The graph has no verdict beside those that are bound, and no other step of Fang's proves less by a flag. A kept graph
    has no such step, or not its command: those were judged when it was made."""
    verdicts = [graph.paths[int(item)] for action in graph.actions if action["mnemonic"] == "RattleVerdict"
                for item in action["outputIds"]]
    same([path for path in verdicts if not path.endswith(".cache")],
         [f"{directory}/{role.output}" for role in bound if role.command == "verdict"], "the verdicts of the graph")
    own = {f"{directory}/{role.output}" for role in bound}
    for action in graph.actions:
        if (is_fang(graph, action) and (action["mnemonic"] in KINDS.values() or "arguments" in action)
                and graph.paths[int(action["outputIds"][0])] not in own and not (kept and "arguments" not in action)):
            weak = weakening(graph.arguments(action), shared.FORBIDDEN + NARROWING)
            refuse_unless(not weak, f"{graph.step(action)} is made with {sorted(weak)}")


def check_publications(graph, directory):
    """Each verdict is copied once, whole, to the program of its name, and each test gets exactly those programs.

    Artifact ids tie the three together: what the step that publishes reads is the output of the verdict's own step, and
    what the test finds is the output of the step that publishes. Returns them for the record."""
    def only(kind, owner):
        found = [action for action in graph.actions if (action["mnemonic"], graph.owner(action)) == (kind, owner)]
        refuse_unless(len(found) == 1, f"{len(found)} actions {kind} of {owner}, not one")
        return found[0]

    def reads(action, wanted, what):
        """The action reads these files alone. Returns them by path."""
        found = {graph.paths[item]: item for item in graph.inputs(action)}
        same([graph.paths[item] for item in graph.inputs(action)], wanted, f"what {what} reads")
        odd = [path for path, item in found.items() if graph.only_artifact(path, what) != item
               or not path.startswith(directory + "/") and graph.producers.get(item)]
        refuse_unless(not odd, f"{what} reads a source that an action makes: {odd}")
        return found

    programs = [program for names, _, _ in TESTS.values() for program in names]
    same([graph.paths[int(item)] for action in graph.actions if action["mnemonic"] == "RattlePublish" for item in action["outputIds"]],
         [f"{directory}/{program}" for program in programs], "the published programs of the graph")
    same([graph.owner(action) for action in graph.actions if action["mnemonic"] == "TestRunner"], TESTS, "the tests of the graph")
    record = []
    for test, (names, products, sources) in TESTS.items():
        script = script_of(test)
        for program in names:
            path, verdict = f"{directory}/{program}", f"{directory}/{program}.verdict"
            published, proved = graph.only_artifact(path, program), graph.only_artifact(verdict, f"the verdict of {program}")
            step, owner = graph.only_producer(published, program), maker_of(f"{program}.verdict")[0]
            refuse_unless(graph.owner(step) == owner, f"unexpected producer of {program}: {graph.told(graph.owner(step))}")
            refuse_unless(graph.arguments(step) == [*COPY, verdict, path], f"the command that publishes {program} is not the pinned rules'")
            graph.compared.add(id(step))
            reads(step, [verdict], f"the step that publishes {program}")
            record.append({"program": path, "id": published, "verdict": verdict, "verdict_id": proved, "owner": owner, "test": test})
        # What the test finds, and what its own step runs. Bazel itself writes the script and the lists of the files, and
        # the list of the crate's tests is one of the bound steps.
        listed = f"{directory}/{script}.runfiles_manifest"
        written = {f"{directory}/{script}": ("FileWrite", []), f"{directory}/{script}.repo_mapping": ("RepoMappingManifest", []),
                   f"{directory}/{script}.runfiles/MANIFEST": ("SymlinkTree", [listed]), listed: ("SourceSymlinkManifest", [])}
        for path, (kind, wanted) in written.items():
            step = graph.only_producer(graph.only_artifact(path, f"a file of {test}"), path)
            refuse_unless((graph.owner(step), step["mnemonic"]) == (test, kind) and not step.get("arguments") and not step.get("environmentVariables"),
                          f"unexpected producer of {path}: {graph.step(step)}")
            reads(step, wanted, f"the step that writes {path}")
            same([graph.paths[int(item)] for item in step["outputIds"]], [path], f"the files of the step that writes {path}")
            graph.bound.add(id(step))
        tree, runner = only("RunfilesTree", test), only("TestRunner", test)
        reads(tree, [*(path for path in written if path != listed), *(f"{directory}/{name}" for name in (*products, *names)), *sources], f"{test}'s files")
        graph.bound.add(id(tree))
        same([graph.paths[int(item)] for item in tree["outputIds"]], [f"{directory}/{script}.runfiles"], f"the folder of {test}'s files")
        reads(runner, [f"{directory}/{script}.runfiles", *SETUP], f"the step of {test}")
        refuse_unless(graph.arguments(runner) == [SETUP[1], script if "/" in script else f"./{script}"], f"the command of {test} is another one")
        logs = f"{directory.removesuffix('/bin')}/testlogs/{script.removesuffix('.sh')}"
        same([graph.paths[int(item)] for item in runner["outputIds"]], [f"{logs}/test.{ending}" for ending in ("log", "xml", "cache_status", "outputs")], f"the files of the step of {test}")
        graph.compared.add(id(runner))
        refuse_unless(runner.get("environmentVariables") == PATH, f"the environment of {test} is another one")
    return record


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


def judged(raw, code, kept=False):
    """Check the graph. Return it with what was bound."""
    graph = Graph(raw)
    graph.names = vocabulary(code)
    ending = "/fang.typing"
    found = [path for path in graph.paths.values() if path.endswith(ending) and shared.OUTPUT_DIRECTORY.fullmatch(path[:-len(ending)])]
    refuse_unless(found == [DIRECTORY + ending], "missing, repeated or other output directory")
    bound = roles(code)
    check_whole(graph, DIRECTORY, kept)
    check_logic(graph, DIRECTORY)
    record = [check_role(graph, DIRECTORY, role) for role in bound]
    check_other_steps(graph, DIRECTORY, bound, kept)
    return graph, {"steps": record, "published": check_publications(graph, DIRECTORY)}


@in_own_words
def check(raw, code, kept=False):
    """Check the graph and return what was bound."""
    return judged(raw, code, kept)[1]


# Every field that the pinned Bazel gives the parts of a graph that are read here. One with another name is refused, and
# only counted. What stands inside a field that is not read, such as the configurations, is neither looked at nor kept.
FIELDS = {
    "the graph": "artifacts actions targets depSetOfFiles configuration aspectDescriptors ruleClasses pathFragments",
    "targets": "id label ruleClassId", "pathFragments": "id label parentId", "artifacts": "id pathFragmentId isTreeArtifact",
    "depSetOfFiles": "id directArtifactIds transitiveDepSetIds", "variable": "key value", "paramFiles": "execPath arguments",
    "actions": "targetId aspectDescriptorIds actionKey mnemonic configurationId arguments environmentVariables inputDepSetIds outputIds "
               "discoversInputs executionInfo paramFiles primaryOutputId executionPlatform templateContent substitutions fileContents "
               "unresolvedSymlinkTarget isExecutable"}
# The names that a kept graph may have: parts of a path, labels of targets, and kinds of action.
KEPT_NAMES = {"pathFragments": re.compile(r"(?!\.{1,2}$)[\w@+.=~'-]{1,200}"), "actions": re.compile(r"[A-Za-z]{1,40}"),
              "targets": re.compile(r"(?=.{1,300}$)(?:@{1,2}[\w.+~-]*)?//[\w@+.=~/-]*:[\w@+.=~/-]+")}


@in_own_words
def reduced(raw, code, kept=False):
    """The graph as it may be published, as text, with what was bound in it. It has the steps that `check` compared whole, each with
    its command, its environment and what it reads, and for each file that they read the step that makes it, with its kind, target
    and outputs alone. There is no other step, target, path or artifact. All else can hold a private value, so it is left out. A
    graph that this returned gives exactly itself again: what nothing refers to is dropped here, so in a kept graph it shows."""
    def known(item, what):
        odd = set(item) - set(FIELDS[what].split())
        refuse_unless(not odd, f"{what}: the graph has fields that are not known here: {len(odd)}")
        return item

    def number(item):
        refuse_unless(type(item) is int and 0 < item < 2 ** 31, "the graph has an id that is no number")
        return item

    def name(item, what):
        refuse_unless(type(item) is str and KEPT_NAMES[what].fullmatch(item), f"{what}: the graph has a name that is not kept")
        return item

    for part in ("targets", "pathFragments", "artifacts", "depSetOfFiles", "actions"):
        for row in raw[part]:
            known(row, part)
    for action in raw["actions"]:
        for part, rows in (("variable", "environmentVariables"), ("paramFiles", "paramFiles")):
            for item in action.get(rows, []):
                known(item, part)
    graph, record = judged(known(raw, "the graph"), code, kept)
    whole = graph.compared | graph.bound
    read = {item for action in raw["actions"] if id(action) in whole for item in graph.inputs(action)}
    found, sets, artifacts = {"actions": []}, set(), set(read)
    for action in raw["actions"]:
        if id(action) not in whole and not read & {int(item) for item in action["outputIds"]}:
            continue
        row = {"targetId": number(action["targetId"]), "mnemonic": name(action["mnemonic"], "actions"), "outputIds": [number(item) for item in action["outputIds"]]}
        artifacts.update(row["outputIds"])
        if id(action) in whole:
            row["inputDepSetIds"] = [number(item) for item in action.get("inputDepSetIds", [])]
            sets.update(row["inputDepSetIds"])
        if id(action) in graph.compared:
            row["arguments"] = graph.arguments(action)
        rows = [{"key": item["key"], "value": item.get("value")} for item in action.get("environmentVariables", [])]
        if rows and (id(action) in graph.compared or action["mnemonic"].startswith("Rattle")):
            refuse_unless(rows == PATH or [(item["key"], item["value"]) for item in rows] == ENVIRONMENT, "an environment is not the pinned rules'")
            row["environmentVariables"] = rows
        found["actions"].append(row)
    places = {row["id"]: row for row in raw["depSetOfFiles"]}
    pending = sorted(sets)
    while pending:
        more = {number(item) for item in places[pending.pop()].get("transitiveDepSetIds", [])} - sets
        sets |= more
        pending += more
    found["depSetOfFiles"] = [{"id": number(row["id"])} | {key: [number(item) for item in row[key]] for key in ("directArtifactIds", "transitiveDepSetIds") if key in row}
                              for row in raw["depSetOfFiles"] if row["id"] in sets]
    found["artifacts"] = [{key: number(row[key]) for key in ("id", "pathFragmentId")} for row in raw["artifacts"] if row["id"] in artifacts]
    places, parts = {row["id"]: row for row in raw["pathFragments"]}, set()
    for row in found["artifacts"]:
        part = row["pathFragmentId"]
        while part and part not in parts:
            parts.add(part)
            part = places[part].get("parentId", 0)
    found["pathFragments"] = [{"id": number(row["id"]), "label": name(row["label"], "pathFragments")} | ({"parentId": number(row["parentId"])} if "parentId" in row else {})
                              for row in raw["pathFragments"] if row["id"] in parts]
    owners = {row["targetId"] for row in found["actions"]}
    found["targets"] = [{"id": number(row["id"]), "label": name(row["label"], "targets")} for row in raw["targets"] if row["id"] in owners]
    return json.dumps(found, separators=(",", ":"), sort_keys=True), record


def toolchain_of(text):
    """The files of the compiler's repository that a graph names, by their path in that repository."""
    graph = Graph(json.loads(text))
    found = sorted(path.removeprefix(RATTLE + "/") for path in graph.paths.values() if path.startswith(RATTLE + "/"))
    # Each is opened below that repository, so none may climb out of it or be another spelling of a path.
    strange = sum(path.startswith("/") or path != PurePosixPath(path).as_posix() or ".." in path.split("/") or not path.isprintable() for path in found)
    refuse_unless(not strange, f"paths of the compiler's repository that are not plain: {strange}")
    return found


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("graph", type=Path)
    parser.add_argument("--record", type=Path, help="write what was bound here, as JSON, without any command")
    options = parser.parse_args()
    sources = sources_of(ROOT)
    check_writer(lambda path: (ROOT / path).read_text(encoding="utf-8"), sources)
    record = check(json.loads(options.graph.read_text(encoding="utf-8")), sources)
    for row in record["steps"]:
        print(f"{row['output']}: made by {row['owner']} with exactly its {row['words']} words"
              f"{', with --if-io-tests,' if row['if_io_tests'] else ''} from {row['inputs']} files: {row['logic_sources']} of logic, "
              f"{row['code']} of code, {len(row['selected'])} selected, {len(row['products'])} products of their own makers", flush=True)
    for row in record["published"]:
        print(f"{row['program']}: published by {row['owner']} from its verdict alone, and run by {row['test']}", flush=True)
    if options.record:
        options.record.write_text(json.dumps(shared.scrubbed(record), indent=1, sort_keys=True) + "\n", encoding="utf-8")
