package main

import (
	"bufio"
	"container/heap"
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

// Research binaries share the exact same source; the hosted build pins
// this selector through an explicit linker assignment. No adaptive mode.
var researchPacer = "spin200"
const timerPacer = "one-shot-timerfd-zero-spin"
const spinPacer = "spin200"
const researchMaxClients = 512
const researchMaxRequests = 120832
const paceReadDeadline = 40 * time.Second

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
	Pacing *pacingRecord `json:"pacing,omitempty"` // Fixed research-only rated evidence.
	WriterError string `json:"writer_error,omitempty"` // Writer control failure, not a counted request error.
}

func (out *result) failed() bool {
	return len(out.Errors) != 0 || out.HeartbeatError != "" || out.WriterError != ""
}

// All offsets use the same monotonic clock origin: batch barrier release.
// Worker and request ordinals are zero-based array indices.
type pacingRecord struct {
	Method string `json:"method"`
	SetupElapsedNS int64 `json:"setup_elapsed_ns"`
	SetupCPUNS int64 `json:"setup_cpu_ns"`
	TimersCreated int `json:"timers_created"`
	TimersClosed int `json:"timers_closed"`
	WorkerTimerArms []int `json:"worker_timer_arms"`
	ReleaseNS []int64 `json:"release_ns"`
	BeforeWriteNS []int64 `json:"before_write_ns"`
	AfterWriteNS []int64 `json:"after_write_ns"`
	Writer *writerEvidence `json:"writer,omitempty"`
}

// One worker alone appends to its preallocated arrays after the barrier.
type pacingTrace struct {
	release, before, after []int64
	arms int
	closed bool
	send writeBoundaries
	writer *singleWriter
	job writerJob
	preconnected bool
	freeAfter, deadlineSet, writeReady, observed, observedSeq, watermark, writeSeq, readResume, closeStart, closeEnd []int64
}

type writeBoundaries struct {
	begin time.Time
	before, after int64
	writer *singleWriter
	job *writerJob
	deadlineSet, readResume int64
	result writerResult
}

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

func exchange(conn net.Conn, reader *bufio.Reader, address string, want workload, data []byte, closeAfter bool, send *writeBoundaries) error {
	if err := conn.SetDeadline(time.Now().Add(timeout)); err != nil {
		return err
	}
	if send!=nil&&send.writer!=nil {send.deadlineSet=time.Since(send.begin).Nanoseconds()}
	request := "GET " + want.path + " HTTP/1.1\r\nHost: " + address + "\r\n"
	if closeAfter {
		request += "Connection: close\r\n"
	}
	request += "\r\n"
	if send!=nil&&send.writer!=nil {
		// Transfer exclusive write lease only after the unchanged deadline
		// and exact request construction. The worker waits for return.
		job:=send.job
		job.conn=conn;job.request=request
		job.ready=time.Since(send.begin).Nanoseconds()
		r:=send.writer.submit(job)
		job.conn=nil;job.request=""
		if r.err!=nil{return r.err}
		send.before=r.before;send.after=r.after;send.result=r
	} else {
		if send != nil {
			send.before = time.Since(send.begin).Nanoseconds()
		}
		n, err := io.WriteString(conn, request)
		if err != nil {
			return err
		}
		if n != len(request) {
			return io.ErrShortWrite
		}
		if send != nil {
			send.after = time.Since(send.begin).Nanoseconds()
		}
	}
	if send!=nil&&send.writer!=nil {send.readResume=time.Since(send.begin).Nanoseconds()}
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
func spinUntil(due time.Time) {
	// Exact old research pacing algorithm (not the uninstrumented old binary).
	const precisionWindow = 200 * time.Microsecond
	for remaining := time.Until(due); remaining > precisionWindow; remaining = time.Until(due) {
		time.Sleep(remaining - precisionWindow)
	}
	for time.Until(due) > 0 {
	}
}

// A timer is created before the barrier, reused exclusively by one
// worker and closed before that worker's final Done. The arm and read
// callables allow finite error controls without changing actual timing.
type oneShotTimer struct {
	arm func(time.Duration) error
	read func([]byte) (int,error)
	close func() error
	arms int
}

var openPacingTimer = openOneShot // Finite hosted tests replace the opener.

func openOneShot(deadline time.Time) (*oneShotTimer,error) {
	const clockMonotonic, closeOnExec, nonblocking = 1, 0x80000, 0x800
	fd, _, errno := syscall.Syscall(syscall.SYS_TIMERFD_CREATE, clockMonotonic, closeOnExec|nonblocking, 0)
	if errno != 0 {
		return nil, os.NewSyscallError("pacing timerfd_create", errno)
	}
	f := os.NewFile(fd,"pacing one-shot")
	if f == nil {
		return nil, errors.Join(errors.New("pacing timerfd invalid file"),syscall.Close(int(fd)))
	}
	if err := f.SetReadDeadline(deadline); err != nil {
		return nil, errors.Join(err,f.Close())
	}
	return &oneShotTimer{
		arm: func(remaining time.Duration) error {
			if remaining <= 0 { return errors.New("pacing invalid relative arm") }
			// it_interval = zero, it_value = relative positive monotonic duration.
			setting := [2]syscall.Timespec{{},syscall.NsecToTimespec(remaining.Nanoseconds())}
			res,_,errno := syscall.Syscall6(syscall.SYS_TIMERFD_SETTIME,fd,0,uintptr(unsafe.Pointer(&setting)),0,0,0)
			if errno != 0 { return os.NewSyscallError("pacing timerfd_settime",errno) }
			if res != 0 { return errors.New("pacing timerfd_settime invalid return") }
			return nil
		},
		read:f.Read,close:f.Close,
	},nil
}

// In timer mode there is no spin, sleep fallback, retry or rearming
// after an event. A malformed or early event refuses the sample.
func (t *oneShotTimer) waitUntil(due time.Time) error {
	remaining := time.Until(due)
	if remaining <= 0 { return nil }
	if err := t.arm(remaining); err != nil { return err }
	t.arms++
	var data [8]byte
	n,err := t.read(data[:])
	if err != nil { return err }
	if n != len(data) || binary.NativeEndian.Uint64(data[:]) != 1 {
		return errors.New("pacing malformed one-shot expiration")
	}
	return nil
}

// Keep the historical three-value helper for existing unit controls;
// actual paced worker sites use awaitPaced with the selected policy.
func (s *schedule) await(worker, request int, free time.Time) (due time.Time, blocked, late int64) {
	due, blocked, late, _, err := s.awaitPaced(worker, request, free, nil, spinPacer)
	if err != nil { panic(err) }
	return due,blocked,late
}

func (s *schedule) awaitPaced(worker, request int, free time.Time, timer *oneShotTimer, method string) (due time.Time, blocked, late, release int64, err error) {
	due = s.begin.Add(s.due(worker,request))
	switch {
	case method == spinPacer && timer == nil: spinUntil(due)
	case timerRelease(method) && timer != nil:
		if err = timer.waitUntil(due); err != nil { return }
	default:
		err = errors.New("pacing method/timer identity mismatch"); return
	}
	observed := time.Now()
	blocked = max(0, free.Sub(due).Nanoseconds())
	late = observed.Sub(due).Nanoseconds() - blocked
	release = observed.Sub(s.begin).Nanoseconds()
	if observed.Before(due) || late < 0 { err = errors.New("pacing early or invalid wake") }
	return
}

// Each worker has at most one connection, with no redirects, retries or pipelining.
// Without a plan, each request starts after the previous response.
func worker(address string, want workload, requests, batch int, begin time.Time, trace *workerTrace, ordinal int, plan *schedule, opened net.Conn, timer *oneShotTimer, pacing *pacingTrace) result {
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
		var blocked, late, dialed, release int64
		if plan != nil {
			var pacingErr error
			start, blocked, late, release, pacingErr = plan.awaitPaced(ordinal, requests-remaining, free, timer, researchPacer)
			if pacingErr != nil {
				if opened != nil { _ = opened.Close(); opened = nil }
				out.Errors = append(out.Errors,pacingErr.Error())
				break
			}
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
				start, blocked, late, release, err = plan.awaitPaced(ordinal, requests-remaining+i-1, free, timer, researchPacer)
				if err != nil { out.Errors = append(out.Errors,err.Error()); break }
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
			var send *writeBoundaries
			if pacing != nil {
				pacing.send = writeBoundaries{begin:begin}
				if pacing.writer!=nil {
					pacing.job.worker=ordinal
					pacing.job.ordinal=(requests-remaining+i-1)*plan.clients+ordinal
					pacing.send.writer=pacing.writer
					pacing.send.job=&pacing.job
				}
				send = &pacing.send
			}
			err = exchange(conn, reader, address, current, currentData, i == onConn,send)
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
				pacing.release = append(pacing.release,release)
				pacing.before = append(pacing.before,send.before)
				pacing.after = append(pacing.after,send.after)
				if pacing.writer!=nil{
					pacing.deadlineSet=append(pacing.deadlineSet,send.deadlineSet)
					pacing.writeReady=append(pacing.writeReady,send.result.ready)
					pacing.observed=append(pacing.observed,send.result.observed)
					pacing.observedSeq=append(pacing.observedSeq,send.result.observedSeq)
					pacing.watermark=append(pacing.watermark,send.result.watermark)
					pacing.writeSeq=append(pacing.writeSeq,send.result.writeSeq)
					pacing.readResume=append(pacing.readResume,send.readResume)
					pacing.closeStart=append(pacing.closeStart,0)
					pacing.closeEnd=append(pacing.closeEnd,0)
				}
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
			// Existing free boundary: after validated metrics, before close.
			if pacing!=nil&&pacing.writer!=nil{pacing.freeAfter=append(pacing.freeAfter,free.Sub(begin).Nanoseconds())}
		}
		var last *requestTrace
		if trace != nil && err == nil {
			last = &trace.Requests[len(trace.Requests)-1]
			last.CloseStartNS = time.Since(begin).Nanoseconds()
		}
		var closeIndex int=-1
		if pacing!=nil&&pacing.writer!=nil&&err==nil {
			closeIndex=len(pacing.closeStart)-1
			pacing.closeStart[closeIndex]=time.Since(begin).Nanoseconds()
		}
		conn.Close()
		if closeIndex>=0 {pacing.closeEnd[closeIndex]=time.Since(begin).Nanoseconds()}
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
	var plan *schedule
	var timers []*oneShotTimer
	var pacing []pacingTrace
	var writer *singleWriter
	var setupCPU int64
	var setupOrigin time.Time
	if rate > 0 {
		if clients < 1 || clients > researchMaxClients || perClient < 1 ||
			perClient > researchMaxRequests / clients || !validPacer(researchPacer) {
			return result{LatencyNS:[]int64{},Errors:[]string{"invalid fixed research pacing roster"}}
		}
		setupCPU,setupOrigin = processCPU(),time.Now()
		plan = &schedule{clients: clients, batch: batch, rate: rate}
		pacing = make([]pacingTrace,clients)
		if timerRelease(researchPacer) {
			timers = make([]*oneShotTimer,0,clients)
			for i:=0;i<clients;i++ {
				timer,err := openPacingTimer(setupOrigin.Add(paceReadDeadline))
				if err != nil {
					for _,opened := range timers { err = errors.Join(err,opened.close()) }
					return result{LatencyNS:[]int64{},Errors:[]string{err.Error()}}
				}
				timers = append(timers,timer)
			}
		}
		if researchPacer==writerPacer {
			wake,err:=openWriterIO()
			if err!=nil{
				for _,opened:=range timers {err=errors.Join(err,opened.close())}
				return result{LatencyNS:[]int64{},Errors:[]string{err.Error()}}
			}
			writer=makeWriter(clients,perClient,rate,setupOrigin.Add(paceReadDeadline),wake)
		}
	}
	results := make([]result, clients)
	var traces []workerTrace
	if trace {
		traces = make([]workerTrace, clients)
	}
	var begin time.Time
	var setupFailure error // Published only by closing start, before any worker dispatch.
	var ready, done sync.WaitGroup
	ready.Add(clients)
	done.Add(clients)
	start := make(chan struct{})
	for i := range clients {
		go func() {
			defer done.Done()
			if writer!=nil {defer func(){
				if results[i].failed(){writer.abort(errors.New("writer worker failed"))}
			}()}
			var timer *oneShotTimer
			var observation *pacingTrace
			if plan != nil {
				observation = &pacing[i]
				observation.release = make([]int64,0,perClient)
				observation.before = make([]int64,0,perClient)
				observation.after = make([]int64,0,perClient)
				if writer!=nil {
					observation.writer=writer
					observation.job.result=make(chan writerResult,1)
					observation.freeAfter=make([]int64,0,perClient)
					observation.deadlineSet=make([]int64,0,perClient)
					observation.writeReady=make([]int64,0,perClient)
					observation.observed=make([]int64,0,perClient)
					observation.observedSeq=make([]int64,0,perClient)
					observation.watermark=make([]int64,0,perClient)
					observation.writeSeq=make([]int64,0,perClient)
					observation.readResume=make([]int64,0,perClient)
					observation.closeStart=make([]int64,0,perClient)
					observation.closeEnd=make([]int64,0,perClient)
				}
				if timerRelease(researchPacer) {
					timer = timers[i]
					defer func(){
						observation.arms = timer.arms
						if err := timer.close(); err != nil { results[i].Errors = append(results[i].Errors,err.Error()) } else { observation.closed = true }
					}()
				}
			}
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
				if observation!=nil&&writer!=nil&&err==nil&&opened!=nil {observation.preconnected=true}
			}
			ready.Done()
			<-start
			if setupFailure != nil {
				if opened != nil {
					if closeErr := opened.Close(); closeErr != nil { results[i].Errors = append(results[i].Errors,closeErr.Error()) }
				}
				return
			}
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
			results[i] = worker(address, want, perClient, batch, begin, detail, i, plan, opened, timer, observation)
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
			setupFailure = err
		} else {
			expired = beat.expirations.Load()
		}
	}
	cpu := processCPU()
	begin = time.Now()
	if plan != nil {
		plan.begin = begin
	}
	if writer!=nil {
		if setupFailure!=nil {writer.abort(setupFailure)}
		go writer.run(begin)
	}
	close(start)
	done.Wait()
	var writerDone writerFinal
	if writer!=nil{
		writer.requestFinish()
		writerDone=<-writer.done
	}
	out := result{ElapsedNS: time.Since(begin).Nanoseconds(), LatencyNS: []int64{}, Errors: []string{}}
	if plan != nil {
		out.CPUNS = processCPU() - cpu
		out.Pacing = &pacingRecord{Method:researchPacer,SetupElapsedNS:begin.Sub(setupOrigin).Nanoseconds(),SetupCPUNS:cpu-setupCPU,
			TimersCreated:len(timers),WorkerTimerArms:make([]int,0,clients),
			ReleaseNS:make([]int64,0,clients*perClient),BeforeWriteNS:make([]int64,0,clients*perClient),AfterWriteNS:make([]int64,0,clients*perClient)}
		if writer!=nil {
			size:=clients*perClient
			out.Pacing.Writer=&writerEvidence{Counts:writerDone.counts,
				FreeAfterNS:make([]int64,0,size),DeadlineSetNS:make([]int64,0,size),
				WriteReadyNS:make([]int64,0,size),ObservedNS:make([]int64,0,size),
				ObservedSeq:make([]int64,0,size),Watermark:make([]int64,0,size),WriteSeq:make([]int64,0,size),
				ReadResumeNS:make([]int64,0,size),CloseStartNS:make([]int64,0,size),CloseEndNS:make([]int64,0,size)}
			if writerDone.err!=nil {out.WriterError=writerDone.err.Error()}
		}
		for _,p := range pacing {
			if writer!=nil {
				record:=out.Pacing.Writer
				if p.preconnected {record.Counts.Preconnected++}
				record.FreeAfterNS=append(record.FreeAfterNS,p.freeAfter...)
				record.DeadlineSetNS=append(record.DeadlineSetNS,p.deadlineSet...)
				record.WriteReadyNS=append(record.WriteReadyNS,p.writeReady...)
				record.ObservedNS=append(record.ObservedNS,p.observed...)
				record.ObservedSeq=append(record.ObservedSeq,p.observedSeq...)
				record.Watermark=append(record.Watermark,p.watermark...)
				record.WriteSeq=append(record.WriteSeq,p.writeSeq...)
				record.ReadResumeNS=append(record.ReadResumeNS,p.readResume...)
				record.CloseStartNS=append(record.CloseStartNS,p.closeStart...)
				record.CloseEndNS=append(record.CloseEndNS,p.closeEnd...)
			}
			out.Pacing.WorkerTimerArms = append(out.Pacing.WorkerTimerArms,p.arms)
			if p.closed { out.Pacing.TimersClosed++ }
			out.Pacing.ReleaseNS = append(out.Pacing.ReleaseNS,p.release...)
			out.Pacing.BeforeWriteNS = append(out.Pacing.BeforeWriteNS,p.before...)
			out.Pacing.AfterWriteNS = append(out.Pacing.AfterWriteNS,p.after...)
		}
	}
	if setupFailure != nil { out.HeartbeatError = setupFailure.Error() }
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

func main() {
	if len(os.Args)==2 && os.Args[1]=="--research-pacing-identity" {
		if !validPacer(researchPacer) { log.Fatal("invalid fixed pacing selector") }
		if err:=json.NewEncoder(os.Stdout).Encode(map[string]string{"method":researchPacer,"scope":"565-generator-research-only"});err!=nil {log.Fatal(err)}
		return
	}
	port := flag.Int("port", 0, "server loopback port")
	clients := flag.Int("clients", 1, "simultaneous sequential clients")
	perClient := flag.Int("requests", 1, "requests per client")
	batch := flag.Int("batch", 1, "maximum requests per connection")
	name := flag.String("workload", "plaintext", "plaintext, static JSON, or alternating mixed workload")
	trace := flag.Bool("trace", false, "record diagnostic worker timelines")
	stagger := flag.Duration("stagger", 0, "spread worker starts across this interval")
	rate := flag.Int("rate", 0, "requests per second offered by all clients together; zero sends each request after the last response")
	flag.Parse()
	want, ok := lookup(*name)
	if *port < 1 || *port > 65535 || *clients < 1 || *clients > 1024 ||
		*perClient < 1 || *perClient > 4096 || *batch < 1 || *batch > 100 ||
		*stagger < 0 || *stagger > time.Second || *rate < 0 || *rate > 1_000_000 ||
		(*rate > 0 && (*trace || *stagger > 0)) || !ok || flag.NArg() != 0 {
		log.Fatal("invalid loopback benchmark workload")
	}
	address := net.JoinHostPort("127.0.0.1", strconv.Itoa(*port))
	if *rate > 0 {
		// Collect garbage less often, because a collection delays the sends that are due.
		debug.SetGCPercent(400)
	}
	out := measure(address, want, *clients, *perClient, *batch, *trace, *stagger, *rate)
	if err := json.NewEncoder(os.Stdout).Encode(out); err != nil {
		log.Fatal(err)
	}
	if out.failed() {
		os.Exit(1)
	}
}

// Private research-only paced writer. Retains the exact worker timerfd
// releases; this owner serializes only the existing small request write.
const writerPacer = "timerfd-release-paced-single-writer"
const writerWatchdogMS = 100

func timerRelease(method string) bool { return method == timerPacer || method == writerPacer }
func validPacer(method string) bool { return method == spinPacer || timerRelease(method) }

func writerGap(rate int) int64 {
	if rate <= 0 || rate > 1000000 { return 0 }
	ceil := func(a,b int64) int64 { return (a+b-1)/b }
	r := int64(rate)
	l1 := ceil(r*1250000,1000000000)+1
	l10 := ceil(r*11000000,1000000000)+1
	return max(ceil(1000000,l1),ceil(10000000,l10))
}

type writerResult struct {
	ordinal int
	ready, observed, before, after int64
	observedSeq, watermark, writeSeq int64
	err error
}
type writerJob struct {
	worker, ordinal int
	conn net.Conn
	request string
	ready, observed, observedSeq int64
	result chan writerResult
}
type writerHeap []*writerJob
func (h writerHeap) Len() int { return len(h) }
func (h writerHeap) Less(i,j int) bool { return h[i].ordinal<h[j].ordinal }
func (h writerHeap) Swap(i,j int) { h[i],h[j]=h[j],h[i] }
func (h *writerHeap) Push(value any) { *h=append(*h,value.(*writerJob)) }
func (h *writerHeap) Pop() any {
	a:=*h
	last:=len(a)-1
	job:=a[last]
	a[last]=nil
	*h=a[:last]
	return job
}

type writerCounters struct {
	GapNS int64 `json:"minimum_gap_ns"`
	Published int `json:"published"`
	Notified int `json:"notified"`
	Observed int `json:"observed"`
	Reserved int `json:"reserved"`
	Writes int `json:"writes"`
	Returned int `json:"returned"`
	FinishNotify int `json:"finish_notify"`
	EventReadSum uint64 `json:"event_read_sum"`
	EventReads int `json:"event_reads"`
	TimerArms int `json:"writer_timer_arms"`
	TimerFired int `json:"writer_timer_fired"`
	TimerCancelled int `json:"writer_timer_cancelled"`
	Interrupted int `json:"interrupted_wait_or_read"`
	MaxQueue int `json:"max_queue"`
	MaxHeap int `json:"max_heap"`
	TimerCreated int `json:"writer_timer_created"`
	EventCreated int `json:"eventfd_created"`
	EpollCreated int `json:"epoll_created"`
	TimerClosed int `json:"writer_timer_closed"`
	EventClosed int `json:"eventfd_closed"`
	EpollClosed int `json:"epoll_closed"`
	FinishReconciled bool `json:"finish_reconciled"`
	AdmissionClosed bool `json:"admission_closed"`
	LeasesEmpty bool `json:"leases_empty"`
	Preconnected int `json:"preconnected"`
}
type writerEvidence struct {
	Counts writerCounters `json:"counts"`
	FreeAfterNS []int64 `json:"free_after_ns"`
	DeadlineSetNS []int64 `json:"deadline_set_ns"`
	WriteReadyNS []int64 `json:"write_ready_ns"`
	ObservedNS []int64 `json:"observed_ns"`
	ObservedSeq []int64 `json:"observed_seq"`
	Watermark []int64 `json:"decision_watermark"`
	WriteSeq []int64 `json:"write_seq"`
	ReadResumeNS []int64 `json:"read_resume_ns"`
	CloseStartNS []int64 `json:"close_start_ns"`
	CloseEndNS []int64 `json:"close_end_ns"`
}
type writerFinal struct { counts writerCounters; err error }

// Only the writer uses the timer, epoll, and eventfd read; publishers
// increment eventfd under the same mutex used for the owner's snapshot.
type writerIO struct {
	// nil in the actual opened writer; fake-time finite controls only.
	clock func() time.Time
	notify func() error
	drain func() (uint64,error)
	arm func(time.Duration) error
	expire func() (uint64,error)
	wait func() (int,error) // bit1 eventfd, bit2 timerfd; zero watchdog
	close func() (int,int,int,error) // timer,event,epoll positive close counts
}

func openWriterIO() (*writerIO,error) {
	const mono,clo,nonblock=1,0x80000,0x800
	timerV,_,eno:=syscall.Syscall(syscall.SYS_TIMERFD_CREATE,mono,clo|nonblock,0)
	if eno!=0 { return nil,os.NewSyscallError("writer timerfd_create",eno) }
	timer:=int(timerV)
	eventV,_,eno:=syscall.Syscall(syscall.SYS_EVENTFD2,0,clo|nonblock,0)
	if eno!=0 { return nil,errors.Join(os.NewSyscallError("writer eventfd",eno),syscall.Close(timer)) }
	event:=int(eventV)
	poll,err:=syscall.EpollCreate1(syscall.EPOLL_CLOEXEC)
	if err!=nil { return nil,errors.Join(err,syscall.Close(event),syscall.Close(timer)) }
	for _,fd:=range []int{event,timer} {
		reg:=syscall.EpollEvent{Events:syscall.EPOLLIN,Fd:int32(fd)}
		if err:=syscall.EpollCtl(poll,syscall.EPOLL_CTL_ADD,fd,&reg);err!=nil{
			return nil,errors.Join(err,syscall.Close(poll),syscall.Close(event),syscall.Close(timer))
		}
	}
	readCounter:=func(fd int)(uint64,error){
		var b [8]byte
		n,err:=syscall.Read(fd,b[:])
		if err!=nil { return 0,err }
		if n!=8 { return 0,errors.New("writer malformed counter") }
		v:=binary.NativeEndian.Uint64(b[:])
		if v==0 { return 0,errors.New("writer zero counter") }
		return v,nil
	}
	return &writerIO{
		notify:func()error{
			var b [8]byte
			binary.NativeEndian.PutUint64(b[:],1)
			n,err:=syscall.Write(event,b[:])
			if err!=nil { return err }; if n!=8 { return io.ErrShortWrite }; return nil
		},
		drain:func()(uint64,error){
			v,err:=readCounter(event)
			if errors.Is(err,syscall.EAGAIN){return 0,nil}
			return v,err
		},
		arm:func(wait time.Duration)error{
			if wait<=0 { return errors.New("writer nonpositive timer") }
			setting:=[2]syscall.Timespec{{},syscall.NsecToTimespec(wait.Nanoseconds())}
			res,_,eno:=syscall.Syscall6(syscall.SYS_TIMERFD_SETTIME,uintptr(timer),0,uintptr(unsafe.Pointer(&setting)),0,0,0)
			if eno!=0 { return os.NewSyscallError("writer timerfd_settime",eno) }
			if res!=0 { return errors.New("writer invalid arm return") }; return nil
		},
		expire:func()(uint64,error){return readCounter(timer)},
		wait:func()(int,error){
			var events [2]syscall.EpollEvent
			n,err:=syscall.EpollWait(poll,events[:],writerWatchdogMS)
			if err!=nil { return 0,err }
			if n<0||n>len(events){return 0,errors.New("writer malformed epoll count")}
			mask:=0
			for i:=0;i<n;i++{
				e:=events[i]
				if e.Events!=syscall.EPOLLIN { return 0,errors.New("writer invalid epoll event") }
				switch int(e.Fd) {
				case event: if mask&1!=0 { return 0,errors.New("writer duplicate eventfd readiness") }; mask|=1
				case timer: if mask&2!=0 { return 0,errors.New("writer duplicate timer readiness") }; mask|=2
				default: return 0,errors.New("writer unknown readiness")
				}
			}
			return mask,nil
		},
		close:func()(int,int,int,error){
			a,b,c:=syscall.Close(timer),syscall.Close(event),syscall.Close(poll)
			at,be,cp:=0,0,0
			if a==nil { at=1 }; if b==nil { be=1 }; if c==nil { cp=1 }
			return at,be,cp,errors.Join(a,b,c)
		},
	},nil
}

type singleWriter struct {
	mu sync.Mutex
	io *writerIO
	clients,perClient,rate int
	deadline time.Time
	admission bool
	finish bool
	abortErr error
	queue []*writerJob
	ready writerHeap
	leased []bool
	next []int
	inflight *writerJob
	stats writerCounters
	done chan writerFinal
}
func makeWriter(clients, perClient, rate int, deadline time.Time, wake *writerIO) *singleWriter {
	return &singleWriter{io:wake,clients:clients,perClient:perClient,rate:rate,deadline:deadline,admission:true,
		queue:make([]*writerJob,0,clients),ready:make(writerHeap,0,clients),
		leased:make([]bool,clients),next:make([]int,clients),done:make(chan writerFinal,1),
		stats:writerCounters{GapNS:writerGap(rate),TimerCreated:1,EventCreated:1,EpollCreated:1}}
}
func (w *singleWriter) abortLocked(err error) {
	if w.abortErr==nil{ w.abortErr=err }
	w.admission=false
}
func (w *singleWriter) abort(err error){
	w.mu.Lock();w.abortLocked(err);w.mu.Unlock()
}

// Publication and nonblocking wake are one critical section. An error
// after enqueue still leaves an exact queued lease to return on abort.
func(w *singleWriter) publishLocked(job *writerJob) (bool,error){
	if !w.admission||w.finish||w.abortErr!=nil { return false,errors.New("writer admission closed") }
	i:=job.worker
	if i<0||i>=w.clients||w.leased[i]||w.next[i]>=w.perClient||
		job.ordinal!=w.next[i]*w.clients+i||job.result==nil||cap(job.result)!=1||len(job.result)!=0||
		job.conn==nil||len(job.request)==0||job.ready<int64(job.ordinal)*1000000000/int64(w.rate)||
		len(w.queue)>=w.clients {
		err:=errors.New("writer invalid publication");w.abortLocked(err);return false,err
	}
	w.leased[i]=true;w.next[i]++
	w.queue=append(w.queue,job);w.stats.Published++
	w.stats.MaxQueue=max(w.stats.MaxQueue,len(w.queue))
	if err:=w.io.notify();err!=nil {
		w.abortLocked(err)
		return true,err
	}
	w.stats.Notified++
	return true,nil
}
func(w *singleWriter) submit(job *writerJob) writerResult {
	w.mu.Lock()
	published,err:=w.publishLocked(job)
	w.mu.Unlock()
	if !published { return writerResult{ordinal:job.ordinal,err:err} }
	// Once queued the worker must wait for the definitive returned lease,
	// even when eventfd notification failed. Never close a leased socket.
	r:=<-job.result
	if r.ordinal!=job.ordinal {
		bad:=errors.New("writer result ordinal mismatch");w.abort(bad)
		return writerResult{ordinal:job.ordinal,err:bad}
	}
	return r
}
func(w *singleWriter) requestFinish(){
	w.mu.Lock();defer w.mu.Unlock()
	if w.abortErr!=nil {return}
	if !w.admission||w.finish { w.abortLocked(errors.New("writer duplicate finish"));return }
	w.admission=false;w.finish=true
	if err:=w.io.notify();err!=nil {w.abortLocked(err);return}
	w.stats.FinishNotify=1
}

// Both read-counter and queue snapshot are under publication mutex.
// A coalesced count need not correspond to this specific queue batch.
func(w *singleWriter) now() time.Time {
	if w.io.clock!=nil{return w.io.clock()}
	return time.Now()
}
func(w *singleWriter) since(begin time.Time) int64{
	if w.io.clock!=nil{return w.io.clock().Sub(begin).Nanoseconds()}
	return time.Since(begin).Nanoseconds()
}
func(w *singleWriter) until(target time.Time) time.Duration{
	if w.io.clock!=nil{return target.Sub(w.io.clock())}
	return time.Until(target)
}
func(w *singleWriter) observeLocked(begin time.Time) error{
	value,err:=w.io.drain()
	if err!=nil {return err}
	if value!=0 {
		w.stats.EventReads++
		if w.stats.EventReadSum>uint64(w.clients*w.perClient+1)||value>uint64(w.clients*w.perClient+1)-w.stats.EventReadSum {return errors.New("writer excessive event count")}
		w.stats.EventReadSum+=value
	}
	if w.abortErr!=nil{return w.abortErr}
	for i,job:=range w.queue{
		if job==nil||job.worker<0||job.worker>=w.clients||!w.leased[job.worker]||len(w.ready)>=w.clients {return errors.New("writer invalid observed queue")}
		w.stats.Observed++
		job.observedSeq=int64(w.stats.Observed)
		job.observed=w.since(begin)
		if job.observed<job.ready { return errors.New("writer observed before ready") }
		heap.Push(&w.ready,job)
		w.queue[i]=nil
	}
	w.queue=w.queue[:0]
	w.stats.MaxHeap=max(w.stats.MaxHeap,len(w.ready))
	return nil
}

// Selection and QUEUED->WRITING reservation are one locked transition.
func(w *singleWriter) reserveLocked(now,last int64,armed bool)(*writerJob,writerResult){
	var r writerResult
	if !w.admission||w.abortErr!=nil||w.finish||armed||len(w.ready)==0||w.inflight!=nil{return nil,r}
	job:=w.ready[0]
	due:=int64(job.ordinal)*1000000000/int64(w.rate)
	if last>=0&&last+w.stats.GapNS>due{due=last+w.stats.GapNS}
	if now<due||now<job.observed{return nil,r}
	heap.Pop(&w.ready)
	w.inflight=job;w.stats.Reserved++
	r=writerResult{ordinal:job.ordinal,ready:job.ready,observed:job.observed,
		observedSeq:job.observedSeq,watermark:int64(w.stats.Observed),writeSeq:int64(w.stats.Reserved)}
	return job,r
}
func(w *singleWriter) returnLocked(job *writerJob,r writerResult)error{
	if job==nil||job.worker<0||job.worker>=w.clients||!w.leased[job.worker]||
		r.ordinal!=job.ordinal||len(job.result)!=0{return errors.New("writer invalid lease return")}
	// Never access job after delivering result: the worker may reuse it.
	i:=job.worker
	ch:=job.result
	w.leased[i]=false;w.stats.Returned++
	ch<-r
	return nil
}
func(w *singleWriter) cancelLocked(cause error) error{
	var err error
	for i,job:=range w.queue{
		if job!=nil {err=errors.Join(err,w.returnLocked(job,writerResult{ordinal:job.ordinal,err:cause}))}
		w.queue[i]=nil
	}
	w.queue=w.queue[:0]
	for len(w.ready)>0{
		job:=heap.Pop(&w.ready).(*writerJob)
		err=errors.Join(err,w.returnLocked(job,writerResult{ordinal:job.ordinal,err:cause}))
	}
	if w.inflight!=nil {err=errors.Join(err,errors.New("writer unresolved inflight lease"))}
	return err
}

func(w *singleWriter) loop(begin time.Time) error{
	var last int64=-1
	var armed bool
	var target int64
	defer func(){if armed {w.stats.TimerCancelled++}}()
	for {
		if !w.now().Before(w.deadline){return errors.New("writer deadline")}
		w.mu.Lock()
		err:=w.observeLocked(begin)
		if errors.Is(err,syscall.EINTR){w.stats.Interrupted++;w.mu.Unlock();continue}
		if err!=nil {w.mu.Unlock();return err}
		if w.finish {
			total:=w.clients*w.perClient
			ok:=!w.admission&&w.stats.FinishNotify==1&&w.stats.Published==total&&w.stats.Notified==total&&
				w.stats.Observed==total&&w.stats.Reserved==total&&w.stats.Writes==total&&w.stats.Returned==total&&
				w.stats.EventReadSum==uint64(total+1)&&len(w.queue)==0&&len(w.ready)==0&&w.inflight==nil&&
				!armed&&w.stats.TimerArms==w.stats.TimerFired
			for i,v:=range w.leased {ok=ok&&!v&&w.next[i]==w.perClient}
			if !ok {w.mu.Unlock();return errors.New("writer finish reconciliation")}
			// No publisher can add after finish. Prove final counter drained.
			extra,drainErr:=w.io.drain()
			if errors.Is(drainErr,syscall.EINTR){w.stats.Interrupted++;w.mu.Unlock();continue}
			if drainErr!=nil||extra!=0 {w.mu.Unlock();return errors.New("writer nonempty final counter")}
			w.stats.FinishReconciled=true
			w.mu.Unlock();return nil
		}
		job,r:=w.reserveLocked(w.since(begin),last,armed)
		if job==nil&&len(w.ready)>0&&!armed {
			// Snapshot/abort/arm decision under the same mutex. This
			// nonblocking timer syscall never holds it over a write.
			target=int64(w.ready[0].ordinal)*1000000000/int64(w.rate)
			if last>=0&&last+w.stats.GapNS>target {target=last+w.stats.GapNS}
			remaining:=w.until(begin.Add(time.Duration(target)))
			if remaining<=0 {w.mu.Unlock();continue}
			if err:=w.io.arm(remaining);err!=nil {w.abortLocked(err);w.mu.Unlock();return err}
			armed=true;w.stats.TimerArms++
		}
		w.mu.Unlock()
		if job!=nil {
			// The reservation already owns this lease. No mutex is held
			// across the potentially blocking actual original write.
			due:=int64(job.ordinal)*1000000000/int64(w.rate)
			gateNow:=w.since(begin)
			if gateNow<due||gateNow<r.observed||(last>=0&&gateNow-last<w.stats.GapNS){
				r.err=errors.New("writer invalid start boundary")
			}else{
				// Gate arithmetic is complete. Preserve immediate actual
				// before-WriteString observation, not a precheck stamp.
				r.before=w.since(begin)
				n,writeErr:=io.WriteString(job.conn,job.request)
				r.err=writeErr
				if r.err==nil&&n!=len(job.request){r.err=io.ErrShortWrite}
				if r.err==nil {
					r.after=w.since(begin)
					if r.before<gateNow||r.after<r.before{r.err=errors.New("writer nonmonotonic write boundary")}else{last=r.before}
				}
			}
			w.mu.Lock()
			if w.inflight!=job {w.abortLocked(errors.New("writer inflight mismatch"))}
			w.inflight=nil
			if r.err==nil {w.stats.Writes++}else{w.abortLocked(r.err)}
			returnErr:=w.returnLocked(job,r)
			if returnErr!=nil {w.abortLocked(returnErr)}
			cause:=w.abortErr
			w.mu.Unlock()
			if cause!=nil{return cause}
			continue
		}
		mask,err:=w.io.wait()
		if errors.Is(err,syscall.EINTR){w.stats.Interrupted++;continue}
		if err!=nil{return err}
		if mask&2!=0{
			if !armed{return errors.New("writer unexpected timer readiness")}
			v,err:=w.io.expire()
			if errors.Is(err,syscall.EINTR){w.stats.Interrupted++;continue}
			if err!=nil{return err}
			if v!=1||w.since(begin)<target{return errors.New("writer malformed or early timer")}
			armed=false;w.stats.TimerFired++
		}
		// 100ms watchdog is only abort/deadline reevaluation, never
		// permission to bypass an armed timer.
		if mask==0&&armed&&w.since(begin)>=target{return errors.New("writer missed timer event")}
	}
}
func(w *singleWriter) run(begin time.Time){
	err:=w.loop(begin)
	w.mu.Lock()
	if err!=nil{w.abortLocked(err);err=errors.Join(err,w.cancelLocked(err))}
	w.stats.AdmissionClosed=!w.admission
	w.stats.LeasesEmpty=w.inflight==nil&&len(w.ready)==0&&len(w.queue)==0
	for _,v:=range w.leased{w.stats.LeasesEmpty=w.stats.LeasesEmpty&&!v}
	// Admission has closed and all publisher increments completed
	// under this mutex. No producer can touch the FDs from here.
	w.mu.Unlock()
	a,b,c,closeErr:=w.io.close()
	w.stats.TimerClosed=a;w.stats.EventClosed=b;w.stats.EpollClosed=c
	err=errors.Join(err,closeErr)
	if err==nil&&(!w.stats.FinishReconciled||!w.stats.AdmissionClosed||!w.stats.LeasesEmpty||a!=1||b!=1||c!=1){
		err=errors.New("writer invalid final cleanup")
	}
	w.done<-writerFinal{counts:w.stats,err:err}
}

// Shared exact Linux interruption identity for private finite controls.
func writerInterruptedError() error {return syscall.EINTR}
func writerWouldBlockError() error {return syscall.EAGAIN}
