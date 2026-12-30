"""Mutate one production WebSocket input rule and require its named proof failure."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[2]
# Module, function, expected return clause, original and replacement.
CASES = [
    ("ws_header", None, None, "offset >= input.len()", "input.len() <= offset"),
    ("ws_header", "append", "cursor", "position >= header.len()", "position >= 13"),
    ("ws_header", "append", "prefix", "*used = offset + 1;", "*used = offset;"),
    ("ws_header", "append", "prefix", "header[position] = input[offset];", "header[position] = 0;"),
    ("ws_payload", "prefix", "window", "*used += count;", "*used += 0;"),
    ("ws_payload", "impl-Mask-decode", "offset", "match offset % 4", "match offset % 3"),
    ("ws_payload", "impl-Mask-decode", "offset", "byte ^ key", "byte | key"),
    ("websocket", "impl-Decoder-feed", "partial", "        Ok((used, None))\n    }",
        "        self.header_count = 0;\n        Ok((used, None))\n    }"),
    ("websocket", "impl-Decoder-feed", "starting", "self.frame(header, input, used)", "self.frame(header, input, 1)"),
    ("websocket", "impl-Decoder-feed", "starting", "self.messages.begin(header.opcode, &mut self.utf8)?;",
        "{ self.messages.begin(header.opcode, &mut self.utf8)?; false };"),
    ("websocket", "impl-Decoder-feed", "resumed", "return self.frame(header, input, 0);",
        "if input.is_empty() { return Err(FrameError::Protocol); } return self.frame(header, input, 0);"),
    ("websocket", "impl-Decoder-frame", "rejection", "let mut used = start;",
        "if !self.payload.is_empty() { return Err(FrameError::Protocol); }\n        let mut used = start;"),
    ("websocket", "impl-Decoder-frame", "prefix", "Ok((used, Some(event)))", "Ok((0, Some(event)))"),
    ("websocket", "impl-Decoder-frame", "prefix", "Ok((used, Some(event)))", "Ok((input.len(), Some(event)))"),
    ("websocket", "impl-Decoder-frame", "delivered", "Ok(event) => Ok((used, Some(event)))",
        "Ok(_) => Ok((used, Some(FrameEvent::Pending)))"),
    ("websocket", "impl-Decoder-frame", "delivered",
        "header.mask, bytes, self.text_frame, &mut self.utf8", "header.mask, bytes, false, &mut self.utf8"),
    ("websocket", "impl-Messages-begin", "transition",
        "Some((DataKind::Text, _)) => Ok(true)", "Some((DataKind::Text, _)) => Ok(false)"),
    ("websocket", "impl-Messages-begin", "transition",
        "None => Err(FrameError::Protocol),", "None => Ok(false),"),
    ("websocket", "impl-Messages-begin", "transition",
        "if self.pending.is_some() { return Err(FrameError::Protocol); }\n                *state",
        "*state"),
    ("websocket", "impl-Messages-begin", "transition", "*state = Utf8State::new();", ""),
    ("websocket", "impl-Messages-push", "assembly",
        "payload.len() > FRAME_LIMIT - bytes.len()", "payload.len() >= FRAME_LIMIT - bytes.len()"),
    ("websocket", "impl-Messages-push", "assembly",
        "self.pending = Some((kind, bytes));", "self.pending = Some((DataKind::Binary, bytes));"),
    ("websocket", "impl-Messages-push", "assembly", "self.pending = None;", ""),
    ("websocket", "impl-Messages-push", "assembly",
        "9 => Ok(FrameEvent::Ping(payload)),", "9 => { self.pending = None; Ok(FrameEvent::Ping(payload)) },"),
    ("websocket", "impl-Messages-push", "assembly",
        "bytes.extend_from_slice(&payload);", ""),
    ("websocket", "complete_message", "scalar", "std::str::from_utf8(&bytes).is_err()", "bytes.is_empty()"),
    ("ws_utf8", "impl-Utf8State-push", "scalar", "byte < 0xc2", "byte < 0xc0"),
    ("ws_utf8", "impl-Utf8State-push", "scalar", "byte > 0xf4", "byte > 0xf5"),
    ("ws_utf8", "impl-Utf8State-push", "scalar", "self.left -= 1;", "self.left -= 0;"),
    ("ws_utf8", "continuation", "scalar", "0xa0", "0x9f"),
    ("ws_utf8", "continuation", "scalar", "0x9f", "0xa0"),
    ("ws_utf8", "continuation", "scalar", "0x90", "0x8f"),
    ("ws_utf8", "continuation", "scalar", "0x8f", "0x90"),
    ("ws_utf8", "impl-Utf8State-complete", "scalar", "self.left == 0\n", "self.left <= 1\n"),
]


def check(work, module, method, clause):
    result = subprocess.run(
        ["bazel", "build", "--color=no", "--sandbox_default_allow_network=false",
         "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"], "//:fang"],
        cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    if result.returncode == 0:
        if method is not None:
            raise SystemExit(f"Defect accepted in {module}-{method}")
        print("Equivalent guard accepted")
        return
    if result.returncode == 1 and method is not None:
        expected = f"error: `{module}-{method}` has goals that its tactic doesn't prove"
        errors = re.findall(r"^error: .*", result.stdout, re.MULTILINE)
        matches = re.findall("^" + re.escape(expected) + r"\n +--> src/" + re.escape(module)
                             + r"\.rt:\d+:\d+$", result.stdout, re.MULTILINE)
        goal = re.search(r"\breturns\S*-clause-" + re.escape(clause) + r"\b", result.stdout)
        failures = [line for line in result.stdout.splitlines()
                    if line.startswith("ERROR: ") and line != "ERROR: Build did NOT complete successfully"]
        if (matches and len(matches) == len(errors) and goal and failures
                and all("error executing RattleTheorem command" in line for line in failures)):
            print(matches[0])
            print("Rejected at", goal.group())
            return
    print(result.stdout)
    raise SystemExit("Unexpected proof diagnostic or build failure")


def main():
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        for name in (".bazelversion", "BUILD.bazel", "MODULE.bazel"):
            shutil.copyfile(ROOT / name, work / name)
        for name in ("src", "proofs", "specs"):
            shutil.copytree(ROOT / name, work / name)
        for module, method, clause, before, after in CASES:
            source = work / "src" / f"{module}.rt"
            original = source.read_text()
            if original.count(before) != 1:
                raise SystemExit(f"Expected one occurrence of {before!r} in {source.name}")
            print(f"{module}-{method or 'control'}: {before!r} -> {after!r}", flush=True)
            source.write_text(original.replace(before, after))
            check(work, module, method, clause)
            source.write_text(original)


if __name__ == "__main__":
    main()
