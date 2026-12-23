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

## First measured coverage expansion

The [#449 native run](https://github.com/hvckfy/Rattle-Fang/actions/runs/51367281247) used tool `749f27d400da3a76a18cc7bed0bab3a8b2a1bb81` on the **same 149 path/blob pairs** as the initial result. The [byte-identical frozen result](842636c2-headers.json) is 56,468 bytes, SHA-256 `860a7b67a37cc4bf7a194b5cabab962d8e1746d0f488849ebec96faf2e9ee40e`; native binary SHA-256 `4c436ba8f6a0bce7140647d77fa63fe75896bbf037a3b25b0353007d743e0f06`. Hosted archive `17677735756`, SHA-256 `14931358469d4c83145ded59028991e382edbd2ea51945acdcbac982b85449e5`.

Of the original corpus, 105 files now have Rust-subset coverage, six have declaration-header-only coverage, and 38 remain unsupported. Checked names increased from 2,287 to 2,295; confirmed findings and suppressions remained zero. Only six **core** files gained header-only checking, not semantic or proof coverage: the line of sight for fields, parameters and function bodies did not change. The precise proof-word fixture gained Rust-subset coverage. Thirty-one of 40 core files remained unsupported at that tool revision. The current head's 150-file result includes the new scanner; do not use that changed corpus to claim an improvement on the fixed set.
