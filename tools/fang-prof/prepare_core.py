#!/usr/bin/env python3
"""Materialize an independent instrumented copy of the exact tracked Fang source.

Never edit the checked-out source. All anchors must match exactly once.
"""
import argparse
import re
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
        ("        let answer = linux::epoll_ctl_add(self.events.as_raw_fd() as u32, CONTROL_ADD, fd as u32, Some(&event));",
         "EPOLL_CTL_ADD", "0"),
        ("        let answer = linux::epoll_ctl_mod(self.events.as_raw_fd() as u32, CONTROL_MODIFY, fd as u32, Some(&event));",
         "EPOLL_CTL_MOD", "0"),
        ("        checked(linux::epoll_ctl_del(self.events.as_raw_fd() as u32, CONTROL_DELETE, fd as u32)).map(|_| ())",
         "EPOLL_CTL_DEL", "0"),
        ("fn peek(stream: &TcpStream) -> io::Result<usize> {", "SOCKET_PEEK", "1"),
        ("pub(super) fn send(stream: &TcpStream, bytes: &[u8]) -> io::Result<usize> {", "SOCKET_SEND", "bytes.len()"),
    ],
    "src/server.rt": [
        ("        let accepted = accept();", "ACCEPT_CALL", "0"),
    ],
    "src/pool.rt": [
        ("fn next_report(&self) -> io::Result<Option<u64>> {", "WORKER_WAIT", "0"),
        ("fn join_watch(&self, may_rest: bool) -> bool {", "WATCH_JOIN", "0"),
        ("fn leave_watch(&self) {", "WATCH_LEAVE", "0"),
        ("pub(super) fn admit(&self, stream: TcpStream, peer: Option<SocketAddr>, now: Instant) {",
         "ADMISSION", "0"),
        ("fn claim(&self, token: u64) -> Option<Lease> {", "SLOT_CLAIM", "0"),
        ("fn park(&self, lease: Lease) {", "PARK", "0"),
        ("fn release(&self, lease: Lease) {", "RELEASE", "0"),
        ("fn finish(&self, mut lease: Lease) {", "FINISH", "0"),
        ("fn suspend(&self, mut lease: Lease, input: &mut Input, reply: Box<crate::suspend::Reply>) {", "SUSPEND", "0"),
        ("        let source = active.fd();\n        let buffered = input.bytes[input.next..input.end].to_vec();", "DEFERRED_BUFFER_COPY", "0"),
        ("        input.end = buffered.len();\n        input.bytes[..input.end].copy_from_slice(&buffered);", "DEFERRED_BUFFER_RESTORE", "0"),
        ("fn resume_deferred(&self, mut lease: Lease, input: &mut Input) {", "RESUME", "0"),
        ("            let served = lease.connection.served;\n            let start = lease.connection.since;", "EXCHANGE", "0"),
    ],
    "src/websocket.rt": [
        ("pub(super) fn feed(&mut self, input: &[u8]) -> Result<(usize, Option<FrameEvent>), FrameError> {", "WS_DECODER_FEED", "input.len()"),
        ("fn flush(&mut self, stream: &TcpStream, config: &ServerConfig) -> Result<bool, WebSocketError> {", "WS_FLUSH", "self.pending.pending().len()"),
        ("fn frame_event(&mut self, event: FrameEvent) -> Result<(), WebSocketError> {", "WS_FRAME_DISPATCH", "0"),
        ("pub(super) fn abort(&mut self, stream: &TcpStream, error: &WebSocketError) {", "WS_ABORT", "0"),
        ("pub(super) fn enqueue(&mut self, opcode: u8, data: &[u8]) -> Result<(), WebSocketError> {", "WS_ENQUEUE", "data.len()"),
    ],
    "src/suspend.rt": [],
    "src/body_budget.rt": [
        ("pub(super) fn hold(&mut self, bytes: usize) -> bool {", "BODY_RESERVATION", "bytes"),
    ],
}

# A scope around the parsed-buffer loop, not around every parsed byte.
SPECIAL = {
    "DEFERRED_BUFFER_COPY": (
        "        let source = active.fd();\n"
        "        let buffered = {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::DEFERRED_BUFFER_COPY, input.end - input.next);\n"
        "            input.bytes[input.next..input.end].to_vec()\n"
        "        };"
    ),
    "DEFERRED_BUFFER_RESTORE": (
        "        input.end = buffered.len();\n"
        "        {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::DEFERRED_BUFFER_RESTORE, buffered.len());\n"
        "            input.bytes[..input.end].copy_from_slice(&buffered);\n"
        "        }"
    ),
    "EPOLL_CTL_ADD": (
        "        let answer = {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::EPOLL_CTL_ADD, 0);\n"
        "            linux::epoll_ctl_add(self.events.as_raw_fd() as u32, CONTROL_ADD, fd as u32, Some(&event))\n"
        "        };"
    ),
    "EPOLL_CTL_MOD": (
        "        let answer = {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::EPOLL_CTL_MOD, 0);\n"
        "            linux::epoll_ctl_mod(self.events.as_raw_fd() as u32, CONTROL_MODIFY, fd as u32, Some(&event))\n"
        "        };"
    ),
    "EPOLL_CTL_DEL": (
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::EPOLL_CTL_DEL, 0);\n"
        "        checked(linux::epoll_ctl_del(self.events.as_raw_fd() as u32, CONTROL_DELETE, fd as u32)).map(|_| ())"
    ),
    "ACCEPT_CALL": (
        "        let accepted = {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::ACCEPT_CALL, 0);\n"
        "            accept()\n"
        "        };"
    ),
    "EXCHANGE": (
        "            let served = lease.connection.served;\n"
        "            let _context = crate::profile_meter::enter(lease.index, lease.connection.profile_generation, served.saturating_add(1));\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::EXCHANGE, 0);\n"
        "            let start = lease.connection.since;"
    ),
    "RESUME": (
        "fn resume_deferred(&self, mut lease: Lease, input: &mut Input) {\n"
        "        let _context = crate::profile_meter::enter(lease.index, lease.connection.profile_generation, lease.connection.served.saturating_add(1));\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::RESUME, 0);"
    ),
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


# End the old request's span before handing ownership to another protocol or
# dispatching a buffered later request. The outer serve context may still exist
# during an upgrade, so suppress it before the separate session context.
TAIL_HANDOFFS = {
    "                    return self.upgrade(lease, input, head, handler);":
        "                    drop(_profile);\n"
        "                    drop(_context);\n"
        "                    let _uncorrelated = crate::profile_meter::enter(0, None, 0);\n"
        "                    return self.upgrade(lease, input, head, handler);",
    "            self.exchange_from(lease, input, true);":
        "            drop(_profile);\n"
        "            drop(_context);\n"
        "            self.exchange_from(lease, input, true);",
}


# The wait scope owns the sampled identity and remains attached to the same
# parked continuation across worker ownership changes. It never retains input,
# callback state or a second descriptor. Terminal is the default disposition.
DEFERRED_LIFECYCLE = {
    "struct Suspended {\n    active: crate::suspend::Active,":
        "struct Suspended {\n    profile_wait: Option<crate::profile_meter::Scope>,\n    active: crate::suspend::Active,",
    "Suspended { active, buffered, registered: false }":
        "Suspended { active, buffered, registered: false, profile_wait: None }",
    "        if armed && self.readiness.arm_cancel(lease.connection.stream.as_raw_fd(), token).is_ok() {\n"
    "            slot.parked = Some(lease.connection);":
        "        if armed && self.readiness.arm_cancel(lease.connection.stream.as_raw_fd(), token).is_ok() {\n"
        "            if let Some(pending) = &mut lease.connection.deferred {\n"
        "                let mut wait = crate::profile_meter::span(&crate::profile_meter::DEFERRED_WAIT, 0);\n"
        "                wait.set_completion(crate::profile_meter::Completion::Terminal);\n"
        "                pending.profile_wait = Some(wait);\n"
        "            }\n"
        "            slot.parked = Some(lease.connection);\n"
        "            crate::profile_meter::note_deferred_publication();",
    "        let Some(pending) = lease.connection.deferred.take() else { return self.release(lease); };":
        "        let Some(mut pending) = lease.connection.deferred.take() else { return self.release(lease); };\n"
        "        if let Some(mut wait) = pending.profile_wait.take() {\n"
        "            wait.set_completion(crate::profile_meter::Completion::Resumed);\n"
        "            drop(wait);\n"
        "        }",
    "        let Lease { index, turn, connection } = lease;\n        let upgraded = connection.session.is_some();":
        "        let Lease { index, turn, mut connection } = lease;\n        let upgraded = connection.session.is_some();",
    "        if let Some(pending) = &connection.deferred { self.remove_wait(pending); }":
        "        if let Some(pending) = &mut connection.deferred { drop(pending.profile_wait.take()); }\n"
        "        if let Some(pending) = &connection.deferred { self.remove_wait(pending); }",
}

DEFERRED_CALLBACKS = {
    "                resume()":
        "                let _profile = crate::profile_meter::span(&crate::profile_meter::DEFERRED_CALLBACK, 0);\n"
        "                resume()",
    "            ActiveWait::Readable(stream, resume) => resume(stream),":
        "            ActiveWait::Readable(stream, resume) => {\n"
        "                let _profile = crate::profile_meter::span(&crate::profile_meter::DEFERRED_CALLBACK, 0);\n"
        "                resume(stream)\n"
        "            },",
}


# WS is a session, not a continuation of its HTTP upgrade request. This
# reserved ordinal is used only while the generated session owner is active.
WS_POOL = {
    "        let buffered = input.bytes[input.next..input.end].to_vec();\n        input.next = 0;":
        "        let _ws_context = crate::profile_meter::enter_ws(lease.index, lease.connection.profile_generation);\n"
        "        let lifetime = crate::profile_meter::span(&crate::profile_meter::WS_SESSION, 0);\n"
        "        let buffered = input.bytes[input.next..input.end].to_vec();\n        input.next = 0;",
    "        lease.connection.session = Some(Box::new(Session::new(handler, buffered, start)));":
        "        let mut session = Session::new(handler, buffered, start);\n"
        "        session.profile_lifetime = Some(lifetime);\n"
        "        lease.connection.session = Some(Box::new(session));",
    "        if write_response(&mut lease.connection.stream, &head, true,\n"
    "            || remaining(start, self.config.write_timeout, self.config.write_timeout)) != Some(true) {":
        "        let written = {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::WS_UPGRADE_WRITE, head.len());\n"
        "            write_response(&mut lease.connection.stream, &head, true,\n"
        "                || remaining(start, self.config.write_timeout, self.config.write_timeout))\n"
        "        };\n        if written != Some(true) {",
    "    fn serve_websocket(&self, mut lease: Lease, input: &mut Input) {":
        "    fn serve_websocket(&self, mut lease: Lease, input: &mut Input) {\n"
        "        let _ws_context = crate::profile_meter::enter_ws(lease.index, lease.connection.profile_generation);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::WS_TURN, 0);",
    "        let upgraded = connection.session.is_some();":
        "        let upgraded = connection.session.is_some();\n"
        "        let _ws_context = if upgraded { Some(crate::profile_meter::enter_ws(index, connection.profile_generation)) } else { None };\n"
        "        if let Some(session) = &mut connection.session { drop(session.profile_lifetime.take()); }\n"
        "        let _ws_release = if upgraded { Some(crate::profile_meter::span(&crate::profile_meter::WS_RELEASE, 0)) } else { None };",
    "        if let Some(session) = &mut lease.connection.session {\n            if !self.may_continue()":
        "        if let Some(session) = &mut lease.connection.session {\n"
        "            let _ws_context = crate::profile_meter::enter_ws(lease.index, lease.connection.profile_generation);\n"
        "            if !self.may_continue()",
    "            if let Some(session) = &mut connection.session {\n                session.abort":
        "            if let Some(session) = &mut connection.session {\n"
        "                let _ws_context = crate::profile_meter::enter_ws(index, connection.profile_generation);\n"
        "                session.abort",
}

WS_SESSION = {
    "pub(super) struct Session {\n    handler:":
        "pub(super) struct Session {\n    pub(super) profile_lifetime: Option<crate::profile_meter::Scope>,\n    handler:",
    "Self { handler, decoder: Decoder::new(), pending: PendingWrites::new(), buffered,":
        "Self { profile_lifetime: None, handler, decoder: Decoder::new(), pending: PendingWrites::new(), buffered,",
    "        (self.handler)(event, &mut WebSocketWriter { pending: &mut self.pending, closing: &mut self.closing })?;":
        "        {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::WS_CALLBACK, 0);\n"
        "            (self.handler)(event, &mut WebSocketWriter { pending: &mut self.pending, closing: &mut self.closing })?;\n"
        "        }",
    "        self.payload.extend_from_slice(&input[used..used + count]);":
        "        {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::WS_PAYLOAD_COPY, count);\n"
        "            self.payload.extend_from_slice(&input[used..used + count]);\n"
        "        }",
    "        if length > WRITE_QUEUE_LIMIT - self.pending().len() { return Err(WebSocketError::Backpressure); }":
        "        if length > WRITE_QUEUE_LIMIT - self.pending().len() {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::WS_QUEUE_REJECT, length);\n"
        "            return Err(WebSocketError::Backpressure);\n"
        "        }",
    "            next.extend_from_slice(self.pending());":
        "            {\n"
        "                let _profile = crate::profile_meter::span(&crate::profile_meter::WS_QUEUE_COPY, self.pending().len());\n"
        "                next.extend_from_slice(self.pending());\n"
        "            }",
    "        self.bytes.extend_from_slice(&header[..count]);\n        self.bytes.extend_from_slice(data);":
        "        {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::WS_ENCODE_COPY, length);\n"
        "            self.bytes.extend_from_slice(&header[..count]);\n"
        "            self.bytes.extend_from_slice(data);\n"
        "        }",
    "                self.buffered = input[offset..].to_vec();":
        "                let _profile = crate::profile_meter::span(&crate::profile_meter::WS_BACKPRESSURE_TAIL, input.len() - offset);\n"
        "                self.buffered = input[offset..].to_vec();",
    "            FrameEvent::Close(bytes) => {\n                if !self.closing":
        "            FrameEvent::Close(bytes) => {\n"
        "                let _profile = crate::profile_meter::span(&crate::profile_meter::WS_CLOSE_FRAME, bytes.len());\n"
        "                if !self.closing",
    "            Err(error) if error.kind() == std::io::ErrorKind::WouldBlock => Ok(false),":
        "            Err(error) if error.kind() == std::io::ErrorKind::WouldBlock => {\n"
        "                let _profile = crate::profile_meter::span(&crate::profile_meter::WS_SEND_WOULD_BLOCK, 0);\n"
        "                Ok(false)\n"
        "            },",
}

WS_POOL_STAGES = ["WS_SESSION", "WS_UPGRADE_WRITE", "WS_TURN", "WS_RELEASE"]
WS_SESSION_STAGES = ["WS_CALLBACK", "WS_PAYLOAD_COPY", "WS_QUEUE_REJECT", "WS_QUEUE_COPY",
                     "WS_ENCODE_COPY", "WS_BACKPRESSURE_TAIL", "WS_CLOSE_FRAME", "WS_SEND_WOULD_BLOCK"]


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"instrumentation anchor must match once: {old}")
    return text.replace(old, new)


MAX_TRACE_EVENTS = 65536
MAX_SAMPLE_RATE = 65536


def trace_config(sample_rate, capacity):
    if not 1 <= sample_rate <= MAX_SAMPLE_RATE or not 1 <= capacity <= MAX_TRACE_EVENTS:
        raise ValueError("trace rate and capacity must be in 1..65536")


def replace_mod_calls(text, original, replacement):
    # The reviewed lasting-registration variant adds exactly one additional MOD
    # callsite. Unexpected wrappers/anchors fail preparation instead of silently
    # creating incomplete call counters.
    lasting = "fn arm_lasting(&self, fd: RawFd, token: u64) -> io::Result<()> {" in text
    expected = 3 if lasting else 2
    if text.count(original) != expected:
        raise ValueError(f"expected {expected} exact epoll MOD callsites")
    return text.replace(original, replacement)


def readiness_anchor(text, original):
    # The lasting-registration implementation changes only the return type.
    legacy = "fn next(&self, timeout_ms: u32) -> io::Result<Option<u64>> {"
    lasting = "fn next(&self, timeout_ms: u32) -> io::Result<Option<(u32, u64)>> {"
    if original not in (legacy, lasting):
        raise ValueError("unsupported readiness instrumentation anchor")
    candidates = [anchor for anchor in (legacy, lasting) if anchor in text]
    if len(candidates) != 1 or text.count(candidates[0]) != 1:
        raise ValueError("expected exactly one supported readiness anchor")
    return candidates[0]


def transform(root, sample_rate=16, capacity=16384):
    trace_config(sample_rate, capacity)
    stages = []
    for path, injections in INJECTIONS.items():
        source = root / path
        text = source.read_text()
        for anchor, stage, size in injections:
            if stage == "READINESS":
                anchor = readiness_anchor(text, anchor)
            if stage in SPECIAL:
                replacement = SPECIAL[stage]
            else:
                indent = ("            " if stage == "POST_MIDDLEWARE" else "        " if path in
                          ("src/readiness.rt", "src/pool.rt", "src/body_budget.rt") or stage in
                          ("ROUTE_LOOKUP", "DISPATCH", "SOCKET_FILL") else "    ")
                replacement = anchor + f"\n{indent}let _profile = crate::profile_meter::span(&crate::profile_meter::{stage}, {size});"
            text = replace_mod_calls(text, anchor, replacement) if stage == "EPOLL_CTL_MOD" else replace_once(text, anchor, replacement)
            stages.append(stage)
        if path == "src/routing.rt":
            for old, new in HANDLERS.items():
                text = replace_once(text, old, new)
            stages.append("HANDLER")
        if path == "src/suspend.rt":
            for old, new in DEFERRED_CALLBACKS.items():
                text = replace_once(text, old, new)
            stages.append("DEFERRED_CALLBACK")
        if path == "src/websocket.rt":
            for old, new in WS_SESSION.items():
                text = replace_once(text, old, new)
            stages.extend(WS_SESSION_STAGES)
        if path == "src/pool.rt":
            for old, new in DEFERRED_LIFECYCLE.items():
                text = replace_once(text, old, new)
            stages.append("DEFERRED_WAIT")
            for old, new in WS_POOL.items():
                text = replace_once(text, old, new)
            stages.extend(WS_POOL_STAGES)
            for old, new in TAIL_HANDOFFS.items():
                text = replace_once(text, old, new)
            # A registration turn can change for one live connection. Keep a
            # distinct process-local generation only in this instrumented copy.
            text = replace_once(text, "    served: usize,\n    registered: bool,",
                                "    served: usize,\n    registered: bool,\n    profile_generation: Option<u64>,")
            text = replace_once(text, "Connection { stream, peer, since: now, served: 0, registered: false,",
                                "Connection { stream, peer, since: now, served: 0, registered: false, "
                                "profile_generation: crate::profile_meter::next_generation(),")
            text = replace_once(text, "if lease.connection.session.is_some() { return self.serve_websocket(lease, input); }",
                                "if lease.connection.session.is_some() { return self.serve_websocket(lease, input); }\n"
                                "        let _context = crate::profile_meter::enter(lease.index, lease.connection.profile_generation, "
                                "lease.connection.served.saturating_add(1));")
        # Every span has a fixed numeric vocabulary entry in the isolated copy.
        text = re.sub(r"profile_meter::span\(&crate::profile_meter::([A-Z_]+), ",
                      r"profile_meter::span(&crate::profile_meter::\1, crate::profile_meter::ID_\1, ", text)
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
    meter_source += "\n" + "\n".join(f"pub(super) const ID_{name}: usize = {index};" for index, name in enumerate(stages))
    meter_source += f"\nconst TRACE_RATE: usize = {sample_rate};\nconst TRACE_CAPACITY: usize = {capacity};\n"
    meter_source += (root / "tools/fang-prof/core_trace.rt").read_text()
    meter_source += """
pub(super) struct Scope {
    meter: &'static Meter,
    sample: Option<Sample>,
    bytes: usize,
    stage: usize,
    trace: Option<TraceStart>,
    completion: Completion,
}

pub(super) fn span(meter: &'static Meter, stage: usize, bytes: usize) -> Scope {
    let sample = meter.begin();
    let trace = begin_trace(sample.ticket);
    Scope { meter, sample: Some(sample), bytes, stage, trace, completion: Completion::Unspecified }
}

impl Scope {
    pub(super) fn set_completion(&mut self, completion: Completion) { self.completion = completion; }
}

impl Drop for Scope {
    fn drop(&mut self) {
        let selected = self.sample.as_ref().map_or(false, |sample| sample.selected);
        let end = if selected || self.trace.is_some() { Instant::try_now().ok() } else { None };
        if let Some(sample) = self.sample.take() { self.meter.finish_at(sample, self.bytes, end); }
        if let Some(trace) = self.trace.take() { finish_trace(self.stage, trace, end, self.bytes, self.completion); }
    }
}

fn print_meter(name: &str, meter: &Meter) {
    let v = meter.totals();
    println!("CORE_STAGE {} {} {} {} {} {} {} {}", name, v.calls, v.selected,
        v.measured, v.missing_clock, v.total_ns, v.max_ns, v.observed_bytes);
}

pub fn profile_deferred_publications() -> usize { DEFERRED_PUBLICATIONS.load(Ordering::Acquire) }

pub fn print_core_profile() {
"""
    meter_source += "\n".join(f'    print_meter("{name.lower()}", &{name});' for name in stages) + "\n"
    meter_source += "\n".join(f'    println!("TRACE_STAGE {index} {name.lower()}");' for index, name in enumerate(stages))
    meter_source += "\n    print_trace();\n}\n"
    (root / "src/profile_meter.rt").write_text(meter_source)
    lib = root / "src/lib.rt"
    lib.write_text(replace_once(lib.read_text(), "mod pool;\n", "mod pool;\nmod profile_meter;\npub use crate::profile_meter::{initialize_core_trace, initialize_core_trace_all, profile_deferred_publications, print_core_profile};\n"))
    fixture = root / "tools/fang-prof/fixture.rt"
    fixture_text = replace_once(fixture.read_text(), "    let instrument = match args.next_bytes() {",
                                "    let mut trace_all = false;\n    let instrument = match args.next_bytes() {")
    fixture_text = replace_once(fixture_text, '        Some(arg) if arg == b"--instrument" => true,',
                                '        Some(arg) if arg == b"--instrument" => true,\n'
                                '        Some(arg) if arg == b"--trace-all" => { trace_all = true; false },')
    fixture_text = replace_once(fixture_text, "    if args.next_bytes().is_some() { return Err(io::ErrorKind::InvalidInput.into()); }",
                                "    if args.next_bytes().is_some() { return Err(io::ErrorKind::InvalidInput.into()); }\n"
                                "    if trace_all { fang::initialize_core_trace_all(); } else { fang::initialize_core_trace(); }")
    fixture_text = replace_once(fixture_text, "0usize.to_le_bytes().to_vec()", "fang::profile_deferred_publications().to_le_bytes().to_vec()")
    fixture.write_text(replace_once(fixture_text, '    Ok(())\n}\n', '    fang::print_core_profile();\n    Ok(())\n}\n'))


def materialize(source, destination, sample_rate=16, capacity=16384):
    trace_config(sample_rate, capacity)
    destination.mkdir(parents=False, exist_ok=False)
    with subprocess.Popen(["git", "-C", str(source), "archive", "--format=tar", "HEAD"],
                          stdout=subprocess.PIPE) as archive:
        with tarfile.open(fileobj=archive.stdout, mode="r|") as tar:
            tar.extractall(destination, filter="data")
        if archive.wait():
            raise RuntimeError("git archive failed")
    transform(destination, sample_rate, capacity)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--sample-rate", type=int, default=16)
    parser.add_argument("--trace-capacity", type=int, default=16384)
    args = parser.parse_args()
    materialize(args.source.resolve(), args.destination.resolve(), args.sample_rate, args.trace_capacity)


if __name__ == "__main__":
    main()
