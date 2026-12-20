package main

import (
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"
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
			got := measure(server.Listener.Addr().String(), want, 2, 5, tc.batch)
			if len(got.LatencyNS) != 10 || len(got.Errors) != 0 ||
				got.Connections != tc.connections || int(accepted.Load()) != tc.connections {
				t.Fatalf("unexpected result: %+v, accepted=%d", got, accepted.Load())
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
	got := measure(server.Listener.Addr().String(), want, 1, 2, 1)
	if len(got.LatencyNS) != 0 || len(got.Errors) != 1 {
		t.Fatalf("unexpected result: %+v", got)
	}
}
