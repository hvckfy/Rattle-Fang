// Private decoder smoke only: no HTTP, no workload, no benchmark.
package main

import (
	"context"
	"errors"
	"io"
	"os"
	"path/filepath"
	"runtime/trace"
	"sync"
)

const traceCap int64 = 128 << 20

type boundedWriter struct {
	file *os.File
	mu sync.Mutex
	count int64
	failed bool
}

func (w *boundedWriter) Write(p []byte) (int, error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.failed || int64(len(p)) > traceCap-w.count {
		w.failed = true
		return 0, errors.New("bounded smoke trace refused")
	}
	n, err := w.file.Write(p)
	w.count += int64(n)
	if err != nil || n != len(p) {
		w.failed = true
		if err == nil { err = io.ErrShortWrite }
	}
	return n, err
}

func smoke() bool {
	if len(os.Args) != 1 { return false }
	dir := os.Getenv("FANG_DECODER_TRACE_DIR")
	if !filepath.IsAbs(dir) || filepath.Base(dir) != "smoke-private" { return false }
	st, err := os.Lstat(dir)
	if err != nil || !st.IsDir() || st.Mode()&os.ModeSymlink != 0 || st.Mode().Perm() != 0700 {
		return false
	}
	f, err := os.OpenFile(filepath.Join(dir, "trace.bin"), os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil { return false }
	w := &boundedWriter{file:f}
	if trace.Start(w) != nil { _ = f.Close(); return false }
	ctx := context.Background()
	trace.Log(ctx, "fang-decoder-preflight", "begin")
	done := make(chan struct{})
	go func() {
		trace.Log(ctx, "fang-decoder-preflight", "worker")
		close(done)
	}()
	<-done
	trace.Log(ctx, "fang-decoder-preflight", "end")
	trace.Stop()
	w.mu.Lock()
	valid := !w.failed && w.count > 0 && w.count <= traceCap
	w.mu.Unlock()
	syncErr := f.Sync()
	closeErr := f.Close()
	return valid && syncErr == nil && closeErr == nil
}

func main() {
	if !smoke() { os.Exit(1) }
}
