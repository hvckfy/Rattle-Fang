# Measure JSON page serialization

Source-only diagnostic for [#672](https://github.com/hvckfy/Rattle-Fang/issues/672). No result or optimization is claimed before the exact hosted run and independent raw-sample review. This fixture isolates output construction, not database, HTTP, input parsing, authentication, or application compatibility.

The comparison uses public Fang output APIs at [`d53112dc`](https://github.com/hvckfy/Rattle-Fang/commit/d53112dc2033c325f5066ac1856c846eb4b65ff8), the existing [sync timing helper](../sync/measure.py), and the idea of the [Fang-Atuin fixed-schema output writer](https://github.com/hvckfy/Fang-Atuin/blob/ca23ff34422712debc7572da6b75ee57f863b2ef/packages/atuin-record-codec/src/lib.rt#L257-L355). It does not import Atuin or change its code. All fields are synthetic; the label in the key-shaped field is not a real key. The representative writer fixes field order and nesting, freshly classifies each actual string, uses bulk append for printable unescaped ASCII, and delegates other strings to the public bounded Fang quote function. It never trusts a caller-supplied classification or exposes arbitrary raw JSON. It uses signed stack decimal formatting rather than Atuin's application-specific nonnegative decimal loop, and does not perform UUID encoding, application field admission, or request validation.

## Fixed workloads

- Zero, one and 100 records; zero is the same empty-array control for both profiles and is timed once per arm and repetition.
- Two nested objects per record, seven string fields (including an empty string), and two signed integers. Index values vary across zero, one, minus one and both i64 extremes. A 750-byte payload per row has a distinct two-digit ASCII prefix. The plain profile uses printable text; the escaped profile contains quotes, backslash, C0 controls, DEL in the tag and valid UTF-8 Unicode. Payload byte lengths before escaping are equal. No external input.
- Same 1 MiB complete encoded document ceiling in every arm. This is a codec bound, not a memory quota. Independent Python code-point quoting models Fang's canonical C0 escaping and checks the value using the standard JSON decoder; every arm must emit byte-identical complete output before timing. Exact-limit success, one-byte-short rejection (including escaped expansion), empty array, invalid UTF-8, NUL escaping, signed extremes and incomplete single-buffer output are checked separately without timed invalid cases.

| Arm | Operation |
| --- | --- |
| `nested` | Compose a JsonArray and nested JsonWriter containers with explicit limits. |
| `buffer` | One fresh JsonBuffer, capacity hint `2 + 1024 * rows` bytes clamped by the same limit. |
| `fixed` | One fresh private fixed-layout page writer with the same capacity hint. |

The nested public constructors do not combine an explicit larger limit with a capacity hint; the measured arm uses the actual explicit-limit API and its normal growth. A fresh page is encoded and compared byte-for-byte on every timed operation. This check and result disposal are included in measured cost equally across page arms. It is not a pure inner-loop timing or maximum service throughput claim.

There are 6 balanced orders of the three primary arms in each of 5 distinct cells (90 measured samples). Interleaved same-binary JsonBuffer A/A controls use four alternating pairs in each cell (40 additional samples). Separate growth panels pair each single-buffer arm's ordinary hint with initial capacity 2 in the four nonempty cells (64 samples). The separate component panels use 4 repeats of classification and public standalone quoting in each of the four nonempty profiles, plus signed decimal formatting at 1 and 100 rows (40 samples). These diagnostics measure their own checked operations; their times are not additive or exclusive attribution of page CPU. Classification makes one pass over actual bytes for printable ASCII and also checks UTF-8 for nonplain text. The fixed path calls the public quote helper for nonplain text, which performs its own validation/allocation. No optimization of these paths is assumed.

All **234** samples use 16 warmups and exactly 512 timed operations in fresh processes. Workloads, arms and counts cannot be selected through the wrapper. The standalone component operations use the same synthetic field values and validate their results; they do not produce pages and must not be ranked against page throughput. The capacity-hint panels measure growth effects, not a count of allocations. Warm retained-buffer reuse is a separate follow-up; this initial comparison keeps fresh output ownership and does not change JsonBuffer::reuse.

## Retained observations

- Raw nanoseconds for all 512 operations, nearest-rank P50/P55/P95/P99, completion operations/s, child process CPU nanoseconds and CPU/document (or CPU/component operation), and peak process RSS in KiB come from the existing non-HTTP timing protocol. Parent envelope and common inherited affinity are recorded; the wrapper refuses unresolved, inconsistent, incomplete, or physically implausible accounting. The elapsed interval reconstructed from the helper's rate is labeled as such. Process CPU includes measured-loop validation and timing, not just serializer instructions. Peak RSS includes setup, warmup and latency/reference storage.
- The independent untimed output check retains encoded length, SHA-256 and final returned vector capacity (bytes) for each arm/cell. Capacity is not allocator traffic, physical memory ownership, or a global memory limit.
- **Allocation calls/requested bytes are unavailable in this initial isolated target.** The existing sync allocation profiler has a calibrated target-specific marker; this fixture does not add a marker, debugger, FFI, dependency or privileged instrumentation. Missing allocation evidence is not zero. A separately reviewed, nonprivileged calibrated diagnostic would be required to report allocation counts or bytes.
- The manifest binds the fixed source markers for the two current public writer files and the existing timing helper, harness source hashes, actual executable SHA-256, Linux kernel/architecture and common observed affinity. These marker checks are not complete source-tree or proof admission; the hosted job must independently bind the actual reviewed commit/tree, pinned toolchain and proof-enabled build. The ordinary comparison uses one executable for all arms, not two different checkout builds.
- A failure or source/binary/mask change produces no completion record. Retain partial diagnostics but do not calculate comparative results from them. Require all 234 planned rows, all 25 byte-oracle receipts, the successful completion record, actual process exit zero, and exact independent replay before reporting medians and paired ratios. Compare the three page arms within each workload, show all paired results and their observed range; the A/A controls describe same-arm variation. No invented confidence interval or global framework ranking.

## Hosted verification plan (not yet run)

Use the project's approved remote GitHub-hosted Linux runner, the pinned Rattle toolchain (`3237c1496bb7566637d2bacf51c67d8c984d4e56`) and Bazel 9.3.1, with the existing ordinary toolchain installation and actual proof-enabled native build. No new dependency or workflow is introduced by this source draft. Existing sync workflow builds its own fixed targets; it does not yet execute this standalone target. A separately reviewed ordinary job/explicit hosted setup must stage the exact source and run these fixed commands on approved CI, not a local machine:

```sh
cd benchmarks/json-page
python3 -I -B test_run.py
bazel --batch build --override_module="rattle=$RATTLE_WORKSPACE" \
  --sandbox_default_allow_network=false //:json_page_profile
python3 -I -B run.py > samples.jsonl
```

Record the exact hosted run/attempt, current Fang and harness commit/tree, pinned compiler digest/version, proof/native build identity, runner model and CPU topology, executable SHA-256, pure test result, exit status, and complete raw `samples.jsonl`. Preserve the existing proof settings, no fallback, and run any ordinary applicable repo checks without altering their policy. The wrapper has a fixed 30-minute measured-run envelope checked before and after each sample; the reused sample timeout bounds an in-flight arm. The hosted job needs its own finite deadline covering setup/build and sampling. No database or network service is started; no remote target, input corpus, arbitrary executable path, or ref parameter is accepted. Do not retry incomplete data as a success or loosen admission thresholds to obtain a result.

Do not close #672 on measurement scaffolding. Compare allocation counts only once independently calibrated existing nonprivileged evidence becomes available. A separately justified additive output API reuse design may follow if real paired measurements show a material cost. Indexed input lookup, duplicate/alias precedence and request error handling remain coordinated with #591 and #564. No application migration, API guarantees, or performance improvement is claimed here.
