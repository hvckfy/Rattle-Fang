package main

import (
	"bufio"
	"errors"
	"io"
	"net"
	"net/http"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"testing/synctest"
	"time"
)

func TestReconnectOrdinals(t *testing.T) {
	var reconnects [64]int
	for i := range 1024 {
		if got := schedule(i, "aligned"); got != [4]int{16, 16, 16, 16} {
			t.Fatalf("worker %d aligned %v", i, got)
		}
		got := schedule(i, "shifted")
		first := 8 + i%16
		if i%32 == 16 {
			first = 24
		}
		if got != [4]int{first, 16, 16, 32 - first} {
			t.Fatalf("worker %d shifted %v", i, got)
		}
		ordinal := 0
		for _, n := range got[:3] {
			ordinal += n
			reconnects[ordinal]++
		}
	}
	for i, n := range reconnects {
		want := 64
		if i < 8 || i > 56 {
			want = 0
		} else if i == 8 || i == 56 {
			want = 32
		}
		if n != want {
			t.Fatalf("request %d has %d reconnects, want %d", i, n, want)
		}
	}
}

const (
	address = "127.0.0.1:1234"
	reply   = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 27\r\n\r\n" +
		`{"message":"Hello, World!"}`
)

// A nonempty failure replaces the reply to request n before the socket's
// expected close. The peer checks the actual wire, independently of the trace.
func socket(t *testing.T, peers *sync.WaitGroup, n int, failure string) net.Conn {
	client, peer := net.Pipe()
	peers.Go(func() {
		defer peer.Close()
		peer.SetDeadline(time.Now().Add(5 * time.Second))
		reader := bufio.NewReader(peer)
		for i := 1; i <= n; i++ {
			r, err := http.ReadRequest(reader)
			if err != nil {
				t.Errorf("request %d: %v", i, err)
				return
			}
			closeAfter := i == n && failure == ""
			if r.Method != "GET" || r.RequestURI != "/json" || r.Proto != "HTTP/1.1" ||
				r.Host != address || r.Close != closeAfter || r.ContentLength != 0 {
				t.Errorf("wrong request %d/%d: %+v", i, n, r)
				return
			}
			response := reply
			if closeAfter {
				response = strings.Replace(reply, "200 OK", "200 OK\r\nConnection: close", 1)
			} else if i == n {
				response = failure
			}
			if _, err := io.WriteString(peer, response); err != nil {
				t.Error(err)
				return
			}
		}
		if _, err := reader.ReadByte(); err != io.EOF {
			t.Errorf("expected client close, got %v", err)
		}
	})
	return client
}

func TestWireAndTrace(t *testing.T) {
	for _, open := range []string{"inline", "preopen"} {
		for _, mode := range []string{"aligned", "shifted"} {
			for _, trace := range []bool{false, true} {
				sizes := []int{16, 16, 16, 16}
				if mode == "shifted" {
					sizes = []int{8, 16, 16, 24}
				}
				var peers sync.WaitGroup
				calls := 0
				dial := func(network, host string, limit time.Duration) (net.Conn, error) {
					if network != "tcp4" || host != address || limit != 8*time.Second || calls >= 4 {
						return nil, errors.New("unexpected dial")
					}
					calls++
					return socket(t, &peers, sizes[calls-1], ""), nil
				}
				got := measure(address, dial, 1, open, mode, trace)
				peers.Wait()
				if calls != 4 || got.DialAttempts != 4 || got.Connections != 4 || len(got.Errors) != 0 ||
					len(got.LatencyNS) != 64 || !slices.Equal(got.Segments[0], sizes) ||
					got.Open != open || got.Reconnect != mode || (got.SetupNS > 0) != (open == "preopen") ||
					(len(got.Workers) != 0) != trace {
					t.Fatalf("unexpected result %+v", got)
				}
				if trace {
					checkTrace(t, got, sizes)
				}
			}
		}
	}
}

func checkTrace(t *testing.T, got result, sizes []int) {
	t.Helper()
	w := got.Workers[0]
	if w.ReadyNS > -got.SetupNS || w.ReleasedNS < 0 || w.StartedNS < w.ReleasedNS ||
		w.CompletedNS > got.ElapsedNS || len(w.Requests) != 64 {
		t.Fatalf("unexpected worker timeline %+v", w)
	}
	if got.Open == "preopen" {
		if w.PreopenStartNS == nil || w.PreopenEndNS == nil || *w.PreopenStartNS < -got.SetupNS ||
			*w.PreopenEndNS < *w.PreopenStartNS || *w.PreopenEndNS > 0 {
			t.Fatal("preopen outside setup")
		}
	} else if w.PreopenStartNS != nil || w.PreopenEndNS != nil {
		t.Fatal("unexpected preopen")
	}
	k, previous := 0, w.StartedNS
	for _, size := range sizes {
		for i := range size {
			r := w.Requests[k]
			dial := i == 0 && (k > 0 || got.Open == "inline")
			if (r.DialStartNS != nil) != dial || (r.DialEndNS != nil) != dial ||
				(dial && (*r.DialStartNS < r.StartNS || *r.DialEndNS < *r.DialStartNS || *r.DialEndNS > r.ExchangeNS)) ||
				r.StartNS < previous || r.ExchangeNS < r.StartNS || r.FirstByteNS == nil ||
				*r.FirstByteNS < r.ExchangeNS || *r.FirstByteNS > r.ValidatedNS ||
				r.ValidatedNS-r.StartNS != got.LatencyNS[k] {
				t.Fatalf("unexpected request %d timeline %+v", k, r)
			}
			previous = r.ValidatedNS
			if i == size-1 {
				if r.CloseStartNS < previous || r.CloseEndNS < r.CloseStartNS {
					t.Fatalf("invalid close at %d", k)
				}
				previous = r.CloseEndNS
			} else if r.CloseStartNS != 0 || r.CloseEndNS != 0 {
				t.Fatalf("unexpected close at %d", k)
			}
			k++
		}
	}
	if previous > w.CompletedNS {
		t.Fatal("worker returned before close")
	}
}

func TestPreopenWaitsEvenForFailedDial(t *testing.T) {
	// Virtual time advances only after the successful worker blocks.
	synctest.Test(t, func(t *testing.T) {
		var peers sync.WaitGroup
		var calls atomic.Int32
		begin := time.Now()
		dial := func(string, string, time.Duration) (net.Conn, error) {
			switch calls.Add(1) {
			case 1:
				time.Sleep(time.Second)
				return nil, errors.New("preopen failed")
			case 2:
				client, peer := net.Pipe()
				peers.Go(func() {
					defer peer.Close()
					if _, err := http.ReadRequest(bufio.NewReader(peer)); err != nil {
						t.Error(err)
					}
					if time.Since(begin) < time.Second {
						t.Error("HTTP arrived before the other dial finished")
					}
				})
				return client, nil
			default:
				return nil, errors.New("unexpected retry")
			}
		}
		got := measure(address, dial, 2, "preopen", "aligned", true)
		peers.Wait()
		if calls.Load() != 2 || got.DialAttempts != 2 || got.Connections != 1 ||
			got.SetupNS != time.Second.Nanoseconds() || len(got.Errors) != 2 ||
			got.PreopenErrors != 1 || len(got.LatencyNS) != 0 {
			t.Fatalf("unexpected failed sample %+v", got)
		}
		for i, w := range got.Workers {
			if w.ReadyNS > -got.SetupNS || w.PreopenStartNS == nil || w.PreopenEndNS == nil ||
				*w.PreopenStartNS != -got.SetupNS || *w.PreopenEndNS > 0 {
				t.Fatalf("unexpected barrier timing %+v", w)
			}
			want := []int{0}
			if *w.PreopenEndNS == 0 { // The delayed dial failed before acquiring a socket.
				want = []int{}
			}
			if got.Segments[i] == nil || !slices.Equal(got.Segments[i], want) {
				t.Fatalf("worker %d has segments %v, want %v", i, got.Segments[i], want)
			}
		}
	})
}

type failedClose struct{ net.Conn }

func (c failedClose) Close() error {
	c.Conn.Close()
	return errors.New("close failed")
}

func TestPartialSocketAndFailedClose(t *testing.T) {
	for _, wrong := range []string{
		strings.Replace(reply, "HTTP/1.1", "HTTP/1.0", 1),
		strings.Replace(reply, "200 OK", "404 Missing", 1),
		strings.Replace(reply, "application/json", "text/plain", 1),
		strings.Replace(reply, "27", "26", 1),
		strings.Replace(reply, "Hello", "Wrong", 1),
		strings.Replace(reply, "200 OK", "200 OK\r\nConnection: close", 1),
	} {
		var peers sync.WaitGroup
		dial := func(string, string, time.Duration) (net.Conn, error) {
			return failedClose{socket(t, &peers, 2, wrong)}, nil
		}
		got := measure(address, dial, 1, "inline", "aligned", true)
		peers.Wait()
		if got.DialAttempts != 1 || got.Connections != 1 || !slices.Equal(got.Segments[0], []int{1}) ||
			len(got.LatencyNS) != 1 || len(got.Workers[0].Requests) != 1 ||
			got.CloseErrors != 1 || len(got.Errors) != 2 {
			t.Fatalf("unexpected result %+v for %q", got, wrong)
		}
	}
}

func TestFailedReconnect(t *testing.T) {
	var peers sync.WaitGroup
	calls := 0
	dial := func(string, string, time.Duration) (net.Conn, error) {
		calls++
		if calls == 1 {
			return socket(t, &peers, 8, ""), nil
		}
		return nil, errors.New("reconnect failed")
	}
	got := measure(address, dial, 1, "preopen", "shifted", false)
	peers.Wait()
	if calls != 2 || got.DialAttempts != 2 || got.Connections != 1 || !slices.Equal(got.Segments[0], []int{8}) ||
		len(got.LatencyNS) != 8 || got.PreopenErrors != 0 || len(got.Errors) != 1 {
		t.Fatalf("unexpected result %+v", got)
	}
}
