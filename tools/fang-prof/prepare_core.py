#!/usr/bin/env python3
"""Materialize an independent instrumented copy of the exact tracked Fang source.

Never edit the checked-out source. All anchors must match exactly once.
"""
import argparse
from pathlib import Path
import subprocess
import tarfile

# These spans intentionally overlap; each measures elapsed, not exclusive CPU.
INJECTIONS = {
    "src/lib.rt": [
        ("fn fill<T: BufferedHttpTransport>(&mut self, stream: &mut T, timeout: Duration) -> Option<()> {",
         "SOCKET_FILL", "0"),
        ("        while input.next < input.end {\n            let byte = input.bytes[input.next];\n            input.next += 1;\n            match head.push(byte) {",
         "HEAD_BUFFER", "0"),
        ("config: &ServerConfig,\n    held: &mut Reservation, may_read: F, head: &Head, decision: Progress) -> Option<Progress> {",
         "BODY_READ", "0"),
        ("        let count = stream.read_with_timeout(&mut request.body[offset..],\n            remaining(start, config.read_timeout, config.idle_timeout)?).ok()?;", "SOCKET_BODY_READ", "0"),
        ("fn write_response<F: FnMut() -> Option<Duration>>(stream: &mut TcpStream, wire: &[u8], reuse: bool,\n    mut budget: F) -> Option<bool> {",
         "SOCKET_WRITE", "wire.len()"),
    ],
    "src/routing.rt": [
        ("fn winner(&self, request: &Request) -> Option<&Entry> {", "ROUTE_LOOKUP", "0"),
        ("pub(super) fn dispatch(&self, request: &mut Request, body: &mut BodyReader, response_limit: usize) -> Result<Outcome, ApplicationError> {",
         "DISPATCH", "0"),
        ("posts: &mut Vec<ContextPostMiddleware>) -> Result<Option<Response>, ErrorClass> {",
         "PRE_MIDDLEWARE", "0"),
        ("        while let Some(post) = posts.pop() {", "POST_MIDDLEWARE", "0"),
        ("Handler::Context(f, pre) => {\n            for &callback in pre {",
         "CONTEXT_PRE", "0"),
    ],
    "src/protocol.rt": [
        ("fn serialize(version: Version, reason: &[u8], headers: &[(Vec<u8>, Vec<u8>)], body: &[u8], is_head: bool, reuse: bool) -> Option<Vec<u8>> {",
         "SERIALIZE", "body.len()"),
    ],
    "src/readiness.rt": [
        ("fn next(&self, timeout_ms: u32) -> io::Result<Option<(u32, u64)>> {", "READINESS", "0"),
        ("pub(super) fn receive(stream: &TcpStream, buffer: &mut [u8]) -> io::Result<usize> {",
         "SOCKET_RECEIVE", "0"),
    ],
    "src/pool.rt": [
        ("fn next_report(&self) -> io::Result<Option<u64>> {", "WORKER_WAIT", "0"),
        ("pub(super) fn admit(&self, stream: TcpStream, peer: Option<SocketAddr>, now: Instant) {",
         "ADMISSION", "0"),
        ("fn claim(&self, token: u64) -> Option<Lease> {", "SLOT_CLAIM", "0"),
    ],
    "src/body_budget.rt": [
        ("pub(super) fn hold(&mut self, bytes: usize) -> bool {", "BODY_RESERVATION", "bytes"),
    ],
}

# A scope around the parsed-buffer loop, not around every parsed byte.
SPECIAL = {
    "HEAD_BUFFER": (
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::HEAD_BUFFER, input.end - input.next);\n        while input.next < input.end {\n"
        "            let byte = input.bytes[input.next];\n            input.next += 1;\n            match head.push(byte) {"
    ),
    "SOCKET_BODY_READ": (
        "        let count = {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::SOCKET_BODY_READ, request.body.len() - offset);\n"
        "            stream.read_with_timeout(&mut request.body[offset..],\n"
        "                remaining(start, config.read_timeout, config.idle_timeout)?).ok()?\n"
        "        };"
    ),
    "CONTEXT_PRE": (
        "Handler::Context(f, pre) => {\n            for &callback in pre {\n"
        "                let _profile = crate::profile_meter::span(&crate::profile_meter::CONTEXT_PRE, 0);"
    ),
}

# Actual application callbacks only, excluding preceding legacy contextual middleware.
HANDLERS = {
    "Handler::Legacy(f) => f(request).map_err(|_| ErrorClass::Legacy),":
        "Handler::Legacy(f) => {\n            let _profile = crate::profile_meter::span(&crate::profile_meter::HANDLER, 0);\n            f(request).map_err(|_| ErrorClass::Legacy)\n        },",
    "            f(request, values).map_err(ErrorClass::Typed)\n        },\n        Handler::Reading(f, _) => f(request, values, body).map_err(ErrorClass::Typed),":
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::HANDLER, 0);\n            f(request, values).map_err(ErrorClass::Typed)\n        },\n        Handler::Reading(f, _) => {\n            let _profile = crate::profile_meter::span(&crate::profile_meter::HANDLER, 0);\n            f(request, values, body).map_err(ErrorClass::Typed)\n        },",
}


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"instrumentation anchor must match once: {old}")
    return text.replace(old, new)


def transform(root):
    stages = []
    for path, injections in INJECTIONS.items():
        source = root / path
        text = source.read_text()
        for anchor, stage, size in injections:
            if stage in SPECIAL:
                replacement = SPECIAL[stage]
            else:
                indent = ("            " if stage == "POST_MIDDLEWARE" else "        " if path in
                          ("src/readiness.rt", "src/pool.rt", "src/body_budget.rt") or stage in
                          ("ROUTE_LOOKUP", "DISPATCH", "SOCKET_FILL") else "    ")
                replacement = anchor + f"\n{indent}let _profile = crate::profile_meter::span(&crate::profile_meter::{stage}, {size});"
            text = replace_once(text, anchor, replacement)
            stages.append(stage)
        if path == "src/routing.rt":
            for old, new in HANDLERS.items():
                text = replace_once(text, old, new)
            stages.append("HANDLER")
        source.write_text(text)

    # Static meters evaluate Mutex::new from the pinned standard library.
    # This requests dependency codegen interfaces for constant evaluation only.
    # The ordinary BUILD and all proof checks stay unchanged.
    build = root / "BUILD.bazel"
    build.write_text(replace_once(build.read_text(), '    name = "fang",\n',
                                  '    name = "fang",\n    const_eval = True,\n'))

    # Reuse the canonical meter implementation in the isolated Fang module.
    meter_source = (root / "tools/fang-prof/src/lib.rt").read_text()
    meter_source = replace_once(meter_source, "#![dialect(Rust)]\n\n", "")
    meter_source += "\n" + "\n".join(f"pub(super) static {name}: Meter = Meter::new();" for name in stages)
    meter_source += """
pub(super) struct Scope {
    meter: &'static Meter,
    sample: Option<Sample>,
    bytes: usize,
}

pub(super) fn span(meter: &'static Meter, bytes: usize) -> Scope {
    Scope { meter, sample: Some(meter.begin()), bytes }
}

impl Drop for Scope {
    fn drop(&mut self) {
        if let Some(sample) = self.sample.take() { self.meter.finish(sample, self.bytes); }
    }
}

fn print_meter(name: &str, meter: &Meter) {
    let v = meter.totals();
    println!("CORE_STAGE {} {} {} {} {} {} {} {}", name, v.calls, v.selected,
        v.measured, v.missing_clock, v.total_ns, v.max_ns, v.observed_bytes);
}

pub fn print_core_profile() {
"""
    meter_source += "\n".join(f'    print_meter("{name.lower()}", &{name});' for name in stages) + "\n}\n"
    (root / "src/profile_meter.rt").write_text(meter_source)
    lib = root / "src/lib.rt"
    lib.write_text(replace_once(lib.read_text(), "mod pool;\n", "mod pool;\nmod profile_meter;\npub use crate::profile_meter::print_core_profile;\n"))
    fixture = root / "tools/fang-prof/fixture.rt"
    fixture.write_text(replace_once(fixture.read_text(), '    Ok(())\n}\n', '    fang::print_core_profile();\n    Ok(())\n}\n'))


def materialize(source, destination):
    destination.mkdir(parents=False, exist_ok=False)
    with subprocess.Popen(["git", "-C", str(source), "archive", "--format=tar", "HEAD"],
                          stdout=subprocess.PIPE) as archive:
        with tarfile.open(fileobj=archive.stdout, mode="r|") as tar:
            tar.extractall(destination, filter="data")
        if archive.wait():
            raise RuntimeError("git archive failed")
    transform(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args()
    materialize(args.source.resolve(), args.destination.resolve())


if __name__ == "__main__":
    main()
