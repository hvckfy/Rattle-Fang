"""Mutation checks for HTTP/2 session and listener proofs, run on the pinned Linux job.

Every mutation is applied to an isolated copy. The declarations under test stay
unchanged. Both production and test builds must reject the named theorem, and a
failure from another theorem, a compiler error or an incomplete run is fatal.
"""

from pathlib import Path
import importlib.util
import io
import tarfile
import subprocess
import tempfile

spec = importlib.util.spec_from_file_location("close", Path(__file__).with_name("check_http2_close.py"))
proof = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proof)
spec = importlib.util.spec_from_file_location("readiness", Path(__file__).parent / "readiness_identity/check_proofs.py")
native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)
INPUTS, ROOT = proof.INPUTS, proof.ROOT
build, replace_one, require_rejection = proof.build, proof.replace_one, proof.require_rejection

SESSION = "src/http2_session/transitions.rt"
CURSOR = "src/http2_session/transport_cursor.rt"
QUEUE = "src/http2_server/accounting.rt"
SLOT = "src/http2_server/slot_identity.rt"
CASES = (
    (SESSION, "belongs", "current.generation == report.generation", "current.generation >= report.generation"),
    (SESSION, "vacant", "used < STREAM_LIMIT && !present", "used < STREAM_LIMIT || !present"),
    (SESSION, "start", "now < deadline && valid && !stopping", "now <= deadline && valid && !stopping"),
    (SESSION, "publish", "TaskGate::Started => now < deadline", "TaskGate::Started => now <= deadline"),
    (SESSION, "permitted", "Some(next) => next == id", "Some(next) => next >= id"),
    (SESSION, "finish_fragment", "if last { *lock = None; }", "if !last { *lock = None; }"),
    (SESSION, "advance", "Some(*offset == size)", "Some(*offset <= size)"),
    (SESSION, "advance", "*offset += count;", "*offset += count - 1;"),
    (CURSOR, "completed", "total != 0 && offset == total", "total != 0 && offset <= total"),
    (QUEUE, "release", "*outstanding -= count;", "*outstanding -= count / 2;"),
    (QUEUE, "executing", "running > limit - WAITING", "running >= limit - WAITING"),
    (QUEUE, "can_dequeue", "running < limit - WAITING", "running <= limit - WAITING"),
    (QUEUE, "take_write_turn", "*available = false;", "*available = true;"),
    (QUEUE, "room", "outstanding < limit && limit", "outstanding <= limit && limit"),
    (SLOT, "same_generation", "current <= reported", "current >= reported"),
)


def main():
    with tempfile.TemporaryDirectory(prefix="fang-http2-session-") as directory:
        work = Path(directory)
        snapshot = subprocess.check_output(["git", "archive", "HEAD", "--", *INPUTS],
                                           cwd=ROOT, timeout=60)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        sources = (SESSION, QUEUE, SLOT, "src/http2_server.rt", "src/http2_session.rt",
                   "src/http2_server/transport.rt", CURSOR)
        native.FANG_SOURCE_PATHS = tuple(dict.fromkeys((*native.FANG_SOURCE_PATHS, *sources)))

        def positive():
            if build(work).returncode:
                raise AssertionError("positive session control did not prove")
            evidence = {}
            if native.test(work, evidence).returncode or not evidence.get("native_roster"):
                raise AssertionError("positive session control failed the native inventory")

        try:
            positive()
            control = work / SESSION
            text = control.read_text(encoding="utf-8")
            control.write_text(replace_one(text, "current.slot == report.slot",
                                           "report.slot == current.slot", SESSION), encoding="utf-8")
            positive()
            control.write_text(text, encoding="utf-8")
            for path, method, before, after in CASES:
                target = work / path
                original = target.read_text(encoding="utf-8")
                target.write_text(replace_one(original, before, after, path), encoding="utf-8")
                goal = "-".join((*Path(path).with_suffix("").parts[1:], method))
                error = f"`{goal}` has goals that its tactic doesn't prove"
                print(f"{goal}: {before} -> {after}", flush=True)
                require_rejection(build(work, negative=True), goal,
                                  lambda message, location, line: message == error and location == path)
                target.write_text(original, encoding="utf-8")
            positive()
            print(f"Rejected {len(CASES)} planted defects in both theorem targets", flush=True)
        finally:
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    main()
