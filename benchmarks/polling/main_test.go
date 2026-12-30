package main

import (
	"encoding/binary"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"sync/atomic"
	"syscall"
	"testing"
	"time"
)

func socketAddress(address net.Addr) syscall.SockaddrInet4 {
	return syscall.SockaddrInet4{Port: address.(*net.TCPAddr).Port, Addr: [4]byte{127, 0, 0, 1}}
}

// run uses one CPU, so that the test server has another one.
func run(t *testing.T, address net.Addr, load load) result {
	t.Helper()
	cpus, err := allowedCPUs()
	if err != nil {
		t.Fatal(err)
	}
	load.address = socketAddress(address)
	return measure(load, cpus[:1])
}

func plaintextServer(t *testing.T, handle func()) (net.Addr, *atomic.Int32) {
	var accepted atomic.Int32
	server := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "GET" || r.URL.Path != "/plaintext" || r.Host != "127.0.0.1" {
			http.NotFound(w, r)
			return
		}
		handle()
		w.Header().Set("Content-Type", contentType)
		io.WriteString(w, body)
	}))
	server.Config.ConnState = func(_ net.Conn, state http.ConnState) {
		if state == http.StateNew {
			accepted.Add(1)
		}
	}
	server.Start()
	t.Cleanup(server.Close)
	return server.Listener.Addr(), &accepted
}

func TestConnectionPolicies(t *testing.T) {
	for _, tc := range []struct {
		name        string
		load        load
		connections int
	}{
		{"new connections", load{concurrency: 2, perClient: 5, batch: 1}, 10},
		{"reused connections", load{concurrency: 2, perClient: 5, batch: 4}, 4},
		{"new connections at a rate", load{concurrency: 2, perClient: 4, batch: 1, rate: 1000}, 8},
		// The connections of the first client take 4 and 2 requests, those of the second 2 and 4.
		{"reused connections at a rate", load{concurrency: 2, perClient: 6, batch: 4, rate: 1000}, 4},
	} {
		t.Run(tc.name, func(t *testing.T) {
			address, accepted := plaintextServer(t, func() {})
			got := run(t, address, tc.load)
			count := tc.load.concurrency * tc.load.perClient
			if len(got.Errors) != 0 || len(got.LatencyNS) != count || got.Connections != tc.connections ||
				int(accepted.Load()) != tc.connections || slices.Min(got.LatencyNS) <= 0 {
				t.Fatalf("unexpected result: %+v, accepted=%d", got, accepted.Load())
			}
			if tc.load.rate == 0 {
				if len(got.BlockedNS)+len(got.LateNS)+len(got.DialNS)+len(got.ArrivalNS) != 0 || got.CPUNS != 0 {
					t.Fatalf("unexpected details without a rate: %+v", got)
				}
				return
			}
			connects := 0
			for i, latency := range got.LatencyNS {
				if got.BlockedNS[i] < 0 || got.LateNS[i] < 0 || got.BlockedNS[i]+got.LateNS[i]+got.DialNS[i] > latency {
					t.Fatalf("request %d has parts above its latency: %+v", i, got)
				}
				if got.DialNS[i] > 0 {
					connects++
				}
			}
			// A reused connection exists before the schedule starts.
			timed := tc.connections
			if tc.load.batch > 1 {
				timed -= tc.load.concurrency
			}
			if connects != timed || got.CPUNS <= 0 || len(got.ArrivalNS) != 0 {
				t.Fatalf("%d timed connects, want %d: %+v", connects, timed, got)
			}
		})
	}
}

func TestScheduleOffersAConstantRate(t *testing.T) {
	thread := &thread{load: &load{concurrency: 3, rate: 7}}
	previous := int64(-1)
	for request := range 5 {
		for ordinal := range 3 {
			due := thread.dueAt(&client{ordinal: ordinal}, request)
			if want := int64(request*3+ordinal) * 1_000_000_000 / 7; due != want || due <= previous {
				t.Fatalf("request %d of client %d is due at %d, want %d", request, ordinal, due, want)
			}
			previous = due
		}
	}
	thread.load = &load{concurrency: 1024, rate: 1}
	if due := thread.dueAt(&client{ordinal: 1023}, 4095); due != (4096*1024-1)*1_000_000_000 {
		t.Fatalf("unexpected end of the longest schedule: %d", due)
	}
}

func TestRateCountsTheDelayBehindASlowResponse(t *testing.T) {
	const pause = 100 * time.Millisecond
	var requests atomic.Int32
	address, _ := plaintextServer(t, func() {
		if requests.Add(1) == 1 {
			time.Sleep(pause)
		}
	})
	// One client has a request due each millisecond, so the first response delays the next requests.
	got := run(t, address, load{concurrency: 1, perClient: 8, batch: 4, rate: 1000, arrivals: true})
	if len(got.Errors) != 0 || len(got.LatencyNS) != 8 || len(got.ArrivalNS) != 8 {
		t.Fatalf("unexpected result: %+v", got)
	}
	if got.BlockedNS[0] != 0 || got.LatencyNS[0] < pause.Nanoseconds() || got.ArrivalNS[0] < pause.Nanoseconds() {
		t.Fatalf("unexpected first request: %+v", got)
	}
	least := (pause - time.Millisecond).Nanoseconds()
	if got.BlockedNS[1] < least || got.LatencyNS[1] < least || got.ArrivalNS[1] >= least {
		t.Fatalf("the delay behind the first response is hidden or counts for the server: %+v", got)
	}
}

func TestReceiveTimeLeavesOutTheWaitOfTheReader(t *testing.T) {
	const pause = 100 * time.Millisecond
	end, err := startReceiveTimes()
	if err != nil {
		t.Fatal(err)
	}
	defer end()
	listener, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer listener.Close()
	address := socketAddress(listener.Addr())
	fd, err := connect(&address, true)
	if err != nil {
		t.Fatal(err)
	}
	defer syscall.Close(fd)
	server, err := listener.Accept()
	if err != nil {
		t.Fatal(err)
	}
	defer server.Close()
	var socket socket
	var data [8]byte
	if _, _, err := socket.receive(fd, data[:]); err != syscall.EAGAIN {
		t.Fatalf("a receive without data gives %v", err)
	}
	before := time.Now().UnixNano()
	if _, err := server.Write([]byte("abc")); err != nil {
		t.Fatal(err)
	}
	time.Sleep(pause)
	n, control, err := socket.receive(fd, data[:])
	received, ok := receiveTime(control)
	if err != nil || n != 3 || !ok || received < before || received-before >= pause.Nanoseconds() {
		t.Fatalf("got %d bytes, %v, received %d ns after the send, %t", n, err, received-before, ok)
	}
}

func TestReceiveTimeNeedsItsExactMessage(t *testing.T) {
	control := make([]byte, receiveTimeSize)
	binary.NativeEndian.PutUint64(control, receiveTimeSize)
	binary.NativeEndian.PutUint32(control[8:], syscall.SOL_SOCKET)
	binary.NativeEndian.PutUint32(control[12:], syscall.SCM_TIMESTAMPNS)
	binary.NativeEndian.PutUint64(control[16:], 3)
	binary.NativeEndian.PutUint64(control[24:], 7)
	if got, ok := receiveTime(control); !ok || got != 3_000_000_007 {
		t.Fatalf("got %d, %t", got, ok)
	}
	for _, at := range []int{0, 8, 12} {
		wrong := slices.Clone(control)
		wrong[at]++
		if _, ok := receiveTime(wrong); ok {
			t.Fatalf("a wrong byte %d is accepted", at)
		}
	}
	if _, ok := receiveTime(control[:receiveTimeSize-8]); ok {
		t.Fatal("a short message is accepted")
	}
	if _, ok := receiveTime(nil); ok {
		t.Fatal("a missing message is accepted")
	}
}

const good = "HTTP/1.1 200 OK\r\ncontent-type: text/plain; charset=utf-8\r\ncontent-length: 13\r\n\r\nHello, World!"

func TestCompleteChecksTheWholeResponse(t *testing.T) {
	closing := strings.Replace(good, "\r\n\r\n", "\r\nConnection: close\r\n\r\n", 1)
	for _, tc := range []struct {
		name, data string
		closing    bool
	}{{"open", good, false}, {"closing", closing, true}, {"other fields", strings.Replace(good, "\r\n\r\n", "\r\ndate: x\r\n\r\n", 1), false}} {
		if done, err := complete([]byte(tc.data), tc.closing); !done || err != nil {
			t.Fatalf("%s: %t, %v", tc.name, done, err)
		}
		for end := range tc.data {
			if done, err := complete([]byte(tc.data[:end]), tc.closing); done || err != nil {
				t.Fatalf("%s: the first %d bytes give %t, %v", tc.name, end, done, err)
			}
		}
	}
	for name, data := range map[string]string{
		"status":          strings.Replace(good, "200 OK", "500 No", 1),
		"version":         strings.Replace(good, "HTTP/1.1", "HTTP/1.0", 1),
		"type":            strings.Replace(good, "text/plain", "text/other", 1),
		"length":          strings.Replace(good, ": 13", ": 14", 1),
		"no length":       strings.Replace(good, "content-length: 13", "x: y", 1),
		"second length":   strings.Replace(good, "\r\n\r\n", "\r\ncontent-length: 13\r\n\r\n", 1),
		"transfer coding": strings.Replace(good, "\r\n\r\n", "\r\ntransfer-encoding: chunked\r\n\r\n", 1),
		"body":            strings.Replace(good, "World", "world", 1),
		"more data":       good + "x",
		"early close":     closing,
	} {
		if done, err := complete([]byte(data), false); done || err == nil {
			t.Fatalf("%s: %t, %v", name, done, err)
		}
	}
	if done, err := complete([]byte(good), true); done || err == nil {
		t.Fatal("a missing close is accepted")
	}
}

func TestAClientStopsAtItsFirstError(t *testing.T) {
	address, _ := plaintextServer(t, func() { panic(http.ErrAbortHandler) })
	for _, rate := range []int{0, 1000} {
		got := run(t, address, load{concurrency: 2, perClient: 3, batch: 4, rate: rate, arrivals: true})
		if len(got.Errors) != 2 || len(got.LatencyNS) != 0 || got.Connections != 2 {
			t.Fatalf("unexpected result: %+v", got)
		}
	}
	listener, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	unused := listener.Addr()
	listener.Close()
	for _, batch := range []int{1, 4} {
		got := run(t, unused, load{concurrency: 2, perClient: 3, batch: batch, rate: 1000})
		if len(got.Errors) != 2 || len(got.LatencyNS) != 0 || got.Connections != 0 {
			t.Fatalf("unexpected result: %+v", got)
		}
	}
}
