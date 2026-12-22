"""Exercise the source package script with module versions and release tags in a temporary Git repository."""

import hashlib
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path


script = Path(__file__).with_name("package-source.sh").resolve()
failures = []

MULTI_LINE = 'module(\n    name = "fang",\n    version = "{}",\n)\n\nbazel_dep(name = "rattle")\n'
ACCEPTED = [
    # (MODULE.bazel, tag, expected version)
    (MULTI_LINE.format("0.1.0"), None, "0.1.0"),
    (MULTI_LINE.format("0.1.0"), "v0.1.0", "0.1.0"),
    (MULTI_LINE.format("0.1.1"), "v0.1.1", "0.1.1"),
    (MULTI_LINE.format("10.0.20"), "v10.0.20", "10.0.20"),
    ('module(name = "fang", version = "1.2.3")\n', "v1.2.3", "1.2.3"),
    ('# module(name = "old", version = "9.9.9")\nmodule(version = "0.2.0", name = "fang")\n'
     'bazel_dep(name = "rattle", version = "7.0.0")\nlocal_path_override(module_name = "x", path = ".")\n',
     None, "0.2.0"),
]
REJECTED = [
    # (MODULE.bazel, tag, expected diagnostic)
    ('module(name = "fang")\n\nbazel_dep(name = "rattle")\n', None, "exactly one version, not 0"),
    ('module(name = "fang")\n\nbazel_dep(name = "rattle", version = "0.1.0")\n', "v0.1.0", "exactly one version, not 0"),
    ('bazel_dep(name = "rattle")\n', None, "exactly one module() call, not 0"),
    (MULTI_LINE.format("0.1.0") + 'module(name = "other", version = "0.1.0")\n', None, "exactly one module() call, not 2"),
    ('module(name = "fang", version = "0.1.0", version = "0.1.0")\n', None, "exactly one version, not 2"),
    ('module(name = "fang", version = VERSION)\n', None, "must be a string literal"),
    ('module(name = "fang", version = "0.1" + ".0")\n', None, "must be a string literal"),
    ('module(name = "fang", version = "0.1.0"\n', None, "is malformed"),
    (MULTI_LINE.format("0.1"), None, "not a canonical X.Y.Z"),
    (MULTI_LINE.format("01.0.0"), None, "not a canonical X.Y.Z"),
    (MULTI_LINE.format("0.1.0-rc1"), None, "not a canonical X.Y.Z"),
    (MULTI_LINE.format("v0.1.0"), None, "not a canonical X.Y.Z"),
    (MULTI_LINE.format(" 0.1.0"), None, "not a canonical X.Y.Z"),
    (MULTI_LINE.format(""), None, "not a canonical X.Y.Z"),
    (MULTI_LINE.format("0.1.0"), "v0.1.1", "does not name version 0.1.0"),
    (MULTI_LINE.format("0.1.0"), "0.1.0", "does not name version 0.1.0"),
    (MULTI_LINE.format("0.1.0"), "v0.1.0.0", "does not name version 0.1.0"),
    (MULTI_LINE.format("0.1.0"), "v00.1.0", "does not name version 0.1.0"),
]


def git(root, *arguments):
    subprocess.run(["git", "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid", *arguments],
                   cwd=root, check=True, capture_output=True)


def package(root, module, tag, output):
    (root / "MODULE.bazel").write_text(module, encoding="utf-8")
    git(root, "add", "MODULE.bazel")
    git(root, "commit", "-q", "--allow-empty", "-m", "fixture")
    return subprocess.run(["bash", str(script), "HEAD", str(output), *([tag] if tag else [])],
                          cwd=root, capture_output=True, text=True)


with tempfile.TemporaryDirectory() as directory:
    base = Path(directory)
    root = base / "repo"
    root.mkdir()
    git(root, "init", "-q")
    (root / "README.md").write_text("fixture\n", encoding="utf-8")
    git(root, "add", "README.md")
    for index, (module, tag, version) in enumerate(ACCEPTED):
        output = base / f"accepted-{index}"
        result = package(root, module, tag, output)
        archive = output / f"fang-v{version}.tar.gz"
        if result.returncode != 0 or not archive.is_file():
            failures.append(f"accepted case {index} failed: {result.stderr.strip()}")
            continue
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        if (output / "SHA256SUMS").read_text() != f"{digest}  {archive.name}\n":
            failures.append(f"accepted case {index}: SHA256SUMS does not name the archive")
        with tarfile.open(archive) as members:
            names = members.getnames()
        if not names or any(name.split("/")[0] != f"fang-v{version}" for name in names):
            failures.append(f"accepted case {index}: entries outside fang-v{version}/")
        again = base / f"accepted-{index}-again"
        subprocess.run(["bash", str(script), "HEAD", str(again), *([tag] if tag else [])], cwd=root, check=True)
        if (again / archive.name).read_bytes() != archive.read_bytes():
            failures.append(f"accepted case {index}: the archive is not reproducible")
    for index, (module, tag, diagnostic) in enumerate(REJECTED):
        output = base / f"rejected-{index}"
        result = package(root, module, tag, output)
        if result.returncode == 0 or diagnostic not in result.stderr:
            failures.append(f"rejected case {index} gave {result.returncode}: {result.stderr.strip()!r}")
        if output.exists():
            failures.append(f"rejected case {index} created its output directory")

for failure in failures:
    print(f"FAIL {failure}")
print(f"{len(ACCEPTED)} accepted and {len(REJECTED)} rejected cases, {len(failures)} failures")
sys.exit(1 if failures else 0)
