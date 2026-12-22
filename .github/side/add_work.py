"""Give fang_server a `--work` option: every 16th plaintext request computes for about 1 ms."""
import sys
from pathlib import Path
path = Path(sys.argv[1]); source = path.read_text()
for old, new in (
    ("use std::sync::atomic::{AtomicBool, Ordering};", "use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};"),
    ("    let mut mixed = false;\n", "    let mut mixed = false;\n    let mut work = false;\n"),
    ('        if option == b"--backlog=128" && !backlog_set {', '        if option == b"--work" && !work {\n            work = true;\n        } else if option == b"--backlog=128" && !backlog_set {'),
    ('        app.get(b"/plaintext", |_, _| Response::text("Hello, World!"))?;\n', '''        if work {
            let turn = AtomicUsize::new(0);
            app.get(b"/plaintext", move |_, _| {
                let mut mixed = 1u64;
                if turn.fetch_add(1, Ordering::Relaxed) % 16 == 0 {
                    for round in 0..1_000_000u64 { mixed = std::hint::black_box(mixed.wrapping_mul(31).wrapping_add(round)); }
                }
                Response::text("Hello, World!")
            })?;
        } else {
            app.get(b"/plaintext", |_, _| Response::text("Hello, World!"))?;
        }
'''),
):
    assert source.count(old) == 1, old
    source = source.replace(old, new)
path.write_text(source)
