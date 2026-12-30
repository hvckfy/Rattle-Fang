#!/usr/bin/env bash
# Private proposal. Same source pin and signature checks as approved feasibility.
set -euo pipefail
export PATH=/usr/bin:/bin
export LC_ALL=C
umask 077
cd -- "${1:?repository}"
source_sha=${2:?source sha}
fingerprint=${3:?primary fingerprint}
printf '%s  source.tar.gz\n' "$source_sha" | sha256sum --strict -c -
test "$(awk 'NR == 1 {print $1}' published.sha256)" = "$source_sha"
install -d -m 700 auth-keyring
# Only public keys are involved. A signing agent would need a socket in
# the Bazel output tree, which can exceed the Unix socket path limit.
verify_gpg=(gpg --no-options --no-autostart --homedir "$PWD/auth-keyring" --batch)
"${verify_gpg[@]}" --import pubkeys.asc
"${verify_gpg[@]}" --with-colons --fingerprint "$fingerprint" > pgp-fingerprint.txt
awk -F: -v expected="$fingerprint" '$1=="pub" {p=1; next} $1=="sub" {p=0} $1=="fpr" && p { if ($10==expected) ok++; p=0 } END {exit ok!=1}' pgp-fingerprint.txt
"${verify_gpg[@]}" --status-fd 1 --verify source.asc source.tar.gz > pgp-status.txt
awk -v expected="$fingerprint" '
  $1=="[GNUPG:]" && $2=="VALIDSIG" { if ($3==expected || $NF==expected) found++; else bad=1 }
  $1=="[GNUPG:]" && $2 ~ /^(BADSIG|ERRSIG|EXPSIG|EXPKEYSIG|REVKEYSIG|NO_PUBKEY|KEYEXPIRED|SIGEXPIRED)$/ {bad=1}
  END {exit bad || found!=1}
' pgp-status.txt
printf 'sha256=%s\nprimary_fingerprint=%s\n' "$source_sha" "$fingerprint" > provenance.txt
