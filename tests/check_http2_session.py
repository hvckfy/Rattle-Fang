"""Mutation checks for HTTP/2 session and listener proofs, run on the pinned Linux job.

Every mutation is applied to an isolated copy. The declarations under test stay
unchanged. Both production and test builds must reject the named theorem, and a
failure from another theorem, a compiler error or an incomplete run is fatal.
"""

from pathlib import Path
import shutil
import subprocess
import tempfile

from check_http2_close import INPUTS, ROOT, build, replace_one, require_rejection

SESSION = "src/http2_session/transitions.rt"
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
    (QUEUE, "release", "*outstanding -= count;", "*outstanding -= count / 2;"),
    (QUEUE, "room", "outstanding < limit && limit", "outstanding <= limit && limit"),
    (SLOT, "same_generation", "current <= reported", "current >= reported"),
)


def main():
    with tempfile.TemporaryDirectory(prefix="fang-http2-session-") as directory:
        work = Path(directory)
        for name in INPUTS:
            source = ROOT / name
            if source.is_dir():
                shutil.copytree(source, work / name)
            else:
                shutil.copyfile(source, work / name)
        try:
            control = work / SESSION
            text = control.read_text(encoding="utf-8")
            control.write_text(replace_one(text, "current.slot == report.slot",
                                           "report.slot == current.slot", SESSION), encoding="utf-8")
            if build(work).returncode:
                raise AssertionError("equivalent identity comparison did not prove")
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
            if build(work).returncode:
                raise AssertionError("restored HTTP/2 sources did not prove")
            print(f"Rejected {len(CASES)} planted defects in both theorem targets", flush=True)
        finally:
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    main()
