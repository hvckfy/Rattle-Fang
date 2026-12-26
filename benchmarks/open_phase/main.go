// The open-phase diagnostic has its own executable so the original client
// remains an independent control. Only the JSON keep-alive workload applies.
package main

import (
	"bufio"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"strconv"
	"sync"
	"time"
)

const (
	clients  = 1024
	requests = 64
	batch    = 16
	timeout  = 8 * time.Second
	body     = `{"message":"Hello, World!"}`
)

// Moving the first boundary moves all three reconnects by the same number
// of requests. Split the extreme residue between -8 and +8 for a zero mean.
func schedule(worker int, reconnect string) [4]int {
	d := 0
	if reconnect == "shifted" {
		d = worker%16 - 8
		if worker%32 == 16 {
			d = 8
		}
	}
	return [4]int{batch + d, batch, batch, batch - d}
}

type result struct {
	Open          string        `json:"open"`
	Reconnect     string        `json:"reconnect"`
	SetupNS       int64         `json:"setup_ns"`
	ElapsedNS     int64         `json:"elapsed_ns"`
	DialAttempts  int           `json:"dial_attempts"`
	Connections   int           `json:"connections"`
	Segments      [][]int       `json:"segments"`
	LatencyNS     []int64       `json:"latency_ns"`
	Errors        []string      `json:"errors"`
	PreopenErrors int           `json:"preopen_errors"`
	CloseErrors   int           `json:"close_errors,omitempty"`
	Workers       []workerTrace `json:"workers,omitempty"`
}

// All trace times are monotonic offsets from the HTTP release.
type workerTrace struct {
	ReadyNS        int64          `json:"ready_ns"`
	PreopenStartNS *int64         `json:"preopen_start_ns,omitempty"`
	PreopenEndNS   *int64         `json:"preopen_end_ns,omitempty"`
	ReleasedNS     int64          `json:"released_ns"`
	StartedNS      int64          `json:"started_ns"`
	CompletedNS    int64          `json:"completed_ns"`
	Requests       []requestTrace `json:"requests"`
}

type requestTrace struct {
	StartNS      int64  `json:"start_ns"`
	DialStartNS  *int64 `json:"dial_start_ns,omitempty"`
	DialEndNS    *int64 `json:"dial_end_ns,omitempty"`
	ExchangeNS   int64  `json:"exchange_start_ns"`
	FirstByteNS  *int64 `json:"first_response_byte_ns"`
	ValidatedNS  int64  `json:"validated_ns"`
	CloseStartNS int64  `json:"close_start_ns,omitempty"`
	CloseEndNS   int64  `json:"close_end_ns,omitempty"`
}

type firstByteConn struct {
	net.Conn
	begin       time.Time
	firstByteNS **int64
}

func (conn *firstByteConn) Read(p []byte) (int, error) {
	n, err := conn.Conn.Read(p)
	if n > 0 && conn.firstByteNS != nil && *conn.firstByteNS == nil {
		firstByte := time.Since(conn.begin).Nanoseconds()
		*conn.firstByteNS = &firstByte
	}
	return n, err
}

func exchange(conn net.Conn, reader *bufio.Reader, address string, data []byte, closeAfter bool) error {
	if err := conn.SetDeadline(time.Now().Add(timeout)); err != nil {
		return err
	}
	request := "GET /json HTTP/1.1\r\nHost: " + address + "\r\n"
	if closeAfter {
		request += "Connection: close\r\n"
	}
	if _, err := io.WriteString(conn, request+"\r\n"); err != nil {
		return err
	}
	response, err := http.ReadResponse(reader, nil)
	if err != nil {
		return err
	}
	if response.Proto != "HTTP/1.1" || response.StatusCode != 200 ||
		response.Header.Get("Content-Type") != "application/json" || response.ContentLength != int64(len(body)) {
		return fmt.Errorf("unexpected response: %s %s, type %q, length %d",
			response.Proto, response.Status, response.Header.Get("Content-Type"), response.ContentLength)
	}
	if _, err := io.ReadFull(response.Body, data); err != nil {
		return err
	}
	if err := response.Body.Close(); err != nil {
		return err
	}
	if string(data) != body || response.Close != closeAfter {
		return fmt.Errorf("unexpected body or connection policy (close=%t)", response.Close)
	}
	return nil
}

type dialFunc func(string, string, time.Duration) (net.Conn, error)

type workerResult struct {
	attempts   int
	segments   []int
	latency    []int64
	preopenErr error
	requestErr error
	closeErr   error
}

func (w *workerResult) run(address string, dial dialFunc, sizes [4]int, opened net.Conn, begin time.Time, trace *workerTrace) {
	data := make([]byte, len(body))
	for _, size := range sizes {
		start := time.Now()
		conn := opened
		opened = nil
		var dialStart, dialEnd *int64
		if conn == nil {
			w.attempts++
			if trace != nil {
				before := time.Since(begin).Nanoseconds()
				dialStart = &before
			}
			conn, w.requestErr = dial("tcp4", address, timeout)
			if w.requestErr != nil {
				return
			}
			if trace != nil {
				after := time.Since(begin).Nanoseconds()
				dialEnd = &after
			}
		}

		var source io.Reader = conn
		var traced *firstByteConn
		if trace != nil {
			traced = &firstByteConn{Conn: conn, begin: begin}
			source = traced
		}
		reader := bufio.NewReader(source)
		before := len(w.latency)
		for i := 1; i <= size; i++ {
			var request requestTrace
			if trace != nil {
				request.StartNS = start.Sub(begin).Nanoseconds()
				if i == 1 {
					request.DialStartNS, request.DialEndNS = dialStart, dialEnd
				}
				request.ExchangeNS = time.Since(begin).Nanoseconds()
				traced.firstByteNS = &request.FirstByteNS
			}
			w.requestErr = exchange(conn, reader, address, data, i == size)
			if traced != nil {
				traced.firstByteNS = nil
			}
			if w.requestErr != nil {
				break
			}
			latency := time.Since(start).Nanoseconds()
			w.latency = append(w.latency, latency)
			if trace != nil {
				request.ValidatedNS = request.StartNS + latency
				trace.Requests = append(trace.Requests, request)
			}
			start = time.Now()
		}

		var last *requestTrace
		if trace != nil && w.requestErr == nil {
			last = &trace.Requests[len(trace.Requests)-1]
			last.CloseStartNS = time.Since(begin).Nanoseconds()
		}
		w.closeErr = conn.Close()
		if last != nil {
			last.CloseEndNS = time.Since(begin).Nanoseconds()
		}
		// Count validations on the actual socket, including a partial or empty segment.
		w.segments = append(w.segments, len(w.latency)-before)
		if w.requestErr != nil || w.closeErr != nil {
			return
		}
	}
}

func measure(address string, dial dialFunc, count int, open, reconnect string, trace bool) result {
	results := make([]workerResult, count)
	var traces []workerTrace
	if trace {
		traces = make([]workerTrace, count)
	}
	var ready, prepared, done sync.WaitGroup
	ready.Add(count)
	done.Add(count)
	var setup, begin time.Time
	var preopen chan struct{}
	if open == "preopen" {
		preopen = make(chan struct{})
		prepared.Add(count)
	}
	start := make(chan struct{})
	for i := range count {
		go func() {
			defer done.Done()
			sizes := schedule(i, reconnect)
			w := workerResult{segments: make([]int, 0, len(sizes))}
			var readyAt, dialStart, dialEnd time.Time
			var detail *workerTrace
			if trace {
				detail = &traces[i]
				detail.Requests = make([]requestTrace, 0, requests)
				readyAt = time.Now()
			}
			ready.Done()
			var opened net.Conn
			if preopen != nil {
				<-preopen
				w.attempts++
				if trace {
					dialStart = time.Now()
				}
				opened, w.preopenErr = dial("tcp4", address, timeout)
				if trace {
					dialEnd = time.Now()
				}
				prepared.Done() // A failed dial must also release the other workers.
			}
			<-start
			if trace {
				detail.ReleasedNS = time.Since(begin).Nanoseconds()
				detail.ReadyNS = readyAt.Sub(begin).Nanoseconds()
				if preopen != nil {
					from, to := dialStart.Sub(begin).Nanoseconds(), dialEnd.Sub(begin).Nanoseconds()
					detail.PreopenStartNS, detail.PreopenEndNS = &from, &to
				}
				detail.StartedNS = time.Since(begin).Nanoseconds()
			}
			if w.preopenErr == nil {
				w.run(address, dial, sizes, opened, begin, detail)
			}
			if trace {
				detail.CompletedNS = time.Since(begin).Nanoseconds()
			}
			results[i] = w
		}()
	}
	ready.Wait()
	if preopen != nil {
		setup = time.Now()
		close(preopen)
		prepared.Wait()
	}
	begin = time.Now()
	close(start)
	done.Wait()
	out := result{
		ElapsedNS: time.Since(begin).Nanoseconds(), Open: open, Reconnect: reconnect,
		LatencyNS: []int64{}, Errors: []string{}, Workers: traces,
	}
	if preopen != nil {
		out.SetupNS = begin.Sub(setup).Nanoseconds()
	}
	for i, w := range results {
		out.DialAttempts += w.attempts
		out.Connections += len(w.segments)
		out.Segments = append(out.Segments, w.segments)
		out.LatencyNS = append(out.LatencyNS, w.latency...)
		if w.preopenErr != nil {
			out.PreopenErrors++
			out.Errors = append(out.Errors, fmt.Sprintf("worker %d preopen: %v", i, w.preopenErr))
		}
		if w.requestErr != nil {
			out.Errors = append(out.Errors, fmt.Sprintf("worker %d request %d: %v", i, len(w.latency), w.requestErr))
		}
		if w.closeErr != nil {
			out.CloseErrors++
			out.Errors = append(out.Errors, fmt.Sprintf("worker %d close: %v", i, w.closeErr))
		}
	}
	return out
}

func main() {
	port := flag.Int("port", 0, "server loopback port")
	count := flag.Int("clients", clients, "simultaneous sequential clients (1024)")
	perClient := flag.Int("requests", requests, "requests per client (64)")
	nominal := flag.Int("batch", batch, "nominal requests per connection (16)")
	workload := flag.String("workload", "json", "static JSON only")
	trace := flag.Bool("trace", false, "record diagnostic worker timelines")
	stagger := flag.Duration("stagger", 0, "must be zero")
	open := flag.String("open", "", "inline or preopen")
	reconnect := flag.String("reconnect", "", "aligned or shifted")
	flag.Parse()
	if *port < 1 || *port > 65535 || *count != clients || *perClient != requests ||
		*nominal != batch || *workload != "json" || *stagger != 0 || flag.NArg() != 0 ||
		(*open != "inline" && *open != "preopen") || (*reconnect != "aligned" && *reconnect != "shifted") {
		log.Fatal("invalid open-phase workload")
	}
	address := net.JoinHostPort("127.0.0.1", strconv.Itoa(*port))
	out := measure(address, net.DialTimeout, *count, *open, *reconnect, *trace)
	if err := json.NewEncoder(os.Stdout).Encode(out); err != nil {
		log.Fatal(err)
	}
	if len(out.Errors) != 0 {
		os.Exit(1)
	}
}
