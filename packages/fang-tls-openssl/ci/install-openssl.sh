#!/usr/bin/env bash
set -euo pipefail

# Security-maintained Ubuntu Noble distribution package. Update these exact pins
# together after checking Ubuntu's published security status; never downgrade.
version='3.0.13-0ubuntu3.16'
source /etc/os-release
test "$ID" = ubuntu
test "$VERSION_ID" = 24.04

sudo apt-get update -qq
apt-cache policy openssl libssl-dev libssl3t64
sudo apt-get install -y --no-install-recommends \
    "openssl=$version" "libssl-dev=$version" "libssl3t64=$version"
for package in openssl libssl-dev libssl3t64; do
    test "$(dpkg-query -W -f='${Version}' "$package")" = "$version"
    dpkg-query -W "$package"
done
openssl version -a
