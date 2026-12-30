# Optional package checks

Open [Fang optional crypto provider](https://github.com/hvckfy/Rattle-Fang/actions/workflows/fang-crypto.yml),
choose **Run workflow**, select the combined package branch and confirm.
The [caller](../workflows/fang-crypto.yml) limits this additional job to a
manual dispatch on that ref. GitHub requires a [manual entry point on the
default branch](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow).
The local [reusable workflow](../workflows/fang-package-suite.yml) follows
the same commit as the caller. The two existing HMAC provider jobs still run.

The suite reports 18 independent matrix jobs for 15 changes. Up to six run
concurrently. A failed job leaves the remaining jobs eligible to run.
Each job records the issue, check, status and commit in the run summary.
Use **Re-run failed jobs** to retry only failures at the same revision.

| Script | Checks |
| --- | --- |
| [services.sh](services.sh) | #387 OTLP collector, #388 endpoint TTL, #391 SQLite query plans, #734 durable job recovery |
| [database.sh](database.sh) | #464 codec, JSON and UUIDv4, PostgreSQL, MySQL and MariaDB, SQLite in four jobs. #668 PostgreSQL transaction and peer cases |
| [libraries.sh](libraries.sh) | #465 configuration, #669 workers and HTTP completion, #670 secret buffers and files, #692 SHA-256, #733 transfers, #735 AES-GCM |
| [git.sh](git.sh) | #730 Git reads with both process pins, #731 child streams and #732 Git Smart HTTP over HTTP and HTTPS |

Run on hosted Ubuntu runners with the pinned compiler. The suite restores
the standard library proof cache and disables Bazel test result reuse.
Disposable database services and test servers listen on loopback.
No deployment credentials, external database, benchmarks or publication
steps are required. The suite covers the combined candidate. Existing
release, negative-control and pull-request gates keep their own schedules.
