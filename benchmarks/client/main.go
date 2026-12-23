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
	"runtime"
	"strconv"
	"sync"
	"syscall"
	"time"
)

const timeout = 8 * time.Second

type workload struct {
	path        string
	contentType string
	body        string
}

func lookup(name string) (workload, bool) {
	switch name {
	case "plaintext":
		return workload{"/plaintext", "text/plain; charset=utf-8", "Hello, World!"}, true
	case "json":
		return workload{"/json", "application/json", `{"message":"Hello, World!"}`}, true
	case "mixed":
		return workload{}, true // Each worker alternates the two validated workloads.
	default:
		return workload{}, false
	}
}

type result struct {
	ElapsedNS     int64         `json:"elapsed_ns"`
	Connections   int           `json:"connections"`
	LatencyNS     []int64       `json:"latency_ns"`
	LateNS        []int64       `json:"late_ns"`
	DialNS        []int64       `json:"dial_ns"`
	Errors        []string      `json:"errors"`
	Profile       *profile      `json:"profile,omitempty"`
	FastLatencyNS []int64       `json:"fast_latency_ns,omitempty"`
	WaitLatencyNS []int64       `json:"wait_latency_ns,omitempty"`
	Workers       []workerTrace `json:"workers,omitempty"`
}

// All offsets use the same monotonic clock origin: batch barrier release.
// Worker and request ordinals are zero-based array indices.
type workerTrace struct {
	ReadyNS     int64          `json:"ready_ns"`
	ReleasedNS  int64          `json:"released_ns"`
	StartedNS   int64          `json:"started_ns"`
	CompletedNS int64          `json:"completed_ns"`
	Requests    []requestTrace `json:"requests"`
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

func exchange(conn net.Conn, reader *bufio.Reader, address string, want workload, data []byte, closeAfter bool) error {
	if err := conn.SetDeadline(time.Now().Add(timeout)); err != nil {
		return err
	}
	request := "GET " + want.path + " HTTP/1.1\r\nHost: " + address + "\r\n"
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
		response.Header.Get("Content-Type") != want.contentType || response.ContentLength != int64(len(want.body)) {
		return fmt.Errorf("unexpected response: %s %s, type %q, length %d",
			response.Proto, response.Status, response.Header.Get("Content-Type"), response.ContentLength)
	}
	if _, err := io.ReadFull(response.Body, data); err != nil {
		return err
	}
	if err := response.Body.Close(); err != nil {
		return err
	}
	if string(data) != want.body || response.Close != closeAfter {
		return fmt.Errorf("unexpected body or connection policy (close=%t)", response.Close)
	}
	return nil
}

// Each worker has at most one connection, with no redirects, retries or pipelining.
func worker(address string, want workload, requests, batch int, begin time.Time, trace *workerTrace, ordinal int, first, every time.Duration, offset int, opened net.Conn, ticks <-chan struct{}) result {
	var out result
	await := func(request int) time.Time {
		due := begin.Add(first + every*time.Duration(request))
		if ticks != nil {
			<-ticks
		} else {
			time.Sleep(time.Until(due))
		}
		return due
	}
	data := make([]byte, len(want.body))
	mixed := want.path == ""
	fast, _ := lookup("plaintext")
	wait, _ := lookup("json")
	var fastData, waitData []byte
	if mixed {
		fastData = make([]byte, len(fast.body))
		waitData = make([]byte, len(wait.body))
	}
	for remaining := requests; remaining > 0; {
		onConn := min(remaining, batch-offset)
		offset = 0
		start := time.Now()
		if every > 0 {
			// Count the latency from the scheduled time, so a late start is not hidden.
			start = await(requests - remaining)
		}
		late := time.Since(start).Nanoseconds()
		var dialStart *int64
		if trace != nil {
			dialStartValue := time.Since(begin).Nanoseconds()
			dialStart = &dialStartValue
		}
		conn, err := opened, error(nil)
		if conn == nil {
			conn, err = net.DialTimeout("tcp4", address, timeout)
		}
		opened = nil
		if err != nil {
			out.Errors = append(out.Errors, err.Error())
			break
		}
		out.Connections++
		var dialEnd *int64
		var tracedConn *firstByteConn
		if trace != nil {
			dialEndValue := time.Since(begin).Nanoseconds()
			dialEnd = &dialEndValue
			tracedConn = &firstByteConn{Conn: conn, begin: begin}
		}
		var reader *bufio.Reader
		if tracedConn != nil {
			reader = bufio.NewReader(tracedConn)
		} else {
			reader = bufio.NewReader(conn)
		}
		dial := time.Since(start).Nanoseconds() - late
		for i := 1; i <= onConn; i++ {
			var request requestTrace
			if trace != nil {
				request.StartNS = start.Sub(begin).Nanoseconds()
				if i == 1 {
					request.DialStartNS = dialStart
					request.DialEndNS = dialEnd
				}
				request.ExchangeNS = time.Since(begin).Nanoseconds()
				tracedConn.firstByteNS = &request.FirstByteNS
			}
			current, currentData := want, data
			if mixed {
				if (ordinal+requests-remaining+i-1)%2 == 0 {
					current, currentData = fast, fastData
				} else {
					current, currentData = wait, waitData
				}
			}
			if i > 1 {
				late, dial = time.Since(start).Nanoseconds(), 0
			}
			err = exchange(conn, reader, address, current, currentData, i == onConn)
			if tracedConn != nil {
				tracedConn.firstByteNS = nil
			}
			if err != nil {
				out.Errors = append(out.Errors, err.Error())
				break
			}
			latency := time.Since(start).Nanoseconds()
			out.LatencyNS = append(out.LatencyNS, latency)
			out.LateNS = append(out.LateNS, late)
			out.DialNS = append(out.DialNS, dial)
			if mixed {
				if current.path == fast.path {
					out.FastLatencyNS = append(out.FastLatencyNS, latency)
				} else {
					out.WaitLatencyNS = append(out.WaitLatencyNS, latency)
				}
			}
			if trace != nil {
				request.ValidatedNS = request.StartNS + latency
				trace.Requests = append(trace.Requests, request)
			}
			start = time.Now()
			if every > 0 && i < onConn {
				start = await(requests - remaining + i)
			}
		}
		var last *requestTrace
		if trace != nil && err == nil {
			last = &trace.Requests[len(trace.Requests)-1]
			last.CloseStartNS = time.Since(begin).Nanoseconds()
		}
		conn.Close()
		if last != nil {
			last.CloseEndNS = time.Since(begin).Nanoseconds()
		}
		if err != nil {
			break
		}
		remaining -= onConn
	}
	return out
}

// pacer releases request k of worker i at first(i) + k*every, in schedule order.
func pacer(begin time.Time, every, gap time.Duration, perClient int, ticks []chan struct{}) {
	runtime.LockOSThread()
	syscall.RawSyscall(syscall.SYS_PRCTL, syscall.PR_SET_TIMERSLACK, 1, 0)
	for k := range perClient {
		for i, tick := range ticks {
			for {
				left := time.Until(begin.Add(gap*time.Duration(i) + every*time.Duration(k)))
				if left <= 0 {
					break
				}
				pause := syscall.NsecToTimespec(left.Nanoseconds())
				syscall.Nanosleep(&pause, nil)
			}
			tick <- struct{}{}
		}
	}
}

func measure(address string, want workload, clients, perClient, batch int, trace bool, stagger time.Duration, rate int, spread, open, pace bool) result {
	results := make([]result, clients)
	var traces []workerTrace
	if trace {
		traces = make([]workerTrace, clients)
	}
	var every, gap time.Duration
	if rate > 0 {
		gap = time.Second / time.Duration(rate)
		every = time.Second * time.Duration(clients) / time.Duration(rate)
	}
	var ticks []chan struct{}
	if pace {
		ticks = make([]chan struct{}, clients)
		for i := range ticks {
			ticks[i] = make(chan struct{}, perClient)
		}
	}
	var begin time.Time
	var ready, done sync.WaitGroup
	ready.Add(clients)
	done.Add(clients)
	start := make(chan struct{})
	for i := range clients {
		go func() {
			defer done.Done()
			var readyAt time.Time
			var detail *workerTrace
			if trace {
				detail = &traces[i]
				detail.Requests = make([]requestTrace, 0, perClient)
				readyAt = time.Now()
			}
			var opened net.Conn
			if open {
				var err error
				if opened, err = net.DialTimeout("tcp4", address, timeout); err != nil {
					log.Fatal(err)
				}
			}
			offset := 0
			if spread {
				offset = i * batch / clients
			}
			var tick <-chan struct{}
			if pace {
				tick = ticks[i]
			}
			ready.Done()
			<-start
			if detail != nil {
				detail.ReadyNS = readyAt.Sub(begin).Nanoseconds()
				detail.ReleasedNS = time.Since(begin).Nanoseconds()
			}
			if stagger > 0 && clients > 1 {
				time.Sleep(time.Until(begin.Add(stagger * time.Duration(i) / time.Duration(clients-1))))
			}
			if detail != nil {
				detail.StartedNS = time.Since(begin).Nanoseconds()
			}
			results[i] = worker(address, want, perClient, batch, begin, detail, i, gap*time.Duration(i), every, offset, opened, tick)
			if detail != nil {
				detail.CompletedNS = time.Since(begin).Nanoseconds()
			}
		}()
	}
	ready.Wait()
	begin = time.Now()
	close(start)
	if pace {
		go pacer(begin, every, gap, perClient, ticks)
	}
	done.Wait()
	out := result{ElapsedNS: time.Since(begin).Nanoseconds(), LatencyNS: []int64{}, Errors: []string{}}
	out.Workers = traces
	for _, worker := range results {
		out.Connections += worker.Connections
		out.LatencyNS = append(out.LatencyNS, worker.LatencyNS...)
		out.LateNS = append(out.LateNS, worker.LateNS...)
		out.DialNS = append(out.DialNS, worker.DialNS...)
		out.FastLatencyNS = append(out.FastLatencyNS, worker.FastLatencyNS...)
		out.WaitLatencyNS = append(out.WaitLatencyNS, worker.WaitLatencyNS...)
		out.Errors = append(out.Errors, worker.Errors...)
	}
	return out
}

func main() {
	port := flag.Int("port", 0, "server loopback port")
	clients := flag.Int("clients", 1, "simultaneous sequential clients")
	perClient := flag.Int("requests", 1, "requests per client")
	batch := flag.Int("batch", 1, "maximum requests per connection")
	name := flag.String("workload", "plaintext", "plaintext, static JSON, or alternating mixed workload")
	trace := flag.Bool("trace", false, "record diagnostic worker timelines")
	stagger := flag.Duration("stagger", 0, "spread worker starts across this interval")
	rate := flag.Int("rate", 0, "scheduled requests per second; zero starts each request after the last")
	spread := flag.Bool("spread", false, "spread the reconnects of the workers over the requests of a connection")
	open := flag.Bool("open", false, "open the first connections before the schedule starts")
	pace := flag.Bool("pace", false, "wake the workers from one thread that sleeps in the kernel")
	observe := flag.String("observe", "", "write a CPU profile here and report scheduler and allocation counters")
	flag.Parse()
	want, ok := lookup(*name)
	if *port < 1 || *port > 65535 || *clients < 1 || *clients > 1024 ||
		*perClient < 1 || *perClient > 4096 || *batch < 1 || *batch > 100 ||
		*stagger < 0 || *stagger > time.Second || !ok || flag.NArg() != 0 {
		log.Fatal("invalid loopback benchmark workload")
	}
	address := net.JoinHostPort("127.0.0.1", strconv.Itoa(*port))
	finish := startProfile(*observe)
	out := measure(address, want, *clients, *perClient, *batch, *trace, *stagger, *rate, *spread, *open, *pace && *rate > 0)
	out.Profile = finish()
	if err := json.NewEncoder(os.Stdout).Encode(out); err != nil {
		log.Fatal(err)
	}
	if len(out.Errors) != 0 {
		os.Exit(1)
	}
}
