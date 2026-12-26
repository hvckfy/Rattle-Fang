# #564 first-slice matched JSON validation research (never merge)

Exact same-host comparison of master 44a05d44f40c29222fc4e12f43330af151babfae
and one-factor direct child 05a936a025e77bb14fdfe39027c7aa78663a1d33.
Only src/json.rt differs: validation-only ordinary byte runs skip unused
scalar decoding while escape validation, key matching, decoded output,
public UTF-8/size/index limits remain unchanged. No asymptotic or whole
JSON theorem claim. This first experiment is not production acceptance.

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

The initial ten independent cells use default 64 KiB caps, 64 server
workers, 16 sequential clients, 64 max requests per connection:
parse-only root string at encoded 2/3/4 B; 8 KiB ASCII, raw UTF-8 and
canonical escapes; 64 KiB ASCII; no-parse buffered 64 KiB control; actual
GET JSON response validation and plaintext control. No indexed roundtrip,
field lookup, 1 MiB or 64 MiB performance claim; those are separate next
experiments if this question is resolved, and roundtrip/escape/short
regressions must be excluded before a production proposal.

Original Go generator is copied only into this research branch, with
exact pinned precision wait (sleep to due minus 200 us, spin final
bounded window), POST request body/length/media validation, real response
status/media/length/bytes/close checks and all-phase CPU. Pinned old unit
tests and new fixed/unpaced exact and malformed POST tests run hosted.
Both arms use this exact same derived binary, not a change to shared CI.
Physical disjoint 2+2 placement and actual host cgroup capacity are
checked independently. Three alternating unpaced calibration samples
per arm determine a fixed half-minimum offered rate (cap 12k RPS and
128 MiB/s request-body bandwidth) and deterministic CPU budget count
(target 220 ticks, min actual 200, at least four seconds, max 45 seconds
and 16,384 requests per client). No retuning or retry if this cannot
qualify. Two paired baseline A/A qualification blocks must be clean,
then 8 complete four-arm balanced Williams blocks (base1/head1/base2/
head2). Every adverse raw sample is retained; within-cell comparison
requires all 32 complete clean samples, actual delivered load and
original 90%/50%/99% generator thresholds, zero TCP deltas/zero errors.
P99/P99.9 absolute milliseconds, per-op process CPU, client CPU and
process VmHWM are recorded; paired intervals and A/A copies are separate.
Fixed offered rate RPS is load delivery, not maximum capacity.
