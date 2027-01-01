# fang-files

Experimental staging and snapshot lifetimes for application-owned storage.
The [standalone consumer](consumer/src/main.rt) replaces an in-memory object
and reads it back. It has no SQL, Git, HTTP or digest dependency.

Share one `Uploads` per budget. Choose 1–1,024 active objects and a per-object
byte cap. An opener runs only after admission. The permit stays charged through
discard or publication, including application decision time. A failed opener
must release its own partial allocation. No queued wait or worker is implicit.

1. Select the destination from trusted application state. Reserve quota separately.
2. Call `begin(expected, (), open)` with a known length or `None`. Supply a
   `Digest` adapter instead of `()` to collect a 32-byte digest. The provider
   receives each accepted nonempty chunk once, even on partial writes.
3. Feed chunks up to 1 MiB via `upload = upload.append(chunk)?`. Drop on input
   failure, timeout, cancellation or invalid later parts. Only complete framing
   permits `finish()`, which checks the length and seals the object.
4. Inspect `ready.info()`, validate the digest and recheck authorization.
   Call `discard()` or `commit()` once. Publish metadata only after commit.
   A later metadata failure requires application reconciliation.

A backend must own its exclusive unpublished object, surface delayed errors
before publication, atomically preserve any prior version on failure, and
clean up its own staging object on discard. The guard calls discard once
on ordinary failure or drop. Backend cleanup failures require independent
recovery. Process termination can skip destructors. Operations are synchronous,
so cancellation during blocking storage I/O depends on the adapter.

Use one pinned immutable `Snapshot` for metadata and every read. Supply a
caller-resolved window only for known lengths. The byte limit applies to the
selected response. HEAD returns its length without reading. GET uses caller
storage and a 1 MiB chunk ceiling. At an unknown-length cap the next read
probes one byte for overflow. Abort the transport on any read error.
The HTTP layer owns validators, range parsing and response status.

## Byte ranges and rooted storage

The [readiness adapter](ready/README.md) connects private transfers to
Fang's HTTP/1.1 and HTTPS readiness drivers with bounded off-loop workers.
It shares the [single-file profile](src/single_file.rt) with the synchronous
HTTP helper. The [consumer](ready/consumer/README.md) exercises the in-memory
and Linux backends. Its [loopback results](ready/consumer/README.md#debian-comparison)
compare synchronous and readiness downloads alongside ordinary requests.
The [local storage results](../../benchmarks/optional/files.md) measure
staging and reads without HTTP.

The [single-range policy](src/ranges.rt) chooses a full response, one window or an unsatisfiable request for a known length. The [HTTP adapter](http/README.md) supplies strong validators, metadata, explicit literal routes and bounded streaming upload handlers. The [Linux adapter](linux/README.md) isolates the foreign filesystem assumptions, native scenarios and optional paired measurements. Each is a separate Bazel root. The host-independent transfer tests include the range decisions.

```sh
bazel test --override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false //:transfer_test
```

## Directory URL policy

The [directory policy](src/directory.rt) selects names in memory. It opens
no objects and registers no routes. Give `parse` the configured literal prefix
and original URL path with the query removed. For example, a confirmed
directory at `/assets/part%202` needs a redirect that preserves the escape.

```rattle
use fang_files::directory::{parse, Entry, Selection};

let target = parse(b"/assets", b"/assets/part%202").unwrap();
assert_eq!(target.relative(), b"part 2".as_slice());
let action = target.select(Entry::Directory, None, None);
assert_eq!(action, Selection::Redirect(b"/assets/part%202/".to_vec()));
```

Use `/` or an absolute prefix without a final slash. Prefix components,
index names and fallback names use ASCII letters, digits and `-._~`.
The prefix must match exactly at a component boundary. Paths and redirects
are limited to 2,048 bytes, each decoded name to 255 bytes. Encode non-ASCII
UTF-8 bytes and spaces with percent escapes. A plus stays literal. Parsing
rejects malformed escapes, invalid UTF-8, controls, backslashes, encoded
separators, residual percent signs and empty or dot-prefixed components.
One final slash marks a directory request. Never decode the result again.

For filesystem-backed selection, only a rooted reader can supply the actual
`Entry`. Use `Refused` for access or storage errors, symlinks, mount crossings
and special files. Only a
confirmed `Missing` can select an optional SPA fallback at the root.
A directory with a trailing slash selects its configured index or returns
`Missing` without listing. Index and fallback each allow one terminal
regular-file lookup. Never reopen a validated object by its name.

### Publish a fixed tree of object IDs

Build a [manifest](src/directory/manifest.rt) from trusted application data
before accepting requests. Bind each manifest to one authorized object
store. It exposes only registered objects and their implicit parent directories.
The application still owns routing, authorization and snapshot lifetimes.

```rattle
use fang_files::directory::{Manifest, Resolved};

let mut site = Manifest::new(b"/assets", Some(b"index.html"), Some(b"app.html")).unwrap();
site.insert(b"docs/index.html", 21).unwrap();
site.insert(b"app.html", 22).unwrap();
assert_eq!(site.resolve(b"/assets/docs/"),
    Resolved::File { id: 21, name: b"docs/index.html" });
assert_eq!(site.resolve(b"/assets/search"),
    Resolved::File { id: 22, name: b"app.html" });
```

Insert a relative URL without a leading or trailing slash and a positive
immutable version ID. The prefix and separator count toward the URL limit.
Duplicate decoded names and file/directory conflicts fail without replacing
anything. Each manifest holds at most 4,096 files. Insertion may shift
later entries. Lookup uses binary search over the sorted decoded paths.

Pass the original path to `resolve`. For `File`, authorize the returned ID
and pin its snapshot. Use the returned decoded name for MIME selection,
including on index and fallback responses. Keep access denial, missing
storage and read failures terminal. A `Redirect` contains the original
encoded path with a slash appended. An absent configured index in a known
directory returns `Missing` even with SPA fallback enabled. Treat `Refused`
as a final rejection. The manifest never enumerates or opens a filesystem
directory, and its names must never become filesystem paths.

## Platform boundary

The original consumer uses memory. The experimental Linux module relies on explicit foreign contracts. No filesystem is certified.
For [#807](https://github.com/hvckfy/Rattle-Fang/issues/807) use a dedicated
[Linux tree](linux/README.md#read-only-deployment-trees) with [prefix routes](http/README.md#serve-a-prefix).
The portable runtime still lacks the separate contracts for
rooted reads and exclusive creation discussed in
[#110](https://github.com/hvckfy/Rattle-Fang/issues/110) and
[#122](https://github.com/hvckfy/Rattle-Fang/issues/122). Never derive a path
from a client filename or reopen a validated path by name. The
[foreign contract boundary](linux/README.md#boundary-at-the-pinned-revision)
applies even when deployment-specific integration scenarios succeed.
