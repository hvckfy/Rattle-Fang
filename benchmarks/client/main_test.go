package main

import (
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"
	"time"
)

func TestMeasureConnectionPolicies(t *testing.T) {
	for _, tc := range []struct {
		name        string
		workload    string
		batch       int
		connections int
	}{{"new plaintext", "plaintext", 1, 10}, {"reuse JSON", "json", 4, 4}} {
		t.Run(tc.name, func(t *testing.T) {
			want, ok := lookup(tc.workload)
			if !ok {
				t.Fatal("invalid test workload")
			}
			var accepted atomic.Int32
			server := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Method != "GET" || r.URL.Path != want.path {
					http.NotFound(w, r)
					return
				}
				w.Header().Set("Content-Type", want.contentType)
				io.WriteString(w, want.body)
			}))
			server.Config.ConnState = func(_ net.Conn, state http.ConnState) {
				if state == http.StateNew {
					accepted.Add(1)
				}
			}
			server.Start()
			defer server.Close()
			plain := measure(server.Listener.Addr().String(), want, 2, 5, tc.batch, false, 0)
			if len(plain.LatencyNS) != 10 || len(plain.Workers) != 0 || len(plain.Errors) != 0 ||
				plain.Connections != tc.connections || int(accepted.Load()) != tc.connections {
				t.Fatalf("unexpected untraced result: %+v, accepted=%d", plain, accepted.Load())
			}
			got := measure(server.Listener.Addr().String(), want, 2, 5, tc.batch, true, time.Millisecond)
			if len(got.LatencyNS) != 10 || len(got.Errors) != 0 ||
				got.Connections != tc.connections || int(accepted.Load()) != 2*tc.connections {
				t.Fatalf("unexpected result: %+v, accepted=%d", got, accepted.Load())
			}
			if len(got.Workers) != 2 {
				t.Fatal("missing worker timelines")
			}
			for i, w := range got.Workers {
				if len(w.Requests) != 5 || w.ReadyNS > 0 || w.ReleasedNS < 0 ||
					w.StartedNS < w.ReleasedNS || w.StartedNS < int64(i)*time.Millisecond.Nanoseconds() ||
					w.CompletedNS > got.ElapsedNS {
					t.Fatalf("unexpected worker timeline: %+v", w)
				}
				prev := w.StartedNS
				for j, r := range w.Requests {
					hasDial := r.DialStartNS != nil && r.DialEndNS != nil
					hasFirstByte := r.FirstByteNS != nil
					if r.StartNS < prev || r.ExchangeNS < r.StartNS || r.ValidatedNS < r.ExchangeNS ||
						!hasFirstByte || *r.FirstByteNS < r.ExchangeNS || *r.FirstByteNS > r.ValidatedNS ||
						r.ValidatedNS-r.StartNS != got.LatencyNS[i*5+j] ||
						(j%tc.batch == 0) != hasDial ||
						(hasDial && (*r.DialStartNS < r.StartNS || *r.DialEndNS < *r.DialStartNS ||
							*r.DialEndNS > r.ExchangeNS)) ||
						((j+1)%tc.batch == 0 || j == 4) != (r.CloseEndNS != 0) {
						t.Fatalf("unexpected request timeline: %+v", r)
					}
					prev = r.ValidatedNS
					if r.CloseEndNS != 0 {
						if r.CloseStartNS < prev || r.CloseEndNS < r.CloseStartNS {
							t.Fatalf("unexpected socket close: %+v", r)
						}
						prev = r.CloseEndNS
					}
				}
				if prev > w.CompletedNS {
					t.Fatal("worker completed before its last socket close")
				}
			}
		})
	}
}

func TestMeasureRejectsWrongBody(t *testing.T) {
	want, ok := lookup("plaintext")
	if !ok {
		t.Fatal("invalid test workload")
	}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", want.contentType)
		io.WriteString(w, "Wrong, World!")
	}))
	defer server.Close()
	got := measure(server.Listener.Addr().String(), want, 1, 2, 1, false, 0)
	if len(got.Workers) != 0 || len(got.LatencyNS) != 0 || len(got.Errors) != 1 {
		t.Fatalf("unexpected result: %+v", got)
	}
}

func TestMixedMeasureAlternatesAndSeparatesLatency(t *testing.T) {
	fast, _ := lookup("plaintext")
	waiting, _ := lookup("json")
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		want := fast
		if r.URL.Path == waiting.path {
			want = waiting
		} else if r.URL.Path != fast.path {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", want.contentType)
		io.WriteString(w, want.body)
	}))
	defer server.Close()
	want, ok := lookup("mixed")
	if !ok {
		t.Fatal("invalid mixed workload")
	}
	got := measure(server.Listener.Addr().String(), want, 2, 5, 4, false, 0)
	if len(got.Errors) != 0 || got.Connections != 4 || len(got.LatencyNS) != 10 ||
		len(got.FastLatencyNS) != 5 || len(got.WaitLatencyNS) != 5 {
		t.Fatalf("unexpected mixed result: %+v", got)
	}
}
