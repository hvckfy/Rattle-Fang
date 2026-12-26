# #564 targeted ASCII 64 KiB isolated-loopback confirmation V1.1 (never merge)

Exact same-host comparison of master 44a05d44f40c29222fc4e12f43330af151babfae
and one-factor direct child 05a936a025e77bb14fdfe39027c7aa78663a1d33.
Only src/json.rt differs: validation-only ordinary byte runs skip unused
scalar decoding while escape validation, key matching, decoded output,
public UTF-8/size/index limits remain unchanged. No asymptotic or whole
JSON theorem claim. This separate experiment is not production acceptance.

Both exact native root proofs and complete fresh native lists must pass;
the candidate must add exactly its two named validation tests to the
entire baseline list. The original source- and proof-bound O3 adapter
builds the same exact fixture for both arms with explicit no fallback
and zero axioms, 68 graph controls and actual compiler/verdict/published/
installed bytes. The other full current-base proof/mutation/consumer/
package/ordinary benchmark gates remain mandatory before eventual merge.
A raw action graph is inspected locally only; uploaded selected role
receipts and materialized proof/output bytes are bounded. Source
checkouts are clean before Bazel, and afterward only the four exact
Bazel convenience aliases and optional regular generated v28 lockfile
are admitted after actual Bazel info, path and Git status verification.

This is a **separate targeted confirmation**, not a retry of the original
ten-cell research branch. The prior run
[51962474223](https://github.com/hvckfy/Rattle-Fang/actions/runs/51962474223)
commit `9c2cb0a56c208e0b2d50f82cc09a175bcde9890d`, artifact
`17919810701`, archive SHA-256
`0685b47179acf7710f320392bbaac8420fdce92f7209f92277f9c454f2acc63e`
remains a failed measurement gate. Its complete 32-row ASCII 64 KiB
diagnostic delivered 2048 RPS with zero request/TCP errors but fifteen
candidate rows had fewer than 200 server CPU ticks (173–227, baseline
336–339). No previous row is selected, pooled, or promoted. The
directional signal motivated the longer fixed experiment.

That original targeted confirmation
[51968764106](https://github.com/hvckfy/Rattle-Fang/actions/runs/51968764106)
commit `dfde0807740e14131665321836e8987fc9ce2f9c`, artifact
`17921627506`, archive SHA-256
`fe2dc8ac9f7718268fcbe759d9c49248ed4926663272851d980bb683be5e6c25`
passed fresh strict source/native/O3 gates but also refused qualification.
All sixteen qualification rows were attempted, fifteen eligible. All
sixteen warmups were clean; one measured baseline ASCII64k rep2 copy
had a RetransSegs increment from six to seven, zero request errors and
no other eligibility flag. No matched comparison ran. The former
harness observed host network counters; the origin of that single
increment is unknown. Do not attribute it to unrelated traffic.

V1.1 is a **new prospective isolation control**, with the exact same
two cells, 2048 RPS, fixed counts, CPU tick floor, physical arms,
client binary, proof gates, warmup, sample schedule and zero TCP
criterion. No prior row is pooled, selected, reused or reclassified.
The only measurement-environment change is a fresh owner-created
loopback-only network namespace, entered as the unprivileged runner.
All actual counter samples are still required and any nonzero
increment refuses. No retry-until-pass or changed acceptance threshold.

The two exact cells are identical encoded 65,536-byte ASCII JSON
root-string request bodies and identical `ok` response bytes, through
the validation-only handler and buffered no-parse control respectively.
The matched no-parse control deliberately does different server work;
it does not parse a document. Both paths use default 64 KiB caps,
64 workers, 16 sequential clients, 64 max requests per connection.

| Cell | Offered RPS | Requests per timed sample |
| --- | ---: | ---: |
| ascii-64k | 2048 | 32768 |
| noop-64k | 2048 | 131072 |

These are immutable prospective counts. 32,768 gives more than twice
the original 16,096-request candidate CPU window. The no-parse count
is larger because its CPU cost is lower; actual qualification can still
refuse either cell. Four exact, distinct physical copies of the original
strict proof-bound server images are used once per qualification and
comparison block. Fresh native proof/receipt and O3 builds are required,
then all original binary bytes must reproduce the prior receipts:

| Image | Bytes | SHA-256 |
| --- | ---: | --- |
| Base fixture | 553560 | `65ea06e5f49691491fa3be9940561251e66bee05572f87c344bcb5a4fa1a981e` |
| Head fixture | 557712 | `ccc6d91abe4ca1a559e6c74212f51e284b4685a25b09b945e80ebce189166b2f` |
| Exact shared client | 5970715 | `ce5b63a10390efd554b169ef09afc1430472adfb6fd7d585adc60058e1f97c7a` |

No short/8 KiB/UTF-8/escape/roundtrip/large-input/ordinary HTTP
performance claim follows. Short and ordinary controls are a separate
preregistered study, and all untested patterns and production gates
remain mandatory before any merge proposal.

Original Go generator is copied only into this research branch, with
exact pinned precision wait (sleep to due minus 200 us, spin final
bounded window), POST request body/length/media validation, real response
status/media/length/bytes/close checks and all-phase CPU. Pinned old unit
tests and new fixed/unpaced exact and malformed POST tests run hosted.
Both arms use this exact same derived binary, not a change to shared CI.
Physical disjoint 2+2 placement and actual host cgroup capacity are
checked independently before and after the entire run. The same
host init cgroup namespace and all ancestor quota checks remain in force.
The measurement process additionally verifies the exact named network
namespace differs from host init, only the up loopback interface exists
and default IPv4/IPv6 route listings are empty, and real/effective UID/GID
are the original unprivileged runner with zero permitted/effective/ambient
capabilities. A fresh exact run/source-bound preparation receipt and
namespace identity are checked before and after; each server and the
measuring parent retain the same namespace throughout every whole
client subprocess TCP snapshot interval. The fixed client inherits it;
no privileged network operation is part of the measured source.
Actual namespace cleanup is separately recorded even on ordinary
qualification refusal, and cleanup failure refuses the hosted job.
Measured children receive only the fixed PATH/locale/timezone/Go scheduler environment.
The same previously reviewed 200 us pacing, request/status/body
validation, generator headroom, offered-rate and exact TCP flags remain.
The earlier unpaced warmup could generate retransmissions; this new
cohort has one second of paced warmup at the exact same rate (2,048
requests), with wire, rate, client headroom, TCP and CPU observations
required. Only that untimed warmup is exempt from the 200 tick floor.
Every qualification and timed comparison row still requires at least
200 actual process CPU ticks; no extrapolation, no relaxed threshold.

Two mirrored qualification blocks with all four distinct byte-identical
per-system physical copies per cell (16 attempted qualification rows
across both cells) must be completely eligible before any matched
comparison. Eight balanced four-arm Williams matched blocks per cell
(64 matched rows maximum). Both cells admitted prospectively or no
matched ranking. Each admitted cell requires all 32 clean measured rows;
no adaptive rate/count, retry, partial selection, post hoc filtering,
or treating the original refusal as a pass. The complete planned timed
work is 6,553,600 requests and 3,200 offered seconds, excluding warmup
and proof/build/observer overhead; no proof or timeout guarantee.
P99/P99.9 absolute milliseconds, per-op process CPU, client CPU and
process VmHWM are recorded; paired intervals and A/A copies are separate.
Fixed offered rate RPS is load delivery, not maximum capacity.
