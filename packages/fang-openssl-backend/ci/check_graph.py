"""Check a configured Bazel label inventory before linking a first-party image.
This constrains the supported graph, not arbitrary prelinked native extensions.
"""
import argparse
import re
import sys

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("mode", choices=["isolated", "system", "none"])
parser.add_argument("labels", help="cquery label inventory (one label per line)")
parser.add_argument("--provider-root", action="store_true", help="Provider module itself is the current root")
args = parser.parse_args()
seen = set()
with open(args.labels, encoding="utf-8") as labels:
    for label in labels:
        label = label.strip()
        match = re.fullmatch(r"(@{1,2}fang_openssl_backend(?:[+~][^/]*)?|@@|)//:(isolated_backend|system_backend)", label)
        if match and (match.group(1) not in ("", "@@") or args.provider_root):
            # Preserve canonical repository identity as well as implementation.
            seen.add((match.group(1), match.group(2).removesuffix("_backend")))
expected = 0 if args.mode == "none" else 1
if len(seen) != expected or any(mode != args.mode for _, mode in seen):
    print(f"Fang provider graph rejected: expected {args.mode}; found {sorted(seen)}", file=sys.stderr)
    raise SystemExit(1)
print(f"Fang configured provider graph: {args.mode}")
