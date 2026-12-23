# Rattle lint: first complete tracked-source census

This is a fixed observation, **not an exemption list**. [Download the original inventory](https://github.com/hvckfy/Rattle-Fang/actions/runs/51359218397) or read the [byte-identical base report](842636c2.json). It predates the declaration-header expansion and the contextual proof-word fix; compare like source blobs and record the tool version when interpreting changes.

| Item | Exact value |
| --- | --- |
| Source commit | `842636c2476fdaa7f242b3a47d85b183e95873bf` |
| Native tool commit | `00c57977875fa6f89c64ae34a0d3b820d45b2bbc` |
| Native executable SHA-256 | `71ff54a7cc18596f59945776df5f8d0b240e8da323f9c5b171d142e2abeda446` |
| Hosted archive ID, SHA-256 | `17673901709`, `5e91d3d9b3d63da4c04bf2bd310926a0851c22f7687c8c6f7fdcb71bea8f99bd` |
| Original `base.json` size, SHA-256 | 58,012 bytes, `ba6ac3bd74417bb3cf83bff2a88cffdd56d2ce9958860448770e03d7cd7cf1da` |

The runner read all **149** tracked regular `.rt`/`.rs` files, **1,519,850 bytes**. The initial Rust lexical subset covered 104 files and examined 2,287 names. It counted 1,444 opaque groups and 51 explicitly skipped contexts; those are not counts of all unexamined names. Of the 45 unsupported files, 37 of 40 files in `src/` were unsupported. There were no invalid files, explicit exemptions or definite RL001–RL004 findings within the supported subset. This does **not** mean all names, proof blocks or files conformed.

- [#447](https://github.com/hvckfy/Rattle-Fang/issues/447): 44 files were outside the original explicit-Rust mode, including 37 without a standalone explicit dialect marker and seven with an explicit Rattle marker.
- [#448](https://github.com/hvckfy/Rattle-Fang/issues/448): one marked Rust-dialect fixture used a local binding named `proof` and was conservatively classified as unsupported.

For each snapshot the JSON contains the path, Git blob ID, scope and diagnostics; it also groups observations by source subsystem. Proof/compiler results are separate. Do not copy this file into a policy allowlist or use its line numbers as diagnostic identities. Review new and changed unsupported files rather than treating absence of findings as a pass.
