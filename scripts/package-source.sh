#!/usr/bin/env bash
set -euo pipefail

# Usage: package-source.sh COMMIT DESTINATION [TAG]
# The version is the one that the single module() call of MODULE.bazel declares at the commit,
# as a canonical X.Y.Z. A release TAG must be v followed by that version.

fail() { echo "$1" >&2; exit 1; }
canonical='^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$'
call='(^|[^[:alnum:]_.])module[[:space:]]*\(([^)]*)\)'
key='(^|[[:space:](,])version[[:space:]]*='
value='(^|[[:space:](,])version[[:space:]]*=[[:space:]]*"([^"]*)"[[:space:]]*(,|$)'

# Archive a commit, not a tree: Git uses the commit time for tar entries.
commit=$(git rev-parse --verify "${1:?expected commit}^{commit}")
destination=${2:?expected new output directory}
tag=${3:-}
# Comments removed and lines joined; Fang's MODULE.bazel has no # inside strings.
module=$(git show "$commit:MODULE.bazel" | sed 's/#.*$//' | tr '\n' ' ')
calls=$({ grep -oE '(^|[^[:alnum:]_.])module[[:space:]]*\(' <<< "$module" || true; } | wc -l)
[[ $calls == 1 ]] || fail "MODULE.bazel must contain exactly one module() call, not $calls."
[[ $module =~ $call ]] || fail "The module() call of MODULE.bazel is malformed."
arguments=${BASH_REMATCH[2]}
keys=$({ grep -oE "$key" <<< "$arguments" || true; } | wc -l)
[[ $keys == 1 ]] || fail "The module() call must declare exactly one version, not $keys."
[[ $arguments =~ $value ]] ||
  fail "The module() version must be a string literal."
version=${BASH_REMATCH[2]}
[[ $version =~ $canonical ]] || fail "Version $version of MODULE.bazel is not a canonical X.Y.Z."
if [[ -n $tag && $tag != "v$version" ]]; then
  fail "Release tag $tag does not name version $version of MODULE.bazel."
fi
mkdir -- "$destination"
archive=fang-v$version.tar.gz
git -c tar.umask=002 archive --format=tar --prefix="fang-v$version/" "$commit" |
  gzip -n -6 > "$destination/$archive"
(cd "$destination" && sha256sum "$archive" > SHA256SUMS)
