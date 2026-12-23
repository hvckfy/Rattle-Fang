#!/usr/bin/env bash
set -euo pipefail

# Security-fixed Noble package: USN-9466-1. Update all exact pins together after
# checking Ubuntu's published security status; never downgrade.
version='3.0.13-0ubuntu3.18'
packages=(openssl libssl-dev libssl3t64)
source /etc/os-release
test "$ID" = ubuntu
test "$VERSION_ID" = 24.04
test "$(dpkg --print-architecture)" = amd64

sudo apt-get update -qq
LC_ALL=C apt-cache policy "${packages[@]}"
specs=()
for package in "${packages[@]}"; do
    candidate=$(LC_ALL=C apt-cache policy "$package" | awk '/^[[:space:]]*Candidate:/ {print $2; exit}')
    if [[ "$candidate" != "$version" ]]; then
        printf 'OpenSSL pin requires review: %s candidate %s, expected %s\n' "$package" "$candidate" "$version" >&2
        exit 1
    fi
    read -r status installed <<< "$(dpkg-query -W -f='${db:Status-Status}\t${Version}' "$package" 2>/dev/null || true)"
    if [[ "$status" == installed ]] && dpkg --compare-versions "$installed" gt "$version"; then
        printf 'Refusing to downgrade %s from %s to %s\n' "$package" "$installed" "$version" >&2
        exit 1
    fi
    specs+=("$package=$version")
done

sudo apt-get install -y --no-install-recommends "${specs[@]}"
for package in "${packages[@]}"; do
    test "$(dpkg-query -W -f='${Version}' "$package")" = "$version"
    dpkg-query -W "$package"
done
openssl version -a
