package main

import (
	"bufio"
	"encoding/binary"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"runtime/debug"
	"strconv"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
	"unsafe"
)

const timeout = 8 * time.Second

// heartbeatInterval bounds how long an idle process sleeps while a schedule runs.
const heartbeatInterval = 100 * time.Microsecond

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
	Errors        []string      `json:"errors"`
	FastLatencyNS []int64       `json:"fast_latency_ns,omitempty"`
	WaitLatencyNS []int64       `json:"wait_latency_ns,omitempty"`
	Workers       []workerTrace `json:"workers,omitempty"`

	// With an offered rate, each latency starts at the due time and has these parts, in the same
	// order. The rest of the latency is the exchange itself.
	BlockedNS []int64 `json:"blocked_ns,omitempty"` // The worker still had its previous request.
	LateNS    []int64 `json:"late_ns,omitempty"`    // The worker was free, but woke up late.
	DialNS    []int64 `json:"dial_ns,omitempty"`    // The worker opened a new connection.
	CPUNS     int64   `json:"cpu_ns,omitempty"`     // CPU time of this process while the schedule ran.

	// The heartbeat runs only with an offered rate.
	HeartbeatNS          int64  `json:"heartbeat_ns,omitempty"`          // Its interval.
	HeartbeatExpirations uint64 `json:"heartbeat_expirations,omitempty"` // Those read while the schedule ran.
	HeartbeatError       string `json:"heartbeat_error,omitempty"`       // Not a request error, but it fails the sample.
}

func (out *result) failed() bool {
	return len(out.Errors) != 0 || out.HeartbeatError != ""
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

func exchange(conn net.Conn, reader *bufio.Reader, address string, want workload, data []byte, closeAfter bool, first ...*firstWriteWitness) error {
	if err := conn.SetDeadline(time.Now().Add(timeout)); err != nil {
		return err
	}
	request := "GET " + want.path + " HTTP/1.1\r\nHost: " + address + "\r\n"
	if closeAfter {
		request += "Connection: close\r\n"
	}
	if len(first) == 1 && first[0] != nil {
		if !first[0].record() {
			return errors.New("initial socket first-write age refused")
		}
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

// schedule offers requests at a constant rate, whatever the server does. The workers take turns.
type schedule struct {
	begin          time.Time
	clients, batch int
	rate           int // Requests per second of all workers together.
}

func (s *schedule) due(worker, request int) time.Duration {
	return time.Duration((int64(request)*int64(s.clients) + int64(worker)) * int64(time.Second) / int64(s.rate))
}

// firstBatch shortens the first connection of each worker by a different amount. Otherwise all
// workers reach the connection limit together, and their reconnects delay every other request.
func (s *schedule) firstBatch(worker int) int {
	return s.batch - worker*s.batch/s.clients
}

// await sleeps until a request is due and splits the delay after that time. The worker is free
// again since the given time.
func (s *schedule) await(worker, request int, free time.Time) (due time.Time, blocked, late int64) {
	due = s.begin.Add(s.due(worker, request))
	time.Sleep(time.Until(due))
	blocked = max(0, free.Sub(due).Nanoseconds())
	return due, blocked, time.Since(due).Nanoseconds() - blocked
}

// Each worker has at most one connection, with no redirects, retries or pipelining.
// Without a plan, each request starts after the previous response.
func worker(address string, want workload, requests, batch int, begin time.Time, trace *workerTrace, ordinal int, plan *schedule, opened net.Conn, first ...*firstWriteWitness) result {
	var out result
	limit, free := batch, begin
	if plan != nil {
		limit = plan.firstBatch(ordinal)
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
		onConn := min(remaining, limit)
		limit = batch
		start := time.Now()
		var blocked, late, dialed int64
		if plan != nil {
			start, blocked, late = plan.await(ordinal, requests-remaining, free)
		}
		var dialStart *int64
		if trace != nil {
			dialStartValue := time.Since(begin).Nanoseconds()
			dialStart = &dialStartValue
		}
		conn, err := opened, error(nil)
		opened = nil
		if conn == nil {
			dialing := time.Now()
			conn, err = net.DialTimeout("tcp4", address, timeout)
			dialed = time.Since(dialing).Nanoseconds()
		}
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
		for i := 1; i <= onConn; i++ {
			if plan != nil && i > 1 {
				start, blocked, late = plan.await(ordinal, requests-remaining+i-1, free)
				dialed = 0
			}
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
			if remaining == requests && i == 1 && len(first) == 1 {
				err = exchange(conn, reader, address, current, currentData, i == onConn, first[0])
			} else {
				err = exchange(conn, reader, address, current, currentData, i == onConn)
			}
			if tracedConn != nil {
				tracedConn.firstByteNS = nil
			}
			if err != nil {
				out.Errors = append(out.Errors, err.Error())
				break
			}
			latency := time.Since(start).Nanoseconds()
			out.LatencyNS = append(out.LatencyNS, latency)
			if plan != nil {
				out.BlockedNS = append(out.BlockedNS, blocked)
				out.LateNS = append(out.LateNS, late)
				out.DialNS = append(out.DialNS, dialed)
			}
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
			free = start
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

// periodicTimer opens a descriptor that becomes readable after each interval. An idle Go process
// sleeps in epoll with a timeout in whole milliseconds, so a request that is due earlier starts
// late. An event of this descriptor ends the sleep, and the runtime then starts what is due.
func periodicTimer(interval time.Duration) (*os.File, error) {
	const clockMonotonic, closeOnExec, nonblocking = 1, 0x80000, 0x800
	fd, _, errno := syscall.Syscall(syscall.SYS_TIMERFD_CREATE, clockMonotonic, closeOnExec|nonblocking, 0)
	if errno != 0 {
		return nil, os.NewSyscallError("timerfd_create", errno)
	}
	timer := os.NewFile(fd, "periodic timer")
	every := syscall.NsecToTimespec(interval.Nanoseconds())
	setting := [2]syscall.Timespec{every, every} // The period and the first expiration.
	_, _, errno = syscall.Syscall6(syscall.SYS_TIMERFD_SETTIME, fd, 0, uintptr(unsafe.Pointer(&setting)), 0, 0, 0)
	if errno != 0 {
		timer.Close()
		return nil, os.NewSyscallError("timerfd_settime", errno)
	}
	return timer, nil
}

// Tests replace the timer to make it fail.
var openTimer = func() (io.ReadCloser, error) { return periodicTimer(heartbeatInterval) }

// heartbeat reads the expirations of a timer in the background until it is stopped.
type heartbeat struct {
	timer       io.ReadCloser
	expirations atomic.Uint64
	active      chan struct{} // Closed after the first expiration.
	stopping    atomic.Bool
	ended       chan error // Receives the reason why the reader ended, or nil after a stop.
}

// newHeartbeat returns after the first expiration, so a schedule never starts without a working timer.
// On an error, the timer is closed and its reader has ended.
func newHeartbeat(timer io.ReadCloser, limit time.Duration) (*heartbeat, error) {
	beat := &heartbeat{timer: timer, active: make(chan struct{}), ended: make(chan error, 1)}
	go func() { beat.ended <- beat.read() }()
	select {
	case <-beat.active:
		return beat, nil
	case err := <-beat.ended:
		return nil, errors.Join(err, timer.Close())
	case <-time.After(limit):
		return nil, errors.Join(errors.New("the heartbeat timer does not expire"), beat.stop())
	}
}

func (beat *heartbeat) read() error {
	for {
		var data [8]byte
		n, err := beat.timer.Read(data[:])
		if errors.Is(err, os.ErrClosed) && beat.stopping.Load() {
			return nil
		}
		if err != nil {
			return fmt.Errorf("heartbeat timer: %w", err)
		}
		expired := binary.NativeEndian.Uint64(data[:])
		if n != len(data) || expired == 0 {
			return fmt.Errorf("heartbeat timer: read %d bytes with %d expirations", n, expired)
		}
		if beat.expirations.Add(expired) == expired {
			close(beat.active)
		}
	}
}

// stop ends the reader, waits for it, and reports whether it failed earlier.
func (beat *heartbeat) stop() error {
	beat.stopping.Store(true)
	closed := beat.timer.Close()
	return errors.Join(<-beat.ended, closed)
}

func processCPU() int64 {
	var usage syscall.Rusage
	if err := syscall.Getrusage(syscall.RUSAGE_SELF, &usage); err != nil {
		log.Fatal(err)
	}
	return usage.Utime.Nano() + usage.Stime.Nano()
}

func measure(address string, want workload, clients, perClient, batch int, trace bool, stagger time.Duration, rate int) result {
	results := make([]result, clients)
	var plan *schedule
	if rate > 0 {
		plan = &schedule{clients: clients, batch: batch, rate: rate}
	}
	var traces []workerTrace
	if trace {
		traces = make([]workerTrace, clients)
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
			// A reused connection exists before the schedule starts, so that the start is not a
			// burst of connects. Its connect belongs to no request. With one request per
			// connection, every request includes its connect.
			var opened net.Conn
			var err error
			if plan != nil && batch > 1 {
				opened, err = net.DialTimeout("tcp4", address, timeout)
			}
			ready.Done()
			<-start
			if err != nil {
				results[i].Errors = append(results[i].Errors, err.Error())
				return
			}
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
			results[i] = worker(address, want, perClient, batch, begin, detail, i, plan, opened)
			if detail != nil {
				detail.CompletedNS = time.Since(begin).Nanoseconds()
			}
		}()
	}
	ready.Wait()
	var beat *heartbeat
	var expired uint64
	if plan != nil {
		timer, err := openTimer()
		if err == nil {
			beat, err = newHeartbeat(timer, timeout)
		}
		if err != nil {
			log.Fatal(err)
		}
		expired = beat.expirations.Load()
	}
	cpu := processCPU()
	begin = time.Now()
	if plan != nil {
		plan.begin = begin
	}
	close(start)
	done.Wait()
	out := result{ElapsedNS: time.Since(begin).Nanoseconds(), LatencyNS: []int64{}, Errors: []string{}}
	if plan != nil {
		out.CPUNS = processCPU() - cpu
	}
	if beat != nil {
		out.HeartbeatNS = heartbeatInterval.Nanoseconds()
		out.HeartbeatExpirations = beat.expirations.Load() - expired
		err := beat.stop()
		if err == nil && 2*int64(out.HeartbeatExpirations)*out.HeartbeatNS < out.ElapsedNS {
			// The timer counts missed expirations too, so it covers the whole schedule if it runs.
			err = fmt.Errorf("heartbeat timer: only %d expirations in %d ns", out.HeartbeatExpirations, out.ElapsedNS)
		}
		if err != nil {
			out.HeartbeatError = err.Error()
		}
	}
	out.Workers = traces
	for _, worker := range results {
		out.Connections += worker.Connections
		out.LatencyNS = append(out.LatencyNS, worker.LatencyNS...)
		out.BlockedNS = append(out.BlockedNS, worker.BlockedNS...)
		out.LateNS = append(out.LateNS, worker.LateNS...)
		out.DialNS = append(out.DialNS, worker.DialNS...)
		out.FastLatencyNS = append(out.FastLatencyNS, worker.FastLatencyNS...)
		out.WaitLatencyNS = append(out.WaitLatencyNS, worker.WaitLatencyNS...)
		out.Errors = append(out.Errors, worker.Errors...)
	}
	return out
}

// Private #231 fixed-rate qualification only. The original client remains
// untouched, and its original measure/worker/schedule functions are retained.
const (
	fixedClients = 1024
	fixedBatch = 16
	fixedRate = 1600
	preconnectSpacing = 2 * time.Millisecond
	preconnectMinGap = time.Millisecond
	preconnectBudget = 2500 * time.Millisecond
	preconnectDialBudget = 100 * time.Millisecond
	preconnectFirstAge = 4 * time.Second
	controlBudget = 500 * time.Millisecond
	readyToken = "FANG231_FIXED_READY_V1\n"
	goToken = "FANG231_FIXED_GO_V1\n"
)

type initialRecord struct {
	Ordinal int `json:"ordinal"`
	DialStartNS int64 `json:"dial_start_ns"`
	DialEndNS int64 `json:"dial_end_ns"`
	FirstWriteNS int64 `json:"first_write_ns"`
}

type firstWriteWitness struct {
	origin time.Time
	row *initialRecord
}

func (w *firstWriteWitness) record() bool {
	if w == nil || w.row == nil || w.row.FirstWriteNS != 0 { return false }
	w.row.FirstWriteNS = time.Since(w.origin).Nanoseconds()
	return w.row.DialStartNS >= 0 &&
		w.row.DialEndNS >= w.row.DialStartNS &&
		w.row.FirstWriteNS >= w.row.DialEndNS &&
		w.row.FirstWriteNS-w.row.DialStartNS < int64(preconnectFirstAge)
}

// This seam is private to the research client. Real use always receives the
// monotonic clock, actual bounded sleep and loopback net.DialTimeout; hosted
// finite controls use a deterministic fake clock and socket owner.
type setupClock struct {
	now func() time.Time
	wait func(time.Time)
	dial func(string,time.Duration) (net.Conn,error)
}

type preconnectState struct {
	origin time.Time
	rows []initialRecord
	connections []net.Conn
	durationNS int64
	attempted int
	acquired int
	closed int
	closeErrors int
}

func (s *preconnectState) take(i int) net.Conn {
	if i<0 || i>=len(s.connections) { return nil }
	conn:=s.connections[i]
	s.connections[i]=nil
	return conn
}

func (s *preconnectState) closeUntransferred() {
	for i,conn := range s.connections {
		if conn != nil {
			s.connections[i] = nil
			if conn.Close() != nil { s.closeErrors++ } else { s.closed++ }
		}
	}
}

func pacedOpen(address string, count int, c setupClock) (*preconnectState,bool) {
	s := &preconnectState{origin:c.now()}
	if count < 1 || count > fixedClients { return s,false }
	s.rows=make([]initialRecord,count)
	s.connections=make([]net.Conn,count)
	deadline := s.origin.Add(preconnectBudget)
	var previous time.Time
	for i := 0; i < count; i++ {
		due := s.origin.Add(time.Duration(i)*preconnectSpacing)
		if i > 0 && due.Before(previous.Add(preconnectMinGap)) { due = previous.Add(preconnectMinGap) }
		c.wait(due)
		start := c.now()
		if start.Before(due) || !start.Before(deadline) {
			s.durationNS = start.Sub(s.origin).Nanoseconds()
			return s,false
		}
		timeout := min(preconnectDialBudget,deadline.Sub(start))
		s.attempted++
		conn,err := c.dial(address,timeout)
		end := c.now()
		s.durationNS = end.Sub(s.origin).Nanoseconds()
		if conn != nil {
			s.connections[i] = conn
			s.acquired++
		}
		if err != nil || conn == nil || end.Before(start) || end.After(deadline) || end.Sub(start)>timeout {
			return s,false
		}
		s.rows[i] = initialRecord{Ordinal:i,DialStartNS:start.Sub(s.origin).Nanoseconds(),DialEndNS:end.Sub(s.origin).Nanoseconds()}
		previous = start
	}
	return s,true
}

type preconnectReceipt struct {
	SetupElapsedNS int64 `json:"setup_elapsed_ns"`
	ScheduleOriginNS int64 `json:"schedule_origin_ns"`
	Attempted int `json:"attempted"`
	Acquired int `json:"acquired"`
	Transferred int `json:"transferred"`
	Records []initialRecord `json:"records"`
}

type fixedResult struct {
	result
	Profile string `json:"profile"`
	Preconnect preconnectReceipt `json:"preconnect"`
}

type fixedFailure struct {
	Profile string `json:"profile"`
	Status string `json:"status"`
	Stage string `json:"stage"`
	SetupElapsedNS int64 `json:"setup_elapsed_ns"`
	Attempted int `json:"attempted"`
	Acquired int `json:"acquired"`
	ClosedUntransferred int `json:"closed_untransferred"`
	CloseErrors int `json:"close_errors"`
	Transferred int `json:"transferred"`
	WorkersFinished int `json:"workers_finished"`
	CompletedRequests int `json:"completed_requests"`
	Connections int `json:"connections"`
	WorkerErrors int `json:"worker_errors"`
	HeartbeatFailed bool `json:"heartbeat_failed"`
}

func failureAt(stage string,s *preconnectState) fixedFailure {
	x:=fixedFailure{Profile:"fang-231-fixed-client-v1",Status:"refused",Stage:stage}
	if s != nil {
		x.SetupElapsedNS=s.durationNS
		x.Attempted=s.attempted
		x.Acquired=s.acquired
		x.ClosedUntransferred=s.closed
		x.CloseErrors=s.closeErrors
	}
	return x
}

func controlFile(fd int) (*os.File,error) {
	if fd < 3 || fd > 65535 { return nil,errors.New("control descriptor range") }
	f:=os.NewFile(uintptr(fd),"fixed-control")
	if f == nil { return nil,errors.New("missing control descriptor") }
	info,err:=f.Stat()
	if err!=nil || info.Mode()&os.ModeNamedPipe==0 {
		f.Close()
		return nil,errors.New("control descriptor must be FIFO")
	}
	return f,nil
}

func writeReady(f *os.File) bool {
	if f.SetWriteDeadline(time.Now().Add(controlBudget)) != nil { f.Close(); return false }
	n,err:=io.WriteString(f,readyToken)
	closeErr:=f.Close()
	return err==nil && n==len(readyToken) && closeErr==nil
}

func readGo(f *os.File) bool {
	if f.SetReadDeadline(time.Now().Add(controlBudget)) != nil { f.Close(); return false }
	// The extra byte cap refuses any trailing token or junk. Reading exactly
	// the token requires the parent to close its writer and deliver EOF.
	data,err:=io.ReadAll(io.LimitReader(f,int64(len(goToken)+1)))
	closeErr:=f.Close()
	return err==nil && closeErr==nil && string(data)==goToken
}

func fixedMeasure(address string, count int, readyWriter,goReader *os.File) (fixedResult,*fixedFailure) {
	var empty fixedResult
	clock:=setupClock{
		now:time.Now,
		wait:func(due time.Time){ time.Sleep(time.Until(due)) },
		dial:func(addr string,d time.Duration)(net.Conn,error){ return net.DialTimeout("tcp4",addr,d) },
	}
	s,ok:=pacedOpen(address,fixedClients,clock)
	if !ok {
		readyWriter.Close(); goReader.Close()
		s.closeUntransferred()
		x:=failureAt("preconnect",s);return empty,&x
	}
	var waiting,done sync.WaitGroup
	waiting.Add(fixedClients);done.Add(fixedClients)
	start:=make(chan struct{})
	var release bool
	var begin time.Time
	plan:=&schedule{clients:fixedClients,batch:fixedBatch,rate:fixedRate}
	results:=make([]result,fixedClients)
	want,_:=lookup("json")
	for i:=0;i<fixedClients;i++ {
		go func(i int){
			defer done.Done()
			waiting.Done()
			<-start
			if !release { return }
			conn:=s.take(i)
			if conn==nil {
				results[i].Errors=append(results[i].Errors,"missing exclusive initial socket")
				return
			}
			witness:=firstWriteWitness{origin:s.origin,row:&s.rows[i]}
			results[i]=worker(address,want,count,fixedBatch,begin,nil,i,plan,conn,&witness)
		}(i)
	}
	waiting.Wait()
	abort:=func(stage string,beat *heartbeat)(fixedResult,*fixedFailure){
		close(start);done.Wait()
		readyWriter.Close();goReader.Close()
		s.closeUntransferred()
		x:=failureAt(stage,s)
		if beat!=nil { x.HeartbeatFailed=beat.stop()!=nil }
		return empty,&x
	}
	timer,err:=openTimer()
	if err!=nil { return abort("heartbeat-start",nil) }
	beat,err:=newHeartbeat(timer,250*time.Millisecond)
	if err!=nil { return abort("heartbeat-start",nil) }
	if !writeReady(readyWriter) { return abort("ready",beat) }
	if !readGo(goReader) { return abort("go",beat) }

	// Both observations exclude preconnect and the READY/GO wait. The
	// heartbeat had to be working before READY but its early ticks do not
	// satisfy measured coverage.
	cpu:=processCPU()
	expired:=beat.expirations.Load()
	begin=time.Now()
	plan.begin=begin
	release=true
	close(start)
	done.Wait()
	out:=result{ElapsedNS:time.Since(begin).Nanoseconds(),LatencyNS:[]int64{},Errors:[]string{}}
	out.CPUNS=processCPU()-cpu
	out.HeartbeatNS=heartbeatInterval.Nanoseconds()
	out.HeartbeatExpirations=beat.expirations.Load()-expired
	beatErr:=beat.stop()
	if beatErr==nil && 2*int64(out.HeartbeatExpirations)*out.HeartbeatNS<out.ElapsedNS {
		beatErr=errors.New("fixed heartbeat coverage")
	}
	errorCount:=0
	for _,v:=range results {
		out.Connections+=v.Connections
		out.LatencyNS=append(out.LatencyNS,v.LatencyNS...)
		out.BlockedNS=append(out.BlockedNS,v.BlockedNS...)
		out.LateNS=append(out.LateNS,v.LateNS...)
		out.DialNS=append(out.DialNS,v.DialNS...)
		errorCount+=len(v.Errors)
	}
	// Every goroutine has joined: no remaining setup-owned socket may
	// be silently forgotten or replaced by an extra dial.
	s.closeUntransferred()
	if beatErr!=nil || errorCount!=0 || s.closed!=0 || s.closeErrors!=0 {
		x:=failureAt("worker-or-heartbeat",s)
		x.Transferred=fixedClients;x.WorkersFinished=fixedClients
		x.CompletedRequests=len(out.LatencyNS);x.Connections=out.Connections
		x.WorkerErrors=errorCount;x.HeartbeatFailed=beatErr!=nil
		return empty,&x
	}
	return fixedResult{result:out,Profile:"fang-231-fixed-client-v1",
		Preconnect:preconnectReceipt{SetupElapsedNS:s.durationNS,ScheduleOriginNS:begin.Sub(s.origin).Nanoseconds(),
			Attempted:s.attempted,Acquired:s.acquired,Transferred:fixedClients,Records:s.rows}},nil
}

func main() {
	port:=flag.Int("port",0,"fixed loopback port")
	count:=flag.Int("requests",0,"fixed requests per client")
	readyFD:=flag.Int("ready-fd",-1,"dedicated READY writer")
	goFD:=flag.Int("go-fd",-1,"dedicated GO reader")
	flag.Parse()
	if *port<1 || *port>65535 || (*count!=4 && *count!=64) || *readyFD==*goFD || flag.NArg()!=0 {
		log.Fatal("invalid fixed qualification profile")
	}
	readyWriter,err:=controlFile(*readyFD)
	if err!=nil { log.Fatal("invalid READY descriptor") }
	goReader,err:=controlFile(*goFD)
	if err!=nil { readyWriter.Close();log.Fatal("invalid GO descriptor") }
	debug.SetGCPercent(400)
	address:=net.JoinHostPort("127.0.0.1",strconv.Itoa(*port))
	out,failure:=fixedMeasure(address,*count,readyWriter,goReader)
	if failure!=nil {
		if json.NewEncoder(os.Stdout).Encode(failure)!=nil { log.Fatal("fixed refusal output") }
		os.Exit(1)
	}
	if json.NewEncoder(os.Stdout).Encode(out)!=nil { log.Fatal("fixed result output") }
}
