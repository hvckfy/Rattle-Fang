// The load client of the stream comparison. It knows on its own which bytes each workload must send, and compares
// every byte that it receives.
package main

import (
	"bufio"
	"bytes"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"log"
	"net"
	"os"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
)

// Every stream has this many units. The server has its own constant.
const units = 512

// The stream for slow readers has more, so that it does not fit into a send buffer.
const slowUnits = 8192

const digits = "0123456789abcdef"

// A workload is one request and the exact response to it. A response with units ends its connection. One without
// them leaves it open, unless the request asks for the end.
type workload struct {
	request, last []byte // The request, and the one that also ends the connection.
	head          int    // The length of the response head.
	unit, units   int    // The length of one framed unit, or zero, and how many of them a response has.
	want, wantEnd []byte // The response to each of the two requests.
}

func lookup(name string) (workload, bool) {
	get := "GET /" + name + " HTTP/1.1\r\nHost: 127.0.0.1\r\n"
	made := workload{request: []byte(get + "\r\n"), last: []byte(get + "Connection: close\r\n\r\n")}
	var kind, payload string
	switch name {
	case "raw":
		payload = strings.Repeat(digits, 4)
	case "lines":
		kind = "Content-Type: text/event-stream\r\n"
		payload = "data: first line\ndata: second line\ndata: third line\n\n"
	case "long", "slow":
		kind = "Content-Type: text/event-stream\r\n"
		payload = "data: " + strings.Repeat(digits, 64) + "\n\n"
	case "plaintext":
		body := "Content-Type: text/plain; charset=utf-8\r\nContent-Length: 13\r\n\r\nHello, World!"
		made.want = []byte("HTTP/1.1 200 OK\r\n" + body)
		made.wantEnd = []byte("HTTP/1.1 200 OK\r\nConnection: close\r\n" + body)
		return made, true
	default:
		return made, false
	}
	head := "HTTP/1.1 200 OK\r\nConnection: close\r\n" + kind + "Transfer-Encoding: chunked\r\n\r\n"
	unit := fmt.Sprintf("%x\r\n%s\r\n", len(payload), payload)
	made.request = made.last
	made.head, made.unit, made.units = len(head), len(unit), units
	if name == "slow" {
		made.units = slowUnits
	}
	made.wantEnd = []byte(head + strings.Repeat(unit, made.units) + "0\r\n\r\n")
	return made, true
}

// received is the number of whole units in the first n bytes of an exact response.
func (w workload) received(n int) int {
	if w.unit == 0 || n < w.head {
		return 0
	}
	return min((n-w.head)/w.unit, w.units)
}

var (
	errEarly = errors.New("early end")
	errWrong = errors.New("wrong bytes")
	errExtra = errors.New("bytes after the end")
)

// reading is how a client takes its responses: at most size bytes at once, with a pause after each time, through a
// receive buffer of its own size, or the kernel's if that is zero.
type reading struct {
	size    int
	pause   time.Duration
	receive int
}

// read compares what arrives with want and returns how many bytes were right. With end it also requires that the
// connection ends there, with nothing after the response.
func read(conn io.Reader, want, buffer []byte, end bool, pause time.Duration) (int, error) {
	n := 0
	for n < len(want) || end {
		k, err := conn.Read(buffer)
		if k > len(want)-n {
			if !bytes.Equal(buffer[:len(want)-n], want[n:]) {
				return n, errWrong
			}
			return len(want), errExtra
		}
		if !bytes.Equal(buffer[:k], want[n:n+k]) {
			return n, errWrong
		}
		n += k
		if pause > 0 && k > 0 {
			time.Sleep(pause)
		}
		if errors.Is(err, io.EOF) {
			if n < len(want) || !end {
				return n, errEarly
			}
			return n, nil
		}
		if err != nil {
			return n, err
		}
	}
	return n, nil
}

type result struct {
	Workload         string         `json:"workload"`
	Clients          int            `json:"clients"`
	RequestsPerConn  int            `json:"requests_per_connection"`
	UnitsPerRequest  int            `json:"units_per_request"`
	BytesPerUnit     int            `json:"wire_bytes_per_unit"`
	BytesPerResponse int            `json:"wire_bytes_per_response"`
	OfferedRequests  int            `json:"offered_requests"`
	OfferedUnits     int            `json:"offered_units"`
	Completed        int            `json:"completed_requests"`
	ReceivedUnits    int            `json:"received_units"`
	Unattempted      int            `json:"unattempted_requests"`
	Connections      int            `json:"connections"`
	ReadBytes        int            `json:"read_bytes"`
	PauseNS          int64          `json:"pause_ns"`
	ReceiveBuffer    int            `json:"receive_buffer"`
	Errors           map[string]int `json:"errors"`
	Details          []string       `json:"details"`
	ElapsedNS        int64          `json:"elapsed_ns"`
	ClientCPUNS      int64          `json:"client_cpu_ns"`
	LatencyNS        []int64        `json:"latency_ns"`
}

// kindOf names an error. After a first failure every client stops, and what it was doing counts as cancelled.
func kindOf(err error, stopped bool) string {
	var network net.Error
	switch {
	case errors.Is(err, errWrong), errors.Is(err, errExtra):
		return err.Error()
	case stopped:
		return "cancelled"
	case errors.Is(err, errEarly):
		return err.Error()
	case errors.Is(err, syscall.ECONNRESET), errors.Is(err, syscall.EPIPE):
		return "reset"
	case errors.Is(err, syscall.ECONNREFUSED):
		return "refused"
	case errors.As(err, &network) && network.Timeout():
		return "timeout"
	}
	return "other"
}

type load struct {
	address string
	want    workload
	batch   int
	timeout time.Duration
	reading reading
	stopped atomic.Bool
	lock    sync.Mutex
	open    map[net.Conn]bool
}

func (l *load) hold(conn net.Conn) {
	l.lock.Lock()
	defer l.lock.Unlock()
	l.open[conn] = true
	if l.stopped.Load() {
		conn.SetDeadline(time.Unix(1, 0))
	}
}

func (l *load) release(conn net.Conn) {
	l.lock.Lock()
	delete(l.open, conn)
	l.lock.Unlock()
	conn.Close()
}

// stop ends every open connection's wait and returns whether it had been called before.
func (l *load) stop() bool {
	l.lock.Lock()
	defer l.lock.Unlock()
	before := l.stopped.Swap(true)
	for conn := range l.open {
		conn.SetDeadline(time.Unix(1, 0))
	}
	return before
}

// dial sets the receive buffer before the connection opens, because the window is agreed on then.
func (l *load) dial() (net.Conn, error) {
	dialer := net.Dialer{Timeout: l.timeout}
	if l.reading.receive > 0 {
		dialer.Control = func(_, _ string, raw syscall.RawConn) error {
			var failed error
			err := raw.Control(func(descriptor uintptr) {
				failed = syscall.SetsockoptInt(int(descriptor), syscall.SOL_SOCKET, syscall.SO_RCVBUF, l.reading.receive)
			})
			return errors.Join(err, failed)
		}
	}
	return dialer.Dial("tcp4", l.address)
}

// client sends its requests one after the other. The time of the first request on a connection includes opening it,
// and that of the last one includes its end.
func (l *load) client(requests int, buffer []byte) (out result, failed error, late bool) {
	out.LatencyNS = make([]int64, 0, requests)
	for left := requests; left > 0; {
		if l.stopped.Load() {
			break
		}
		start := time.Now()
		conn, err := l.dial()
		if err != nil {
			return out, fmt.Errorf("connect: %w", err), l.stop()
		}
		conn.SetDeadline(start.Add(l.timeout))
		l.hold(conn)
		out.Connections++
		for i := min(left, l.batch); i > 0; i-- {
			if i < min(left, l.batch) {
				start = time.Now()
			}
			request, want, end := l.want.request, l.want.want, i == 1
			if end {
				request, want = l.want.last, l.want.wantEnd
			}
			n := 0
			if _, err = conn.Write(request); err == nil {
				n, err = read(conn, want, buffer, end, l.reading.pause)
			}
			out.ReceivedUnits += l.want.received(n)
			if err != nil {
				late := l.stop()
				l.release(conn)
				return out, err, late
			}
			out.LatencyNS = append(out.LatencyNS, time.Since(start).Nanoseconds())
			out.Completed++
		}
		left -= min(left, l.batch)
		l.release(conn)
	}
	return out, nil, false
}

func cpuTime() int64 {
	var usage syscall.Rusage
	if err := syscall.Getrusage(syscall.RUSAGE_SELF, &usage); err != nil {
		log.Fatal(err)
	}
	return usage.Utime.Nano() + usage.Stime.Nano()
}

// measure lets all clients go at once, after await has returned, and calls done as soon as the last one has ended.
func measure(address, name string, clients, requests, batch int, timeout time.Duration, how reading, await, done func()) (result, error) {
	want, known := lookup(name)
	if !known || clients < 1 || requests < 1 || batch < 1 || timeout <= 0 || how.size < 1 || how.pause < 0 || how.receive < 0 {
		return result{}, errors.New("unknown workload, or an impossible number")
	}
	if want.unit > 0 && batch != 1 {
		return result{}, errors.New("a stream ends its connection, so it takes one request on each")
	}
	perRequest := 0
	if want.unit > 0 {
		perRequest = want.units
	}
	total := result{Workload: name, Clients: clients, RequestsPerConn: batch, UnitsPerRequest: perRequest, BytesPerUnit: want.unit,
		BytesPerResponse: len(want.wantEnd), OfferedRequests: clients * requests, OfferedUnits: clients * requests * perRequest,
		ReadBytes: how.size, PauseNS: how.pause.Nanoseconds(), ReceiveBuffer: how.receive,
		Errors: map[string]int{}, Details: []string{}, LatencyNS: make([]int64, 0, clients*requests)}
	l := &load{address: address, want: want, batch: batch, timeout: timeout, reading: how, open: map[net.Conn]bool{}}
	results, failures, late := make([]result, clients), make([]error, clients), make([]bool, clients)
	buffers := make([][]byte, clients)
	for i := range buffers {
		buffers[i] = make([]byte, how.size)
	}
	var ready, finished sync.WaitGroup
	begin := make(chan struct{})
	ready.Add(clients)
	finished.Add(clients)
	for i := range clients {
		go func(i int) {
			defer finished.Done()
			ready.Done()
			<-begin
			results[i], failures[i], late[i] = l.client(requests, buffers[i])
		}(i)
	}
	ready.Wait()
	await()
	used, start := cpuTime(), time.Now()
	close(begin)
	finished.Wait()
	total.ElapsedNS, total.ClientCPUNS = time.Since(start).Nanoseconds(), cpuTime()-used
	done()
	failed := 0
	for i, out := range results {
		total.Completed += out.Completed
		total.ReceivedUnits += out.ReceivedUnits
		total.Connections += out.Connections
		total.LatencyNS = append(total.LatencyNS, out.LatencyNS...)
		if failures[i] != nil {
			failed++
			total.Errors[kindOf(failures[i], late[i])]++
			total.Details = append(total.Details, failures[i].Error())
		}
	}
	total.Unattempted = total.OfferedRequests - total.Completed - failed
	return total, nil
}

func main() {
	port := flag.Int("port", 0, "server loopback port")
	name := flag.String("workload", "", "raw, lines, long or plaintext")
	clients := flag.Int("clients", 1, "clients that each send one request at a time")
	requests := flag.Int("requests", 1, "requests of each client")
	batch := flag.Int("batch", 1, "requests on each connection")
	timeout := flag.Duration("timeout", 30*time.Second, "limit for each connection")
	size := flag.Int("read-bytes", 65536, "most bytes to read at once")
	pause := flag.Duration("pause", 0, "pause after each read")
	receive := flag.Int("receive-buffer", 0, "receive buffer to ask for, or 0 for the kernel's own")
	flag.Parse()
	if *port < 1 || *port > 65535 || flag.NArg() != 0 {
		log.Fatal("a port and no other arguments are required")
	}
	input := bufio.NewReader(os.Stdin)
	record, err := measure(fmt.Sprintf("127.0.0.1:%d", *port), *name, *clients, *requests, *batch, *timeout, reading{*size, *pause, *receive},
		func() {
			// The harness reads the server's counters between these two lines, and again after DONE.
			fmt.Println("READY")
			if _, err := input.ReadString('\n'); err != nil {
				log.Fatal("the harness did not start the clients")
			}
		},
		func() { fmt.Println("DONE") })
	if err != nil {
		log.Fatal(err)
	}
	if err := json.NewEncoder(os.Stdout).Encode(record); err != nil {
		log.Fatal(err)
	}
	if len(record.Errors) != 0 {
		os.Exit(1)
	}
}
