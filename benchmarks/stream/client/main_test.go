package main

import (
	"bufio"
	"bytes"
	"net"
	"strings"
	"testing"
	"time"
)

// serve answers each connection with script, which gets the connection after a whole request has arrived.
func serve(t *testing.T, script func(conn net.Conn, ordinal int, next func() bool)) string {
	t.Helper()
	listener, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { listener.Close() })
	go func() {
		for ordinal := 0; ; ordinal++ {
			conn, err := listener.Accept()
			if err != nil {
				return
			}
			go func(ordinal int) {
				defer conn.Close()
				reader := bufio.NewReader(conn)
				next := func() bool {
					for {
						line, err := reader.ReadString('\n')
						if err != nil {
							return false
						}
						if line == "\r\n" {
							return true
						}
					}
				}
				if next() {
					script(conn, ordinal, next)
				}
			}(ordinal)
		}
	}()
	return listener.Addr().String()
}

func wire(t *testing.T, name string) []byte {
	t.Helper()
	made, known := lookup(name)
	if !known {
		t.Fatal(name)
	}
	return bytes.Clone(made.wantEnd)
}

func run(t *testing.T, address, name string, clients, requests, batch int, timeout time.Duration) result {
	t.Helper()
	calls := ""
	out, err := measure(address, name, clients, requests, batch, timeout, reading{size: 65536}, func() { calls += "a" }, func() { calls += "d" })
	if err != nil {
		t.Fatal(err)
	}
	if calls != "ad" {
		t.Fatalf("await and done were called as %q", calls)
	}
	failed := 0
	for _, count := range out.Errors {
		failed += count
	}
	if out.Completed+failed+out.Unattempted != out.OfferedRequests || len(out.LatencyNS) != out.Completed {
		t.Fatalf("the counts do not add up: %+v", out)
	}
	return out
}

// The bytes, written out by hand and not with the code under test.
func TestWorkloadsHaveTheDefinedBytes(t *testing.T) {
	sixteen := "0123456789abcdef"
	long := sixteen + sixteen + sixteen + sixteen
	for name, unit := range map[string]string{
		"raw":   "40\r\n" + long + "\r\n",
		"lines": "35\r\ndata: first line\ndata: second line\ndata: third line\n\n\r\n",
		"long":  "408\r\ndata: " + strings.Repeat(long, 16) + "\n\n\r\n",
		"slow":  "408\r\ndata: " + strings.Repeat(long, 16) + "\n\n\r\n",
	} {
		count := 512
		if name == "slow" {
			count = 8192
		}
		got := string(wire(t, name))
		head, body, _ := strings.Cut(got, "\r\n\r\n")
		kind := "\r\nContent-Type: text/event-stream"
		if name == "raw" {
			kind = ""
		}
		if head != "HTTP/1.1 200 OK\r\nConnection: close"+kind+"\r\nTransfer-Encoding: chunked" {
			t.Errorf("%s: head %q", name, head)
		}
		rest, ended := strings.CutSuffix(body, "0\r\n\r\n")
		if !ended || strings.Count(rest, unit) != count || strings.ReplaceAll(rest, unit, "") != "" {
			t.Errorf("%s: the body is not %d units and the end", name, count)
		}
	}
	if _, known := lookup("json"); known {
		t.Error("an unknown workload is accepted")
	}
}

func TestExactStreamsPassInAnySplit(t *testing.T) {
	for _, name := range []string{"raw", "lines", "long"} {
		want := wire(t, name)
		for _, first := range []int{1, 20, 90, 119, 120, 121, len(want) - 1, len(want)} {
			address := serve(t, func(conn net.Conn, _ int, _ func() bool) {
				conn.Write(want[:first])
				time.Sleep(2 * time.Millisecond)
				conn.Write(want[first:])
			})
			out := run(t, address, name, 2, 3, 1, 5*time.Second)
			if out.Completed != 6 || out.ReceivedUnits != 6*512 || out.OfferedUnits != 6*512 || out.Connections != 6 || len(out.Errors) != 0 {
				t.Errorf("%s split at %d: %+v", name, first, out)
			}
			if out.ElapsedNS <= 0 || out.BytesPerResponse != len(want) {
				t.Errorf("%s: %+v", name, out)
			}
		}
	}
}

func TestEveryWrongStreamIsNamed(t *testing.T) {
	want := wire(t, "raw")
	made, _ := lookup("raw")
	flip := func(at int) []byte {
		changed := bytes.Clone(want)
		changed[at] ^= 1
		return changed
	}
	ending := len(want) - len("0\r\n\r\n")
	for name, test := range map[string]struct {
		sent  []byte
		kind  string
		least int // So many whole units arrived at least,
		most  int // and at most.
	}{
		"nothing":             {nil, "early end", 0, 0},
		"half a head":         {want[:30], "early end", 0, 0},
		"one unit too few":    {append(bytes.Clone(want[:ending-made.unit]), "0\r\n\r\n"...), "wrong bytes", 0, 511},
		"no terminal chunk":   {want[:ending], "early end", 512, 512},
		"half the last chunk": {want[:len(want)-1], "early end", 512, 512},
		"one unit too many":   {append(bytes.Clone(want[:ending]), want[ending-made.unit:]...), "wrong bytes", 0, 512},
		"one byte after it":   {append(bytes.Clone(want), 'x'), "bytes after the end", 512, 512},
		"a second response":   {append(bytes.Clone(want), want...), "bytes after the end", 0, 512},
		"wrong status":        {flip(9), "wrong bytes", 0, 0},
		"wrong first size":    {flip(made.head), "wrong bytes", 0, 0},
		"wrong payload byte":  {flip(made.head + 10), "wrong bytes", 0, 0},
		"wrong last byte":     {flip(len(want) - 1), "wrong bytes", 0, 512},
	} {
		address := serve(t, func(conn net.Conn, _ int, _ func() bool) { conn.Write(test.sent) })
		out := run(t, address, "raw", 1, 1, 1, 5*time.Second)
		if len(out.Errors) != 1 || out.Errors[test.kind] != 1 || out.Completed != 0 || out.ReceivedUnits < test.least || out.ReceivedUnits > test.most {
			t.Errorf("%s: %+v", name, out)
		}
	}
}

func TestConnectionFailuresAreNamed(t *testing.T) {
	want := wire(t, "raw")
	reset := serve(t, func(conn net.Conn, _ int, _ func() bool) {
		conn.Write(want[:1000])
		time.Sleep(20 * time.Millisecond)
		conn.(*net.TCPConn).SetLinger(0)
	})
	if out := run(t, reset, "raw", 1, 1, 1, 5*time.Second); out.Errors["reset"] != 1 || out.ReceivedUnits == 0 {
		t.Errorf("reset: %+v", out)
	}
	silent := serve(t, func(conn net.Conn, _ int, _ func() bool) {
		conn.Write(want)
		time.Sleep(400 * time.Millisecond)
	})
	if out := run(t, silent, "raw", 1, 1, 1, 100*time.Millisecond); out.Errors["timeout"] != 1 || out.ReceivedUnits != 512 {
		t.Errorf("no end after the last chunk: %+v", out)
	}
	listener, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	listener.Close()
	if out := run(t, listener.Addr().String(), "raw", 1, 1, 1, time.Second); out.Errors["refused"] != 1 || out.Connections != 0 {
		t.Errorf("refused: %+v", out)
	}
}

func TestOneFailureCancelsTheOthers(t *testing.T) {
	want := wire(t, "raw")
	address := serve(t, func(conn net.Conn, ordinal int, _ func() bool) {
		if ordinal == 3 {
			time.Sleep(50 * time.Millisecond)
			conn.Write([]byte("no"))
			return
		}
		conn.Write(want[:2000])
		time.Sleep(3 * time.Second)
	})
	start := time.Now()
	out := run(t, address, "raw", 4, 5, 1, 10*time.Second)
	if out.Errors["wrong bytes"] != 1 || out.Errors["cancelled"] != 3 || out.Unattempted != 16 || time.Since(start) > 2*time.Second {
		t.Errorf("%+v after %v", out, time.Since(start))
	}
}

func TestPlainRequestsReuseTheirConnections(t *testing.T) {
	made, _ := lookup("plaintext")
	answer := func(first []byte) string {
		return serve(t, func(conn net.Conn, _ int, next func() bool) {
			conn.Write(first)
			for i := 2; i < 4 && next(); i++ {
				conn.Write(made.want)
			}
			if next() {
				conn.Write(made.wantEnd)
			}
		})
	}
	out := run(t, answer(made.want), "plaintext", 2, 8, 4, 5*time.Second)
	if out.Completed != 16 || out.Connections != 4 || out.OfferedUnits != 0 || out.ReceivedUnits != 0 || len(out.Errors) != 0 {
		t.Errorf("%+v", out)
	}
	// The end of the connection belongs to the last answer only.
	if out = run(t, answer(made.wantEnd), "plaintext", 1, 4, 4, 5*time.Second); out.Errors["wrong bytes"] != 1 {
		t.Errorf("%+v", out)
	}
}

func TestImpossibleLoadsAreRefused(t *testing.T) {
	for _, test := range []struct {
		name                     string
		clients, requests, batch int
	}{{"json", 1, 1, 1}, {"raw", 0, 1, 1}, {"raw", 1, 0, 1}, {"raw", 1, 1, 0}, {"raw", 1, 2, 2}} {
		if _, err := measure("127.0.0.1:1", test.name, test.clients, test.requests, test.batch, time.Second, reading{size: 65536}, func() {}, func() {}); err == nil {
			t.Errorf("%+v is accepted", test)
		}
	}
	for _, how := range []reading{{}, {size: 1, pause: -1}, {size: 1, receive: -1}} {
		if _, err := measure("127.0.0.1:1", "raw", 1, 1, 1, time.Second, how, func() {}, func() {}); err == nil {
			t.Errorf("%+v is accepted", how)
		}
	}
}

func TestASlowReaderPausesAndStillComparesEverything(t *testing.T) {
	want := wire(t, "raw")
	slow := reading{size: 4096, pause: 2 * time.Millisecond, receive: 8192}
	for name, test := range map[string]struct {
		sent      []byte
		completed int
	}{"exact": {want, 2}, "extra": {append(bytes.Clone(want), 'x'), 0}} {
		address := serve(t, func(conn net.Conn, _ int, _ func() bool) { conn.Write(test.sent) })
		out, err := measure(address, "raw", 2, 1, 1, 5*time.Second, slow, func() {}, func() {})
		if err != nil || out.Completed != test.completed || out.ReadBytes != 4096 || out.PauseNS != 2000000 || out.ReceiveBuffer != 8192 {
			t.Errorf("%s: %+v, %v", name, out, err)
		}
		// Each read returns at most 4,096 bytes, so the pauses alone take this long.
		least := time.Duration(len(want)/slow.size) * slow.pause
		if test.completed > 0 && time.Duration(out.LatencyNS[0]) < least {
			t.Errorf("%s: %v is less than its pauses, %v", name, time.Duration(out.LatencyNS[0]), least)
		}
	}
}
