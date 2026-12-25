#!/usr/bin/env bash
# PRIVATE CANDIDATE. User approved isolated mode with no-dso/no-autoload-config.
# No publication until the production and measured classical/default gates pass.
set -euo pipefail
export PATH=/usr/bin:/bin
export LC_ALL=C
export OPENSSL_CONF=/dev/null
export SOURCE_DATE_EPOCH=1796083200
umask 022
test "$(uname -s)" = Linux
test "$(uname -m)" = x86_64
archive=$(realpath -- "${1:?source archive}")
out=$(realpath -m -- "${2:?declared Bazel output directory}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export OPENSSL_MODULES="$work/no-modules"
prefix=/opt/fang/openssl-3.5.10
export CC=/usr/bin/gcc AR=/usr/bin/ar RANLIB=/usr/bin/ranlib
tar --no-same-owner --no-same-permissions -xzf "$archive" -C "$work"
mkdir "$work/build"
(
  cd "$work/build"
  /usr/bin/perl "$work/openssl-3.5.10/Configure" linux-x86_64 \
      no-shared no-module no-pinshared no-legacy no-dso no-autoload-config -fPIC \
      --prefix="$prefix" --openssldir="$prefix/ssl" --libdir=lib
  /usr/bin/make -j4
  /usr/bin/make -j4 DESTDIR="$work/staging" install_dev
)
installroot="$work/staging$prefix"
test -s "$installroot/lib/libssl.a"
test -s "$installroot/lib/libcrypto.a"
test -z "$(find "$installroot/lib" \( -name 'libssl.so*' -o -name 'libcrypto.so*' \) -print -quit)"
mkdir -p "$out/include/openssl" "$out/lib"
cp "$installroot/include/openssl/"*.h "$out/include/openssl/"
cp "$installroot/lib/libssl.a" "$out/lib/libfang_openssl35_ssl.a"
cp "$installroot/lib/libcrypto.a" "$out/lib/libfang_openssl35_crypto.a"
cp "$work/openssl-3.5.10/LICENSE.txt" "$out/LICENSE.txt"
{
    uname -sm
    "$CC" --version
    "$AR" --version
    /usr/bin/make --version
    /usr/bin/perl -v
    printf 'Configure: linux-x86_64 no-shared no-module no-pinshared no-legacy no-dso no-autoload-config -fPIC\n'
    (cd "$out"; sha256sum lib/*.a)
} > "$out/build-evidence.txt"
