"""Give fang_server a `--queue=N` option, which sets the number of slots beyond the workers."""
import sys
from pathlib import Path
path = Path(sys.argv[1]); source = path.read_text()
for old, new in (
    ("    let mut mixed = false;\n", "    let mut mixed = false;\n    let mut queue = 1024;\n"),
    ('        if option == b"--backlog=128" && !backlog_set {', '        if option == b"--queue=64" {\n            queue = 64;\n        } else if option == b"--queue=256" {\n            queue = 256;\n        } else if option == b"--backlog=128" && !backlog_set {'),
    ("ConcurrentConfig { workers, queue_capacity: 1024,", "ConcurrentConfig { workers, queue_capacity: queue,"),
):
    assert source.count(old) == 1, old
    source = source.replace(old, new)
path.write_text(source)
