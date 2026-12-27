"""Strict source-bound hosted native/AnTT diagnostics admission."""
import re

RAN = r"(?:action cache hit|disk cache hit|remote cache hit|internal|local|worker|(?:processwrapper|linux|darwin)-sandbox)"
PROCESSES = rf"INFO: \d+ process(?:es)?(?:: \d+ {RAN}(?:, \d+ {RAN})*)?\."

# The exact pinned runner/Bazel envelopes were observed in #518 native
# job159901949792 (both terminal orders), #531 run51818123472 and #526
# run51779860342 (conditional native empty INFO separators). A finished
# one-test progress line may appear after Found, before Target.
REPORT = re.compile(r"^={20} Test output for //:session_store_test:\n(.*?)^={80}\n", re.MULTILINE | re.DOTALL)
START = "==================== Test output for //:session_store_test:"
RESULT = re.compile(r"ok {6}(fang_session_store::(?:[A-Za-z_][A-Za-z0-9_]*::)*[A-Za-z_][A-Za-z0-9_]*)")
NATIVE_FOUND = "INFO: Found 1 test target..."
NATIVE_TARGET = "Target //:session_store_test up-to-date:"
NATIVE_LAUNCHER = "  bazel-bin/session_store_test.sh"
NATIVE_ELAPSED = re.compile(r"INFO: Elapsed time: [0-9]+(?:\.[0-9]+)?s, Critical Path: [0-9]+(?:\.[0-9]+)?s")
NATIVE_BUILD = re.compile(r"INFO: Build completed successfully, [1-9][0-9]* total actions?")
NATIVE_PASSED = re.compile(r"//:session_store_test[ \t]+PASSED in [0-9]+(?:\.[0-9]+)?s")
NATIVE_EXECUTED = "Executed 1 out of 1 test: 1 test passes."
NATIVE_SIZE_WARNING = ("There were tests whose specified size is too big. Use the "
                       "--test_verbose_timeout_warnings command line option to see which ones these are.")
NATIVE_PROCESSES = re.compile(rf"INFO: [1-9][0-9]* process(?:es)?(?:: \d+ {RAN}(?:, \d+ {RAN})*)?\.")
NATIVE_PROGRESS = re.compile(r"\[([1-9][\d,]*) / ([1-9][\d,]*)\] 1 / 1 tests?; no actions running")

# LF is the only allowed record separator. The native runner's subprocess
# output is ASCII; accept horizontal tab only where an exact pattern allows
# it. Python splitlines also recognizes VT, FF, NEL and Unicode separators.
NATIVE_BAD_BYTES = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]")
PREFIX_TERMINAL = re.compile(
    r"^(?:INFO: (?:Build completed\b|Found \d+ (?:test )?targets?\.\.\.|Elapsed time:|\d+ process(?:es)?(?:[:.]|$))"
    r"|Target \S+ (?:up-to-date:|failed to build)|  bazel-bin/\S+"
    r"|//:\S+[ \t]+(?:PASSED|FAILED) in\b|Executed \d+ out of \d+ tests?:)")

def native_terminal(tail):
    # Only LF-separated complete lines are admitted. The completed 1/1
    # progress frame was observed immediately after Found, before Target.
    # Exact empty INFO/blank separators have finite bounds; no generic
    # INFO, extra results, arbitrary progress or malformed count is hidden.
    if not tail.endswith("\n") or NATIVE_BAD_BYTES.search(tail):
        raise AssertionError("native terminal record separator or final LF")
    canonical=[]
    found=False
    progress=empty_info=blank=0
    for line in tail.split("\n")[:-1]:
        if line=="":
            blank+=1
            if blank>8:
                raise AssertionError("excess native terminal blanks")
            continue
        if line=="INFO: ":
            empty_info+=1
            if not found or empty_info>4:
                raise AssertionError("misplaced or repeated empty native INFO")
            continue
        finished=NATIVE_PROGRESS.fullmatch(line)
        if finished:
            progress+=1
            number=finished[1]
            if (not found or canonical!=[NATIVE_FOUND] or progress>1 or number!=finished[2]
                    or not re.fullmatch(r"(?:[1-9][0-9]*|[1-9][0-9]{0,2}(?:,[0-9]{3})+)",number)):
                raise AssertionError("wrong completed native progress")
            continue
        if line==NATIVE_FOUND:
            if found:
                raise AssertionError("repeated native Found marker")
            found=True
        canonical.append(line)
    if (len(canonical)<8 or canonical[:3]!=[NATIVE_FOUND,NATIVE_TARGET,NATIVE_LAUNCHER]
            or not NATIVE_ELAPSED.fullmatch(canonical[3])):
        raise AssertionError("wrong native result envelope")
    body=canonical[4:]
    def built(rows):
        return len(rows)==2 and NATIVE_PROCESSES.fullmatch(rows[0]) and NATIVE_BUILD.fullmatch(rows[1])
    def told(rows):
        return (len(rows) in (2,3) and NATIVE_PASSED.fullmatch(rows[0]) and rows[1]==NATIVE_EXECUTED
                and (len(rows)==2 or rows[2]==NATIVE_SIZE_WARNING))
    if not (built(body[:2]) and told(body[2:]) or told(body[:-2]) and built(body[-2:])):
        raise AssertionError("wrong exact native terminal ordering")

# A diagnostic of the compiler: its message, the place, the line of the source there, and a mark below it. Notes follow,
# each indented, up to an empty line.
PLACE = re.compile(r" +--> (\S+?):(\d+):(\d+)")
BAR, EXCERPT, MARK = re.compile(r" +\|"), re.compile(r" *(\d+) \| ?(.*)"), re.compile(r" +\| \^")
NOTE = re.compile(r" {4,}\S.*")
ACTION = re.compile(
    r"ERROR: \S+/BUILD\.bazel:\d+:\d+: Checking the theorem of (//:fang_session_store(?:\.tests)?) failed: \(Exit 1\): rattle failed: "
    r"error executing RattleTheorem command \(from _library rule target \1\) .*")
OWNERS = ("//:fang_session_store", "//:fang_session_store.tests")
END = "ERROR: Build did NOT complete successfully"
FOOTER = re.compile(r"found (\d+) errors?")
HINT = "Use --sandbox_debug to see verbose messages from the sandbox and retain the sandbox build root for debugging"
# The compiler itself says when memory is short.
MEMORY = re.compile(r"antt: memory is short, so some of the \d+ jobs wait at times: \d+ MiB are left to take\. Under `ulimit -v` or "
                    r"`ulimit -d` each job's stack counts as 1 GiB")
# A line of Bazel's progress: how many actions and tests, then one action by the message of its kind and how it stands, or
# how many run.
TARGETS = r"\d+ targets?(?: and \d+ aspects?)?"
PROGRESS = re.compile(
    r"\[[\d,]+ / [\d,]+\] (?:\d+ / \d+ tests?; )?(?:no actions running|checking cached actions|\d+ actions?(?:, \d+)? running|(?:\[\w+\] )?"
    r"(?:Checking the [\w-]+ of|Running the [\w-]+ step of|Testing|RattlePublish|Action|BazelWorkspaceStatusAction|runfiles for|Checking the antt library|Copying|Creating symlink"
    r"|Creating (?:source manifest|runfiles tree)(?: for)?|Writing (?:file|script|repo mapping manifest for)|Executing genrule"
    r"|Symlink\w*|SolibSymlink) \S+(?: \[for tool\])?(?:; Downloading \S+(?:, [\d.]+ [KMG]?i?B(?: / [\d.]+ [KMG]?i?B)?)?)?"
    r"(?:; \d+s(?: [a-z]+(?:-[a-z]+)*(?:, [a-z]+(?:-[a-z]+)*)*)?)?(?: \.\.\. \(\d+ actions?(?:, \d+)? running\))?)")
# A word of trouble anywhere in a line that Bazel prints outside the output of an action or a test. Its count of actions
# that ran without a sandbox, "6 internal", is none.
BROKEN = re.compile(r"(?i)\b(?:fatal|errors?|fail(?:s|ed|ures?)?|panic(?:s|ked)?|thread '|crash(?:es|ed)?|killed|segmentation|"
                    r"traceback|stack overflow|out of memory|\w+error|signal \d+|sig[a-z]{3,4}|time(?:d )?out|terminated|abort\w*|internal (?:compiler )?error|dumped core)\b"
                    r"|^\s*found \d+ errors?|^\s*internal\b|overflowed its stack")
# Every kind of line that Bazel prints before a report or a trial and between the outputs of the actions. A line of any
# other kind refuses the run, and so does one with a word of trouble.
ORDINARY = re.compile(
    rf"\s*|{PROGRESS.pattern}|{MEMORY.pattern}|{PROCESSES}|Computing main repo mapping: (?:Fetching .*)?|Loading: (?:\d+ packages? loaded)?"
    rf"| {{4}}(?:currently loading: |Fetching ).*|Analyzing: (?:target \S+|\d+ targets) \(\d+ packages? loaded(?:, {TARGETS} configured)?\)"
    r"|Starting local Bazel server \([\d.]+\) and connecting to it\.\.\."
    rf"|INFO: (?:|Invocation ID: [\da-f-]{{36}}|Analyzed (?:target \S+|\d+ targets) \(\d+ packages? loaded, {TARGETS} configured\)\."
    r"|Found \d+ (?:test )?targets?\.\.\.|Elapsed time: [\d.]+s, Critical Path: [\d.]+s|Build completed successfully, \d+ total actions?"
    r"|From (?:Checking the [\w-]+ of|Running the [\w-]+ step of|Testing) \S+:)|Target \S+ up-to-date:|  bazel-bin/\S+")
# Two lines more in the summary of a build that proofs refused.
FAILED_BUILD = re.compile(r"Target //:fang_session_store failed to build|Use --verbose_failures to see the command lines of failed build steps\.")
# In a note of a diagnostic the compiler itself uses such words in these two phrases only.
PHRASES = re.compile(r"\bthe goal fails, where it asks for |\bIt did not look into ")
# Elsewhere in a note a word of trouble, of more kinds than above, refuses the run, and so does a note that starts as a
# message of its own. A part of a longer name is not such a word.
INNER = re.compile(r"(?i)(?<![\w.-])(?:fatal|\w*errors?|fail(?:s|ed|ures?|ing)?|panic\w*|crash\w*|killed|segfault|segmentation|traceback|overflow(?:ed)?"
                   r"|out of memory|\w*OutOfMemory\w*|signal|sig[a-z]{3,4}|time(?:d )?-?out|terminated|abort\w*|internal|dumped|\w*exception|unexpected"
                   r"|warning|did not|cannot|could not|unable)(?![\w.-]*\w)|(?:Error|Exception):|^\s*(?:info|debug|thread|rattle|antt|bazel|java)\b[^`]{0,3}[:']")

def unusual(lines):
    """The lines that Bazel does not print in a run without trouble."""
    return [line for line in lines if not ORDINARY.fullmatch(line) or BROKEN.search(line)]


def diagnostics(lines, whose, wrong, read):
    """The refusals that a theorem action or the quick trial prints: [(message, path, line)] and how many lines they
    take. No two are alike, each shows the line of the source at its place, and the compiler's count of them ends them."""
    def place_of(shown):
        """The place of a diagnostic, if these four lines are what the compiler prints there."""
        found = [pattern.fullmatch(line) for pattern, line in zip((PLACE, BAR, EXCERPT, MARK), shown)]
        if len(found) != 4 or not all(found):
            return None
        path, line = found[0][1], int(found[0][2])
        column = int(found[0][3])
        if line <= 0 or column != 1:
            return None
        try:
            source = read(path).splitlines()[line - 1]
        except (IndexError, KeyError, OSError):
            return None
        return (path, line, column) if found[2].groups() == (str(line), source) and column <= len(source) else None

    errors, number = [], 0
    while number < len(lines):
        line = lines[number]
        counted = FOOTER.fullmatch(line)
        if counted:
            if not errors or len(errors) != int(counted[1]) or len(set(errors)) != len(errors):
                raise wrong(f"{whose} reports {line}, with {len(errors)} at a place in a source")
            return errors, number + 1
        number += 1
        if line.startswith("error: "):
            place = place_of(lines[number:number + 4])
            if not place:
                raise wrong(f"{whose} reports an error without its place in a source: {line}")
            errors.append((line.removeprefix("error: "), *place))
            number += 4
            while number < len(lines) and NOTE.fullmatch(lines[number]) and not INNER.search(PHRASES.sub("", lines[number])):
                number += 1
            if number < len(lines) and lines[number].strip():
                raise wrong(f"unexpected output of {whose}: {lines[number]}")
        elif line.strip() and line != HINT and not MEMORY.fullmatch(line) and (not PROGRESS.fullmatch(line) or BROKEN.search(line)):
            raise wrong(f"unexpected output of {whose}: {line}")
    raise wrong("the output has no end")


def refusals(run, name, read):
    """The diagnostics of each theorem action in a build that proofs refused: {owner: [(message, path, line)]}.

    The output is read whole. Each of the two actions fails once, with exit
    code 1. Its diagnostics follow, no two alike, and then its count of them,
    which must be right. The build fails once, at the end. Any other error, a
    crash, or a diagnostic outside an action's own output refuses the run.
    `read` gives the text of a source as the build had it.
    """
    def wrong(what):
        return AssertionError(f"no targeted proof rejection for {name}: {what}")

    lines, found, number = run.stdout.splitlines(), {}, 0
    if run.returncode != 1:
        raise wrong(f"exit code {run.returncode}")
    while number < len(lines):
        line, number = lines[number], number + 1
        failed = ACTION.fullmatch(line)
        if failed and failed[1] not in found:
            found[failed[1]], taken = diagnostics(lines[number:], failed[1], wrong, read)
            number += taken
        elif line == END:
            if sorted(found) != sorted(OWNERS) or any(rest.strip() for rest in lines[number:]):
                raise wrong(f"both production and test theorem must reject it, and nothing after them: {sorted(found)}")
            return found
        elif line.startswith("INFO: Build completed successfully") or (not FAILED_BUILD.fullmatch(line) and unusual([line])):
            raise wrong(f"unattributed or repeated: {line}")
    raise wrong("the output has no end")



def require_native(run, names):
    if run.returncode != 0:
        raise AssertionError("native target status")
    text=run.stdout
    if NATIVE_BAD_BYTES.search(text) or not text.endswith("\n"):
        raise AssertionError("native unexpected control byte or missing final LF")
    reports=list(REPORT.finditer(text))
    if (len(reports)!=1 or len(re.findall(r"^"+re.escape(START)+r"$",text,re.MULTILINE))!=1
            or len(re.findall(r"^={80}$",text,re.MULTILINE))!=1):
        raise AssertionError("native exact report count")
    report=reports[0]
    prefix=text[:report.start()]
    if prefix and not prefix.endswith("\n"):
        raise AssertionError("native incomplete prefix record")
    prefix_lines=prefix.split("\n")[:-1] if prefix else []
    if unusual(prefix_lines) or any(PREFIX_TERMINAL.match(line) for line in prefix_lines):
        raise AssertionError("native unexpected prefix or premature terminal marker")
    native_terminal(text[report.end():])
    if not report[1].endswith("\n"):
        raise AssertionError("native incomplete test record")
    lines=report[1].split("\n")[:-1]
    if not lines or lines[-1]!=f"{len(names)} passed, 0 failed":
        raise AssertionError("native exact summary")
    actual=[]
    for line in lines[:-1]:
        m=RESULT.fullmatch(line)
        if not m:
            raise AssertionError("native unexpected test output")
        actual.append(m[1])
    if len(names)!=len(set(names)) or len(actual)!=len(names) or set(actual)!=set(names):
        raise AssertionError("native exact test names")
    return actual


def expected_declaration(source, function):
    decl = [(i, line) for i, line in enumerate(source.splitlines(), 1)
            if re.match(r"^pub\(super\) fn " + function + r"\b", line)]
    if len(decl) != 1:
        raise AssertionError("wrong proof declaration anchor")
    return decl[0]


def require_mutation(run, function, source):
    line, _ = expected_declaration(source, function)
    want = ("`policy-" + function + "` has goals that its tactic doesn't prove", "src/policy.rt", line)
    def read(path):
        if path != "src/policy.rt":
            raise KeyError(path)
        return source
    result = refusals(run, function, read)
    if set(result) != set(OWNERS) or any(len(errors) != 1 or errors[0][:3] != want
            or errors[0][3] != 1
            for errors in result.values()):
        raise AssertionError("wrong exact dual-owner goal")
    return {owner: {"goal": want[0], "path": want[1], "line": line, "column": result[owner][0][3], "footer": 1}
            for owner in sorted(result)}


def native_controls(run, names):
    from types import SimpleNamespace
    original=run.stdout
    require_native(run,names)
    found=list(re.finditer(r"^ok {6}fang_session_store::[^\n]+$",original,re.MULTILINE))
    if len(found)!=len(names):
        raise AssertionError("wrong actual native controls inventory")
    name,second=found[:2]
    summary=re.search(r"^"+str(len(names))+r" passed, 0 failed$",original,re.MULTILINE)
    terminal=re.search(r"^INFO: Build completed successfully, [1-9][0-9]* total actions?$",original,re.MULTILINE)
    passed=re.search(r"^//:session_store_test[ \t]+PASSED in [0-9]+(?:\.[0-9]+)?s$",original,re.MULTILINE)
    executed=re.search(r"^Executed 1 out of 1 test: 1 test passes\.$",original,re.MULTILINE)
    found_marker=re.search(r"^INFO: Found 1 test target\.\.\.$",original,re.MULTILINE)
    target_marker=re.search(r"^"+re.escape(NATIVE_TARGET)+r"$",original,re.MULTILINE)
    elapsed_marker=re.search(r"^"+NATIVE_ELAPSED.pattern+r"$",original,re.MULTILINE)
    process_marker=re.search(r"^"+NATIVE_PROCESSES.pattern+r"$",original,re.MULTILINE)
    report=REPORT.search(original)
    if None in (summary,terminal,passed,executed,found_marker,target_marker,elapsed_marker,process_marker,report):
        raise AssertionError("missing actual native log canary loci")
    def drop(line):
        end=line.end()+int(original[line.end():line.end()+1]=="\n")
        return original[:line.start()]+original[end:]
    def before(line,where):
        return original[:where.start()]+line+"\n"+original[where.start():]
    def after(line,where):
        return original[:where.end()]+"\n"+line+original[where.end():]
    first=min((passed,executed,terminal),key=lambda x:x.start())
    unknown="ok      fang_session_store::tests::unexpected_test"
    variants=[
        (drop(name).replace(summary.group(),str(len(names)-1)+" passed, 0 failed",1),0),
        (drop(name),0),
        (original.replace(name.group(),unknown,1),0),
        (original.replace(name.group(),second.group(),1),0),
        (before(name.group(),summary).replace(summary.group(),str(len(names)+1)+" passed, 0 failed",1),0),
        (before("[8 / 9] error: unrelated native diagnostic",summary),0),
        (before("[8 / 9] error: unrelated native diagnostic",terminal),0),
        (before("[8 / 9] found 2 errors",terminal),0),
        (before("[8 / 9] 1 passed, 0 failed",terminal),0),
        (before("[8 / 9] "+unknown,terminal),0),
        (drop(summary),0),
        (before(summary.group(),summary),0),
        (original.replace(summary.group(),str(len(names)-1)+" passed, 1 failed",1),0),
        (drop(passed),0),(drop(executed),0),(drop(terminal),0),
        (before(terminal.group(),terminal),0),
        (original+"\nINFO: trailing output",0),
        (original+"\nThere were tests whose specified size is too big. Unknown warning.",0),
        (original+"\nINFO: 1 process: 1 internal.",0),
        (original+"\n"+NATIVE_SIZE_WARNING+"\n"+NATIVE_SIZE_WARNING+"\n",0),
        (before("INFO: unrelated interleaved output",executed),0),
        (before("INFO: fatal: unrelated native failure",first),0),
        (before("INFO: error: unrelated native failure",first),0),
        (before("[8 / 9] INFO: FATAL: unrelated native failure",first),0),
        (before("ok      unrelated::other_test",first),0),
        (before("[8 / 9] ignored unrelated::other_test",first),0),
        (before("[8 / 9] FATAL: unrelated native failure",terminal),0),
        (before("thread 'main' panicked at synthetic control",terminal),0),
        (before("[8 / 9] thread 'main' panicked at synthetic control",terminal),0),
        (original,1),
        (after("INFO:",found_marker),0),
        (after("INFO:  ",found_marker),0),
        (after("[78 / 79] 1 / 1 tests; no actions running",found_marker),0),
        (after("[78 / 78] 1 / 1 tests; no actions running",first),0),
        (after("[78 / 78] 0 / 1 tests; no actions running",found_marker),0),
        (after("[78 / 78] 1 / 1 tests; no actions running\n[78 / 78] 1 / 1 tests; no actions running",found_marker),0),
        (original[:report.end()]+"="*80+"\n"+original[report.end():],0),
    ]
    # Each non-LF separator represents a formerly unrecognized record
    # delimiter in splitlines. Also require the final record and LF intact.
    at=found_marker.end()
    if original[at:at+1]!="\n":
        raise AssertionError("missing exact LF corruption anchor")
    for separator in ("\v","\f","\x85","\u2028","\u2029"):
        variants.append((original[:at]+separator+original[at+1:],0))
    variants.append((original.rstrip("\n"),0))
    # One removed byte could turn valid plural `actions` into valid
    # singular `action`. Remove two final bytes, invalid in either form.
    variants.append((original.rstrip("\n")[:-2]+"\n",0))
    # A coherent second terminal line before the runner report must not
    # be accepted as ordinary progress, even with one correct full tail.
    for marker in (terminal,found_marker,target_marker,passed,executed,elapsed_marker,process_marker):
        variants.append((before(marker.group(),report),0))
    variants.append((after("[78 / 78] 1 / 1 tests; no actions running",target_marker),0))
    if len(variants)!=len(set(variants)) or len(variants)!=53:
        raise AssertionError("duplicate or missing native corruption control")
    for changed,status in variants:
        if changed==original and status==0:
            raise AssertionError("native no-op control")
        try:
            require_native(SimpleNamespace(returncode=status,stdout=changed),names)
        except AssertionError:
            pass
        else:
            raise AssertionError("native corrupted log accepted")
    return len(variants)

def native_shape_controls(names):
    # Synthetic shape checks are not hosted native test results. They
    # exercise both observed terminal orders and permitted empty/finished
    # separators, then independently corrupt each exact shape.
    from types import SimpleNamespace
    header=[NATIVE_FOUND,NATIVE_TARGET,NATIVE_LAUNCHER,
            "INFO: Elapsed time: 0.950s, Critical Path: 0.1s"]
    finished="[78 / 78] 1 / 1 tests; no actions running"
    build="INFO: Build completed successfully, 78 total actions"
    processes="INFO: 78 processes: 2 internal, 76 disk cache hit."
    passed="//:session_store_test    PASSED in 0.1s"
    footer1=[header[0],finished,"INFO: ",*header[1:],processes,build,"INFO: ",passed,"",NATIVE_EXECUTED,NATIVE_SIZE_WARNING,"INFO: "]
    footer2=[*header,passed,"",NATIVE_EXECUTED,NATIVE_SIZE_WARNING,processes,build]
    count=0
    for tail in (footer1,footer2):
        def run(order):
            return SimpleNamespace(returncode=0,stdout="\n".join([START,*("ok      "+n for n in order),
                f"{len(names)} passed, 0 failed","="*80,*tail])+"\n")
        require_native(run(names),names)
        require_native(run(tuple(reversed(names))),names)
        count+=native_controls(run(names),names)
    if count!=106:
        raise AssertionError("wrong exact synthetic native terminal controls")
    return {"accepted_shapes":2,"equivalent_name_orders":2,"corrupt_shapes":count}

def mutation_controls(run, function, source):
    from types import SimpleNamespace
    text = run.stdout
    goal = "error: " + "`policy-" + function + "` has goals that its tactic doesn't prove"
    line, _ = expected_declaration(source, function)
    marker = "found 1 error"
    transforms = (
        text.replace(goal, "error: unrelated", 1),
        text.replace(goal, goal + "\nerror: unrelated", 1),
        text.replace(marker, "found 2 errors", 1),
        text.replace(marker, "found nope errors", 1),
        text.replace(marker, "[1 / 9] error: unrelated\n" + marker, 1),
        text.replace(marker, "[1 / 9] found 2 errors\n" + marker, 1),
        text.replace(marker, "INFO: fatal unrelated\n" + marker, 1),
        text.replace(marker, "found 0 errors\n" + marker, 1),
        text.replace("//:fang_session_store.tests failed:", "//:fang_session_store failed:", 1),
        text.replace("src/policy.rt:", "src/lib.rt:", 1),
        text.replace(f"src/policy.rt:{line}:1", f"src/policy.rt:{line}:2", 1),
        text.replace("| ^\n", "|  ^\n", 1),
        text + "INFO: fatal unrelated\n",
        text.replace(END, END + "\n" + END, 1),
    )
    for changed in transforms:
        if changed == text:
            raise AssertionError("mutation no-op log control")
        try:
            require_mutation(SimpleNamespace(returncode=1, stdout=changed), function, source)
        except AssertionError:
            pass
        else:
            raise AssertionError("corrupted dual-owner log accepted")
    return len(transforms)
