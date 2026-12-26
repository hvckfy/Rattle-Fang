"""Prove that the trusted proxy contracts reject wrong decisions.

Hosted CI only. Each planted mistake goes into a copy of the committed policy
and through the proof-enabled build, where the theorem of the library and the
theorem of the library with its tests must both refuse the changed function.
An equivalent policy and the unchanged one must prove.
"""
import importlib.util
import io
from pathlib import Path
import subprocess
import tarfile
import tempfile


ROOT = Path(__file__).resolve().parents[1]
POLICY = "src/trusted_proxies/policy.rt"
MODULE = "trusted_proxies-policy"

# `python3 -I` leaves this directory out of the path, so load the shared build helpers by file.
_spec = importlib.util.spec_from_file_location("head_lines_proofs", ROOT / "tests/check_head_lines_proofs.py")
shared = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(shared)

DEFECTS = (
    ("impl-Network-new", "% (1u32 << (32 - prefix)) == 0", "% (1u32 << (32 - prefix)) <= 1", "last IPv4 host bit accepted"),
    ("impl-Network-new", "ip.to_ipv4_mapped().is_none() && ", "", "mapped network accepted"),
    ("impl-Network-contains", ">> (32 - self.prefix) == 0", ">> (32 - self.prefix) <= 1",
     "last IPv4 prefix bit ignored"),
    ("impl-Network-contains", ">> (128 - self.prefix) == 0", ">> (128 - self.prefix) <= 1",
     "last IPv6 prefix bit ignored"),
    ("impl-Networks-push", "self.entries.len() >= NETWORK_LIMIT", "self.entries.len() > NETWORK_LIMIT",
     "one network too many"),
    ("impl-Networks-contains", "if network.contains(address) { return true; }", "return network.contains(address);",
     "only the first network counts"),
    ("impl-Networks-client_ip", "while self.contains(nearest)", "while !self.contains(nearest)",
     "walk past an untrusted address"),
    ("impl-Networks-client_ip", "address(trim_ows(hop))?.to_canonical()", "address(trim_ows(hop))?",
     "mapped hop kept as IPv6"),
    ("impl-Hops-a-next", "&text[..start - 1]", "&text[..start]", "comma left before the taken hop"),
    ("last_entry", "text[start - 1] != b','", "text[start - 1] != b';'", "another separator"),
)

EQUIVALENT = ("self.entries.len() >= NETWORK_LIMIT", "NETWORK_LIMIT <= self.entries.len()")


def contract_of(function):
    message = f"`{MODULE}-{function}` has goals that its tactic doesn't prove"
    return lambda found, path, line: found == message and path == POLICY


def main():
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *shared.INPUTS], cwd=ROOT, timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="fang-trusted-proxy-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        policy = work / POLICY
        original = policy.read_bytes().decode("utf-8")

        def plant(old, new):
            policy.write_bytes(shared.replace_one(original, old, new, POLICY).encode("utf-8"))

        try:
            plant(*EQUIVALENT)
            if shared.build(work).returncode != 0:
                raise AssertionError("equivalent policy did not prove")
            print("equivalent policy accepted", flush=True)

            for function, old, new, description in DEFECTS:
                plant(old, new)
                print(f"{function} ({description}): {old!r} -> {new!r}", flush=True)
                shared.require_rejection(shared.build(work, negative=True), function, contract_of(function))
                print(f"both production and test theorem reject {function}: {description}", flush=True)

            policy.write_bytes(original.encode("utf-8"))
            if shared.build(work).returncode != 0:
                raise AssertionError("restored original policy did not prove")
            print(f"restored original policy accepted; rejected {len(DEFECTS)} defects", flush=True)
        finally:
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    main()
