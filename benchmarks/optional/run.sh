#!/usr/bin/env bash
set -euo pipefail
source .github/package-suite/common.sh
dir=$PWD
export LC_ALL=C
case "$1" in
    allocations)
        cd benchmarks/json-page
        if ! command -v gdb; then
            sudo apt-get -qq update
            sudo apt-get -qq install --no-install-recommends gdb
        fi
        gdb --version >> "$OUT/inputs.txt"
        python3 -I -B test_allocations.py
        suite_build //:sync_allocations
        sha256sum bazel-bin/sync_allocations > "$OUT/binary.sha256"
        timeout --kill-after=15s 30m python3 -I -B allocations.py > "$OUT/samples.jsonl"
        exit 0 ;;
    quoted)
        cd benchmarks/json-page
        python3 -IB test_quoted.py
        suite_build //:json_quoted_profile
        sha256sum bazel-bin/json_quoted_profile > "$OUT/binary.sha256"
        timeout --kill-after=15s 36m python3 -IB quoted.py > "$OUT/samples.jsonl"
        exit 0 ;;
    json)
        cd benchmarks/json-page
        python3 -I -B test_run.py
        suite_build //:json_page_profile
        sha256sum bazel-bin/json_page_profile > "$OUT/binary.sha256"
        python3 -I -B run.py > "$OUT/samples.jsonl"
        exit 0 ;;
    jobs)
        bash .github/package-suite/services.sh 734
        cd packages/fang-jobs/examples/reports
        suite_build //:queue_benchmark
        sha256sum bazel-bin/queue_benchmark > "$OUT/binary.sha256"
        python3 -I -B paired.py --revision "$(git rev-parse HEAD)" --pairs 3 > "$OUT/samples.jsonl"
        exit 0 ;;
    workers)
        cd packages/fang-workers
        target=executor_bench ;;
    secrets)
        cd packages/fang-secrets
        if ! command -v gdb; then
            sudo apt-get -qq update
            sudo apt-get -qq install --no-install-recommends gdb
        fi
        gdb --version >> "$OUT/inputs.txt"
        suite_build //:sync_allocations
        sha256sum bazel-bin/sync_allocations > "$OUT/counted.sha256"
        target=buffer_bench ;;
    postgres)
        cd packages/fang-postgres
        target=transaction_bench ;;
    *) exit 2 ;;
esac
suite_build "//:$target"
sha256sum "bazel-bin/$target" > "$OUT/binary.sha256"
if [[ $1 == postgres ]]; then
    image='postgres:17.6-bookworm@sha256:f3bd19c606e442c3d7bdfa8002e03fe260a1023351e0ea4598032022b68dd6e3'
    cid=$(docker run --detach --memory=1g --pids-limit=256 --publish 127.0.0.1:15432:5432 \
        -e POSTGRES_USER=fang -e POSTGRES_DB=fang -e POSTGRES_HOST_AUTH_METHOD=trust \
        "$image" -c max_connections=140)
    trap 'docker rm --force --volumes "$cid" >/dev/null' EXIT
    timeout 90s bash -c 'until docker exec "$1" pg_isready -q -h 127.0.0.1 -U fang -d fang; do sleep 1; done' bash "$cid"
fi
timeout 35m python3 -I -B "$dir/benchmarks/optional/pairs.py" "$1" "./bazel-bin/$target" > "$OUT/samples.jsonl"
