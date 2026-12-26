package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestResearchPostFixedAndUnpaced(t *testing.T) {
	profileRequestBody = []byte(`"a"`)
	defer func() { profileRequestBody = nil }()
	want := workload{"/validate-text", "text/plain; charset=utf-8", "ok"}
	for _, rate := range []int{0, 1000} {
		for _, bad := range []string{"", "body", "media", "duplicate-media", "status", "length"} {
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				body, err := io.ReadAll(r.Body)
				if err != nil || r.Method != "POST" || r.URL.Path != want.path ||
					r.Header.Get("Content-Type") != "application/json" || r.ContentLength != int64(len(profileRequestBody)) ||
					string(body) != string(profileRequestBody) {
					http.Error(w, "bad request", http.StatusBadRequest)
					return
				}
				w.Header().Set("Content-Type", want.contentType)
				switch bad {
				case "media":
					w.Header().Set("Content-Type", "application/json")
				case "duplicate-media":
					w.Header().Add("Content-Type", want.contentType)
				case "status":
					w.WriteHeader(201)
				case "length":
					io.WriteString(w, "wrong")
					return
				case "body":
					io.WriteString(w, "no")
					return
				}
				io.WriteString(w, want.body)
			}))
			got := measure(server.Listener.Addr().String(), want, 2, 5, 4, false, 0, rate)
			server.Close()
			if bad != "" {
				if len(got.LatencyNS) != 0 || len(got.Errors) != 2 {
					t.Fatalf("wrong response admitted: %s %+v", bad, got)
				}
			} else if len(got.LatencyNS) != 10 || got.failed() || (rate > 0 && (len(got.BlockedNS) != 10 || len(got.LateNS) != 10)) {
				t.Fatalf("POST measurement failed: %+v", got)
			}
		}
	}
}
