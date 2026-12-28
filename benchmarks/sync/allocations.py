"""GDB batch script for the pinned Linux x86-64 no-inlining binary."""
import gdb


class Request(gdb.Breakpoint):
    def __init__(self, symbol, register):
        super().__init__(f"*'global::extern-{symbol}'", internal=True)
        self.register = register
        self.calls = self.requested = 0

    def stop(self):
        size = int(gdb.parse_and_eval(self.register))
        self.calls += 1
        self.requested += size
        return False


def measure():
    gdb.execute("set print thread-events off")
    gdb.execute("set confirm off")
    gdb.execute("starti", to_string=True)
    marker = gdb.Breakpoint("*'sync_allocations::snapshot'", internal=True)
    gdb.execute("continue", to_string=True)
    if marker.hit_count != 1:
        raise RuntimeError("missing start marker")
    # The calibration case checks both the ABI and the actual requests
    # before the caller accepts any counts from this binary.
    requests = [Request("allocate", "$rdi"), Request("allocate_zeroed", "$rdi"),
                Request("reallocate", "$rdx")]
    gdb.execute("continue", to_string=True)
    if marker.hit_count != 2:
        raise RuntimeError("incomplete allocation window")
    for request in requests:
        request.enabled = False
    gdb.execute("continue", to_string=True)
    if int(gdb.parse_and_eval("$_exitcode")) != 0:
        raise RuntimeError("benchmark failed")
    print("COUNTS", *(v for r in requests for v in (r.calls, r.requested)), flush=True)


measure()
