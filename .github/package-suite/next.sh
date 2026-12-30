#!/usr/bin/env bash
set -euo pipefail
source .github/package-suite/common.sh
case "$1" in
    core)
        suite_test //:protocol_test //tests:exchange_loopback_test ;;
    https)
        cd packages/fang-https-openssl
        suite_build --@fang_openssl_backend//:mode=system //:https_fixture
        suite_test --@fang_openssl_backend//:mode=system //:https_unit_test
        timeout 120 python3 tests/https_integration.py ./bazel-bin/https_fixture ;;
    git) bash .github/package-suite/git.sh 730 ;;
    config)
        cd packages/fang-config
        suite_test //:config_test
        suite_build //:config_consumer //:structured_consumer
        ./bazel-bin/config_consumer
        /usr/bin/python3 -I tests/structured.py ;;
    discovery)
        cd packages/fang-discovery
        suite_test //weighted:weighted_test
        suite_build //weighted/bench:selection
        ./bazel-bin/weighted/bench/selection ;;
    *) exit 2 ;;
esac
