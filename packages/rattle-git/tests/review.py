"""Disposable Linux review fixtures for the public rattle-git consumer."""

from contextlib import contextmanager
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from repositories import ENV, git, repository


def raw(repo, *args, data=b"", env=ENV):
    return subprocess.run(
        ["git", "-C", repo, *args], input=data, env=env, check=True,
        capture_output=True, timeout=30,
    ).stdout


def branch(repo, name, oid):
    git(repo, "update-ref", f"refs/heads/{name}", oid)


def ref(repo, name="main"):
    return git(repo, "rev-parse", f"refs/heads/{name}")


def tree(repo, files):
    rows = bytearray()
    for path, content in files.items():
        if isinstance(content, str):
            mode, kind, oid = "040000", "tree", content
        else:
            mode = "100755" if path == "tool" else "100644"
            kind = "blob"
            oid = git(repo, "hash-object", "-w", "--stdin", data=content)
        rows.extend(f"{mode} {kind} {oid}\t{path}\0".encode())
    return git(repo, "mktree", "-z", data=rows)


def commit(repo, files, message, *parents, env=ENV):
    ancestry = [item for parent in parents for item in ("-p", parent)]
    return raw(repo, "commit-tree", tree(repo, files), *ancestry,
               data=message, env=env).strip().decode("ascii")


def run(binary, repo, mode, *args):
    return subprocess.check_output(
        [binary, mode, repo, *args], timeout=60, env=ENV,
    )


@contextmanager
def writer(binary, repo, mode, *args):
    child = subprocess.Popen(
        [binary, mode, repo, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=ENV,
    )
    try:
        yield child
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=10)
        child.stdin.close()
        child.stdout.close()


def ready(child):
    if not select.select([child.stdout], [], [], 20)[0]:
        raise TimeoutError("preparation did not complete")
    marker, oid = child.stdout.readline().strip().split()
    assert marker == b"ready"
    return oid.decode("ascii")


def finish(child, reply=None):
    output, _ = child.communicate(input=reply, timeout=30)
    assert child.returncode == 0
    return output.strip().decode("ascii")


def await_update(child):
    # The target lock is held by the test. Wait for update-ref so a
    # concurrent ref move cannot be caught solely by an earlier preflight.
    deadline = time.monotonic() + 15
    children = Path(f"/proc/{child.pid}/task/{child.pid}/children")
    while time.monotonic() < deadline and child.poll() is None:
        for pid in children.read_text().split():
            try:
                args = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
            except FileNotFoundError:
                continue
            if b"update-ref" in args:
                return
        time.sleep(0.002)
    raise AssertionError("did not observe the Git ref transaction")


@contextmanager
def held(repo, name):
    lock = repo / f"refs/heads/{name}.lock"
    with lock.open("xb") as file:
        file.write(b"owned by fixture")
    try:
        yield
    finally:
        assert lock.read_bytes() == b"owned by fixture"
        lock.unlink()


@contextmanager
def concurrent(repo, name, old, new=None):
    # Prepare a real, independent Git transaction on the *guard*, retaining
    # its original value for readers until our consumer reaches update-ref.
    full = f"refs/heads/{name}"
    change = f"delete {full} {old}" if new is None else f"update {full} {new} {old}"
    with subprocess.Popen(["git", "-C", repo, "update-ref", "--stdin"], env=ENV,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as other:
        try:
            other.stdin.write(f"start\n{change}\nprepare\n".encode("ascii"))
            other.stdin.flush()
            deadline = time.monotonic() + 10
            while not (repo / f"{full}.lock").exists():
                if time.monotonic() > deadline or other.poll() is not None:
                    raise TimeoutError("independent writer did not lock its ref")
                time.sleep(0.005)
            yield other
        finally:
            if other.poll() is None:
                other.kill()


def inspection(binary, repo):
    assert run(binary, repo, "unborn") == b""
    executable = b"#!/bin/sh\nexit 0\n"
    first = commit(repo, {"tool": executable, "note": b"one\n"}, b"First commit\n")
    folder = tree(repo, {"tool": executable})
    tip = commit(repo, {
        "bin": folder, "note": b"one\n[X].* literal\n",
        "tab\tline\nname": b"[x].* literal\n", "binary": b"\x00[x].*\n",
        "pattern.txt": b"xShouldNotMatch\n",
    }, b"Second commit\n\nBody on\nmore than one line\n", first)
    orphan = commit(repo, {}, b"Unpublished\n")
    branch(repo, "main", tip)
    branch(repo, "hidden", orphan)
    git(repo, "tag", "-a", "file", "-m", "File", tip + ":note")
    git(repo, "tag", "-a", "release", "-m", "Release", tip)
    git(repo, "tag", "light", first)
    git(repo, "tag", "light-tree", tip + "^{tree}")
    git(repo, "tag", "prefix/child", first)
    git(repo, "tag", "-a", "nested", "-m", "Nested", "refs/tags/release")
    git(repo, "tag", "-a", "nested-file", "-m", "Nested blob", "refs/tags/file")
    raw_tag = git(repo, "rev-parse", "refs/tags/release")
    git(repo, "pack-refs", "--all", "--prune")
    git(repo, "symbolic-ref", "refs/tags/alias", "refs/tags/release")
    git(repo, "replace", tip, first)
    assert run(binary, repo, "inspect", first, tip, raw_tag, orphan) == b""
    git(repo, "symbolic-ref", "--delete", "refs/tags/alias")
    wrong = tip[:40] if len(tip) == 64 else tip + "f" * 24
    with writer(binary, repo, "reuse", tip, tip.upper(), raw_tag, wrong) as child:
        assert ready(child) == tip
        branch(repo, "main", first)
        assert finish(child, b"y") == ""
        assert ref(repo) == first
        branch(repo, "main", tip)
    git(repo, "replace", "-d", tip)
    git(repo, "update-ref", "--no-deref", "HEAD", tip)
    assert run(binary, repo, "detached") == b""
    git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    assert run(binary, repo, "patch", first) == raw(
        repo, "diff-tree", "--root", "--no-commit-id", "-p", "--no-renames", first, "--",
    )
    with writer(binary, repo, "create", first) as child:
        assert ready(child) == raw_tag
        git(repo, "tag", "-f", "-a", "release", "-m", "Reissued", tip)
        assert git(repo, "rev-parse", "refs/tags/release") != raw_tag
        assert git(repo, "rev-parse", "release^{}") == tip
        assert finish(child, b"y") == "stale"
        assert "created" not in git(repo, "branch", "--list")
    return first, tip


def edits(binary, repo, first, tip):
    with writer(binary, repo, "edit", tip, "main", "") as child:
        abandoned = ready(child)
        assert ref(repo) == tip
        assert git(repo, "rev-parse", abandoned + "^") == tip
        assert finish(child, b"n") == ""
        assert ref(repo) == tip
    with writer(binary, repo, "edit", tip, "topic", "") as child:
        new = ready(child)
        assert finish(child, b"y") == new
        assert ref(repo, "topic") == new and ref(repo) == tip
        moved = git(repo, "ls-tree", new, "moved/item")
        assert moved == f"100755 blob {git(repo, 'rev-parse', tip + ':bin/tool')}\tmoved/item"
        assert git(repo, "ls-tree", new, "bin") == ""
    with writer(binary, repo, "edit", tip, "topic", "occupied") as child:
        ready(child)
        assert finish(child, b"y") == "stale"
        assert ref(repo, "topic") == new
    with writer(binary, repo, "edit", tip, "new", "") as child:
        ready(child)
        branch(repo, "main", first)
        assert finish(child, b"y") == "stale"
        assert git(repo, "branch", "--list", "new") == ""
        assert ref(repo) == first
        branch(repo, "main", tip)
    with writer(binary, repo, "edit", tip, "main", "A") as a, \
            writer(binary, repo, "edit", tip, "main", "B") as b:
        ids = [ready(a), ready(b)]
        for child in (a, b):
            child.stdin.write(b"y")
            child.stdin.flush()
        outcomes = [finish(a), finish(b)]
        assert outcomes.count("stale") == 1
        winner = 1 - outcomes.index("stale")
        assert ref(repo) == outcomes[winner] == ids[winner]
        assert git(repo, "show", "main:moved/item") == ("A", "B")[winner]
        assert git(repo, "ls-tree", "main", "moved/item").startswith("100755 ")
        branch(repo, "main", tip)
    assert run(binary, repo, "cancel", tip) == b"cancelled\n"
    assert run(binary, repo, "deadline", tip) == b"timeout\n"
    with held(repo, "main"):
        assert run(binary, repo, "uncertain", tip) == b"uncertain\n"
    assert ref(repo) == tip


def deletes(binary, repo, first, tip):
    branch(repo, "candidate", tip)
    branch(repo, "survivor", first)
    with concurrent(repo, "survivor", first) as other:
        with writer(binary, repo, "delete", "candidate", tip, "survivor", first) as child:
            await_update(child)
            assert finish(other, b"commit\n") == "start: ok\nprepare: ok\ncommit: ok"
            assert finish(child) == "stale"
    assert ref(repo, "candidate") == tip
    assert run(binary, repo, "delete", "candidate", tip, "main", tip) == b"deleted\n"
    assert git(repo, "branch", "--list", "candidate") == ""


def metadata(repo, oid):
    headers, body = raw(repo, "cat-file", "commit", oid).split(b"\n\n", 1)
    author, = [line for line in headers.splitlines() if line.startswith(b"author ")]
    return author, body


def merges(binary, repo):
    root = commit(repo, {"file": b"one\n"}, b"Initial\n")
    base = commit(repo, {"file": b"one\n", "side": b"keep\n"}, b"Diverged\n", root)
    empty = commit(repo, {"file": b"one\n"}, b"Empty\n", root)
    conflict = commit(repo, {"file": b"other\n"}, b"Conflict\n", root)
    chain = [root]
    for n in range(1, 34):
        env = dict(ENV, GIT_AUTHOR_NAME=f"Author {n}", GIT_AUTHOR_EMAIL=f"author{n}@example.invalid",
                   GIT_AUTHOR_DATE=f"{1700000000 + n} -0730")
        # Preserve an intermediate empty change and an unterminated body.
        payload = f"line {n if n != 16 else 15}\n".encode()
        message = f"Step {n}\n\nBody {n}".encode() + (b"\n\n" if n % 2 else b"")
        chain.append(commit(repo, {"file": payload}, message, chain[-1], env=env))

    def merge(target, source, method, expected=None):
        branch(repo, "main", target)
        branch(repo, "topic", source)
        outcome = run(binary, repo, "merge", target, source, method).strip().decode("ascii")
        assert ref(repo, "topic") == source
        if expected is not None:
            assert outcome == expected and ref(repo) == target, (outcome, method)
        else:
            assert ref(repo) == outcome and outcome != target
        return outcome

    for method in ("ff", "merge", "squash", "32"):
        merge(root, empty, method, "conflict")
        merge(root, root, method, "conflict")
        merge(conflict, chain[1], method, "conflict")
    merge(base, chain[1], "0", "invalid")
    merge(base, chain[1], "33", "limit")
    merge(base, chain[2], "1", "limit")
    merge(base, chain[32], "31", "limit")
    merge(base, chain[33], "32", "limit")
    merge(root, chain[33], "32", "limit")
    assert merge(root, chain[2], "2") == chain[2]
    merge(base, chain[1], "1")
    merged = merge(base, chain[2], "merge")
    assert run(binary, repo, "patch", merged) == raw(repo, "diff", "--no-renames", base, merged, "--")
    merge(root, merged, "32", "invalid")
    squash = merge(base, chain[32], "squash")
    assert git(repo, "show", "-s", "--format=%P", squash) == base
    assert metadata(repo, squash)[1] == b"Reviewed change\n\nDetails\n"
    replay = merge(base, chain[32], "32")
    assert git(repo, "rev-parse", squash + "^{tree}") == git(repo, "rev-parse", replay + "^{tree}")
    assert git(repo, "show", replay + ":file") == "line 32"
    assert git(repo, "show", replay + ":side") == "keep"
    rewritten = git(repo, "rev-list", "--reverse", f"{base}..{replay}").splitlines()
    assert len(rewritten) == 32
    prior = base
    for before, after in zip(chain[1:33], rewritten, strict=True):
        assert git(repo, "show", "-s", "--format=%P", after) == prior
        assert git(repo, "show", "-s", "--format=%cn", after) == "Reviewer"
        assert metadata(repo, before) == metadata(repo, after)
        prior = after
    for method in ("squash", "32"):
        branch(repo, "main", base)
        branch(repo, "topic", chain[2])
        assert run(binary, repo, "merge", root, chain[2], method) == b"stale\n"
        assert run(binary, repo, "merge", base, chain[1], method) == b"stale\n"
        with concurrent(repo, "topic", chain[2], chain[3]) as other:
            with writer(binary, repo, "merge", base, chain[2], method) as child:
                await_update(child)
                assert finish(other, b"commit\n") == "start: ok\nprepare: ok\ncommit: ok"
                assert finish(child) == "stale"
        assert ref(repo) == base and ref(repo, "topic") == chain[3]


def main(binary):
    if not __debug__:
        raise RuntimeError("fixture assertions must stay enabled")
    with tempfile.TemporaryDirectory() as folder:
        for algorithm in ("sha1", "sha256"):
            repo = repository(Path(folder).resolve(), algorithm)
            git(repo, "config", "core.filesRefLockTimeout", "8000")
            first, tip = inspection(binary, repo)
            edits(binary, repo, first, tip)
            deletes(binary, repo, first, tip)
            merges(binary, repo)
            assert not (repo / "index").exists()
            assert not list(repo.rglob("*.lock"))
            git(repo, "fsck", "--strict", "--no-dangling")
            print(f"review fixtures passed for {algorithm}")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
