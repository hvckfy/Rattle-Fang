#!/usr/bin/env bash
# Deterministic regression of the same collector used by the real consumer.
set -euo pipefail
umask 077
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
collector="$root/collect-link-map.sh"
fixture=$(mktemp -d)
trap 'rm -rf -- "$fixture"' EXIT
sandbox="$fixture/sandbox"
live="$sandbox/processwrapper-sandbox/1/execroot/fang/space path"
mkdir -p "$sandbox/_moved_trash_dir/161" "$live"
printf 'stale\n' > "$sandbox/_moved_trash_dir/161/fang-combined-link.map"

expect_rejected() {
    if bash "$collector" "$1" "$fixture/rejected.map"; then
        printf 'Unexpected map acceptance: %s\n' "$2" >&2
        exit 1
    fi
    test ! -e "$fixture/rejected.map"
}

# A discarded map does not substitute for a missing live one.
expect_rejected "$sandbox" "trash only"
printf 'live\n' > "$live/fang-combined-link.map"
bash "$collector" "$sandbox" "$fixture/accepted.map"
cmp "$live/fang-combined-link.map" "$fixture/accepted.map"

# Prune only the exact root-level trash subtree, not similarly named paths.
mkdir "$sandbox/_moved_trash_dir_other"
printf 'duplicate\n' > "$sandbox/_moved_trash_dir_other/fang-combined-link.map"
expect_rejected "$sandbox" "duplicate live maps"
rm -- "$sandbox/_moved_trash_dir_other/fang-combined-link.map"
expect_rejected "$fixture/missing-sandbox" "missing sandbox"

# Simulate a traversal that yields a valid candidate but later fails. The
# produced path must not be trusted if the traversal did not finish cleanly.
mkdir "$fixture/bin"
cat > "$fixture/bin/find" <<'FIND'
#!/usr/bin/env bash
printf '%s\0' './processwrapper-sandbox/1/execroot/fang/space path/fang-combined-link.map'
exit 1
FIND
chmod 700 "$fixture/bin/find"
if PATH="$fixture/bin:$PATH" bash "$collector" "$sandbox" "$fixture/rejected.map"; then
    echo 'Unexpected map acceptance after failed traversal' >&2
    exit 1
fi
test ! -e "$fixture/rejected.map"
printf '%s\n' 'Linker-map collection regression passed'
