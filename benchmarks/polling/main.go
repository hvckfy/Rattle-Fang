// Command polling offers GET /plaintext at a fixed rate, or as fast as the server answers, without ever sleeping.
//
// Each thread has a CPU and a share of the clients of its own, and polls their connections in a loop. A client that
// sleeps sends late and reads late, and the server pays for waking it. The options and the output are those of the
// request generator in ../client, as far as apart.py needs them.
package main

import (
	"bytes"
	"encoding/binary"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"log"
	"os"
	"runtime"
	"runtime/debug"
	"sync"
	"syscall"
	"time"
	"unsafe"
)

const (
	timeout     = 8 * time.Second
	contentType = "text/plain; charset=utf-8"
	body        = "Hello, World!"
)

type result struct {
	ElapsedNS   int64    `json:"elapsed_ns"`
	Connections int      `json:"connections"`
	LatencyNS   []int64  `json:"latency_ns"`
	Errors      []string `json:"errors"`

	// With a rate, the latency counts from the time at which a request is due. These parts of it are in the same
	// order: the wait for the previous response of the client, the late send and the connect.
	BlockedNS []int64 `json:"blocked_ns,omitempty"`
	LateNS    []int64 `json:"late_ns,omitempty"`
	DialNS    []int64 `json:"dial_ns,omitempty"`
	CPUNS     int64   `json:"cpu_ns,omitempty"`

	// The time from each send until the kernel received the response, in the same order, and the difference between
	// the wall clock and the monotonic clock over the schedule.
	ArrivalNS    []int64 `json:"arrival_ns,omitempty"`
	ClockDriftNS int64   `json:"clock_drift_ns,omitempty"`
}

type load struct {
	address                             syscall.SockaddrInet4
	concurrency, perClient, batch, rate int
	arrivals                            bool
	begin                               time.Time
}

// firstBatch spreads the reconnects of the clients if there is a rate.
func (load *load) firstBatch(ordinal int) int {
	if load.rate == 0 {
		return load.batch
	}
	return load.batch - ordinal*load.batch/load.concurrency
}

// client has at most one request in flight. All times are nanoseconds since the beginning of the load.
type client struct {
	out     result
	ordinal int
	fd      int // Negative without a connection.
	left    int // The requests that the connection still carries.
	next    int // The number of the request in flight, or of the next one.
	busy    bool
	stopped bool
	due     int64
	free    int64 // The end of the previous response.
	sent    int64
	blocked int64
	late    int64
	dialed  int64
	wall    int64 // The wall clock at the send, for the comparison with the receive time.
	arrival int64
	got     int
	buffer  [1024]byte
}

// socket receives without blocking. It reuses the structures of the system call.
type socket struct {
	vector  syscall.Iovec
	message syscall.Msghdr
	control [receiveTimeSize]byte
}

// A control message with a receive time has a header of 16 bytes and a timespec.
const receiveTimeSize = 32

// receiveTime returns the CLOCK_REALTIME value of the only control message.
func receiveTime(control []byte) (int64, bool) {
	if len(control) != receiveTimeSize || binary.NativeEndian.Uint64(control) != receiveTimeSize ||
		binary.NativeEndian.Uint32(control[8:]) != syscall.SOL_SOCKET ||
		binary.NativeEndian.Uint32(control[12:]) != syscall.SCM_TIMESTAMPNS {
		return 0, false
	}
	seconds, rest := binary.NativeEndian.Uint64(control[16:]), binary.NativeEndian.Uint64(control[24:])
	return int64(seconds)*int64(time.Second) + int64(rest), true
}

// receive returns the length of the data and its control messages.
func (socket *socket) receive(fd int, p []byte) (int, []byte, error) {
	socket.vector.Base = &p[0]
	socket.vector.SetLen(len(p))
	socket.message.Iov, socket.message.Iovlen = &socket.vector, 1
	socket.message.Control = &socket.control[0]
	for {
		socket.message.Controllen = receiveTimeSize
		n, _, failure := syscall.RawSyscall(syscall.SYS_RECVMSG, uintptr(fd),
			uintptr(unsafe.Pointer(&socket.message)), syscall.MSG_DONTWAIT)
		if failure == 0 {
			return int(n), socket.control[:socket.message.Controllen], nil
		}
		if failure != syscall.EINTR {
			return 0, nil, failure
		}
	}
}

func connect(address *syscall.SockaddrInet4, arrivals bool) (int, error) {
	fd, err := syscall.Socket(syscall.AF_INET, syscall.SOCK_STREAM|syscall.SOCK_CLOEXEC, 0)
	if err != nil {
		return -1, os.NewSyscallError("socket", err)
	}
	err = os.NewSyscallError("setsockopt", syscall.SetsockoptInt(fd, syscall.IPPROTO_TCP, syscall.TCP_NODELAY, 1))
	if err == nil && arrivals {
		err = os.NewSyscallError("setsockopt", syscall.SetsockoptInt(fd, syscall.SOL_SOCKET, syscall.SO_TIMESTAMPNS, 1))
	}
	if err == nil {
		// Over loopback, the connect ends before the server accepts.
		err = os.NewSyscallError("connect", syscall.Connect(fd, address))
	}
	if err != nil {
		syscall.Close(fd)
		return -1, err
	}
	return fd, nil
}

// complete tells whether the data are the whole expected response.
func complete(data []byte, closing bool) (bool, error) {
	head := bytes.Index(data, []byte("\r\n\r\n"))
	if head < 0 || len(data) < head+4+len(body) {
		return false, nil
	}
	if string(data[head+4:]) != body {
		return false, errors.New("unexpected body")
	}
	status, fields, _ := bytes.Cut(data[:head], []byte("\r\n"))
	if !bytes.HasPrefix(status, []byte("HTTP/1.1 200 ")) {
		return false, fmt.Errorf("unexpected status: %q", status)
	}
	lengths, types, closes := 0, 0, false
	for len(fields) > 0 {
		var field []byte
		field, fields, _ = bytes.Cut(fields, []byte("\r\n"))
		name, value, _ := bytes.Cut(field, []byte(":"))
		value = bytes.TrimSpace(value)
		switch {
		case bytes.EqualFold(name, []byte("Content-Length")) && string(value) == "13":
			lengths++
		case bytes.EqualFold(name, []byte("Content-Type")) && string(value) == contentType:
			types++
		case bytes.EqualFold(name, []byte("Connection")):
			closes = closes || bytes.EqualFold(value, []byte("close"))
		case bytes.EqualFold(name, []byte("Content-Length")), bytes.EqualFold(name, []byte("Content-Type")),
			bytes.EqualFold(name, []byte("Transfer-Encoding")):
			return false, fmt.Errorf("unexpected field: %q", field)
		}
	}
	if lengths != 1 || types != 1 || closes != closing {
		return false, fmt.Errorf("unexpected fields or connection policy: %q", data[:head])
	}
	return true, nil
}

type thread struct {
	*load
	socket           socket
	epoll            int
	clients          []*client
	active           int
	request, closing []byte
}

func (thread *thread) now() int64 {
	return time.Since(thread.begin).Nanoseconds()
}

// dueAt returns the due time of a request. Without a rate, it is due when the previous response ends.
func (thread *thread) dueAt(client *client, request int) int64 {
	if thread.rate == 0 {
		return client.free
	}
	return int64(time.Second) * int64(request*thread.concurrency+client.ordinal) / int64(thread.rate)
}

// closes tells whether the request in flight is the last one of its connection.
func (thread *thread) closes(client *client) bool {
	return client.left == 1 || client.next == thread.perClient-1
}

func (thread *thread) open(client *client, position int) error {
	fd, err := connect(&thread.address, thread.arrivals)
	if err != nil {
		return err
	}
	event := syscall.EpollEvent{Events: syscall.EPOLLIN, Fd: int32(position)}
	if err := syscall.EpollCtl(thread.epoll, syscall.EPOLL_CTL_ADD, fd, &event); err != nil {
		syscall.Close(fd)
		return os.NewSyscallError("epoll_ctl", err)
	}
	client.fd = fd
	client.out.Connections++
	return nil
}

func (thread *thread) stop(client *client, err error) {
	if err != nil {
		client.out.Errors = append(client.out.Errors, err.Error())
	}
	if client.fd >= 0 {
		syscall.Close(client.fd)
		client.fd = -1
	}
	client.busy, client.stopped = false, true
	thread.active--
}

func (thread *thread) send(client *client, position int) {
	client.due = thread.dueAt(client, client.next)
	ready := max(client.due, client.free)
	start := thread.now()
	client.blocked, client.late, client.dialed = ready-client.due, start-ready, 0
	if client.fd < 0 {
		if err := thread.open(client, position); err != nil {
			thread.stop(client, err)
			return
		}
		client.dialed = thread.now() - start
	}
	request := thread.request
	if thread.closes(client) {
		request = thread.closing
	}
	client.got, client.busy = 0, true
	sent := time.Now()
	client.sent, client.wall = sent.Sub(thread.begin).Nanoseconds(), sent.UnixNano()
	n, _, failure := syscall.RawSyscall6(syscall.SYS_SENDTO, uintptr(client.fd), uintptr(unsafe.Pointer(&request[0])),
		uintptr(len(request)), syscall.MSG_DONTWAIT|syscall.MSG_NOSIGNAL, 0, 0)
	if failure != 0 {
		thread.stop(client, os.NewSyscallError("sendto", failure))
	} else if int(n) != len(request) {
		thread.stop(client, errors.New("short send"))
	}
}

func (thread *thread) receive(client *client, position int) {
	if client.stopped {
		return
	}
	n, control, err := thread.socket.receive(client.fd, client.buffer[client.got:])
	if err == syscall.EAGAIN {
		return
	}
	if err != nil {
		thread.stop(client, os.NewSyscallError("recvmsg", err))
		return
	}
	if n == 0 || !client.busy {
		thread.stop(client, errors.New("the server closed a connection or sent data without a request"))
		return
	}
	client.got += n
	if thread.arrivals {
		received, ok := receiveTime(control)
		if !ok {
			thread.stop(client, errors.New("the kernel gave no receive time"))
			return
		}
		client.arrival = received - client.wall
	}
	done, err := complete(client.buffer[:client.got], thread.closes(client))
	if err == nil && !done && client.got == len(client.buffer) {
		err = errors.New("the response is too long")
	}
	if err != nil {
		thread.stop(client, err)
		return
	}
	if !done {
		return
	}
	client.busy, client.free = false, thread.now()
	out := &client.out
	out.LatencyNS = append(out.LatencyNS, client.free-client.due)
	if thread.rate > 0 {
		out.BlockedNS = append(out.BlockedNS, client.blocked)
		out.LateNS = append(out.LateNS, client.late)
		out.DialNS = append(out.DialNS, client.dialed)
	}
	if thread.arrivals {
		out.ArrivalNS = append(out.ArrivalNS, client.arrival)
	}
	client.next++
	client.left--
	if client.left == 0 {
		syscall.Close(client.fd)
		client.fd, client.left = -1, thread.batch
	}
	if client.next == thread.perClient {
		thread.stop(client, nil)
	} else if thread.dueAt(client, client.next) <= client.free {
		thread.send(client, position)
	}
}

// run visits the requests of its clients in the order of their due times. The end of a response sends the next request
// of the same client if that one is due already.
func (thread *thread) run() {
	var events [64]syscall.EpollEvent
	count := len(thread.clients)
	visited, checked := 0, thread.now()
	for thread.active > 0 {
		for now := thread.now(); visited < count*thread.perClient; visited++ {
			position, request := visited%count, visited/count
			client := thread.clients[position]
			if thread.dueAt(client, request) > now {
				break
			}
			if !client.stopped && !client.busy && client.next == request {
				thread.send(client, position)
				now = thread.now()
			}
		}
		n, _, failure := syscall.RawSyscall6(syscall.SYS_EPOLL_PWAIT, uintptr(thread.epoll),
			uintptr(unsafe.Pointer(&events[0])), uintptr(len(events)), 0, 0, 0)
		if failure != 0 && failure != syscall.EINTR {
			log.Fatal(os.NewSyscallError("epoll_pwait", failure))
		}
		if failure == 0 {
			for _, event := range events[:n] {
				thread.receive(thread.clients[event.Fd], int(event.Fd))
			}
		}
		if now := thread.now(); now-checked > int64(time.Second) {
			checked = now
			for _, client := range thread.clients {
				if client.busy && now-client.sent > int64(timeout) {
					thread.stop(client, errors.New("the response timed out"))
				}
			}
		}
	}
}

// startReceiveTimes waits until arriving data has a receive time. The kernel switches this on in the background after
// the first socket asks for it, and off again when no socket needs it. The returned function ends this need.
func startReceiveTimes() (func(), error) {
	listener, err := syscall.Socket(syscall.AF_INET, syscall.SOCK_STREAM|syscall.SOCK_CLOEXEC, 0)
	if err != nil {
		return nil, os.NewSyscallError("socket", err)
	}
	defer syscall.Close(listener)
	if err := syscall.Bind(listener, &syscall.SockaddrInet4{Addr: [4]byte{127, 0, 0, 1}}); err != nil {
		return nil, os.NewSyscallError("bind", err)
	}
	if err := syscall.Listen(listener, 1); err != nil {
		return nil, os.NewSyscallError("listen", err)
	}
	name, err := syscall.Getsockname(listener)
	if err != nil {
		return nil, os.NewSyscallError("getsockname", err)
	}
	receiver, err := connect(name.(*syscall.SockaddrInet4), true)
	if err != nil {
		return nil, err
	}
	sender, _, err := syscall.Accept4(listener, syscall.SOCK_CLOEXEC)
	if err != nil {
		syscall.Close(receiver)
		return nil, os.NewSyscallError("accept4", err)
	}
	defer syscall.Close(sender)
	var socket socket
	var data [1]byte
	for start := time.Now(); time.Since(start) < timeout; time.Sleep(time.Millisecond) {
		if _, err := syscall.Write(sender, data[:]); err != nil {
			break
		}
		if _, control, err := socket.receive(receiver, data[:]); err == nil {
			if _, ok := receiveTime(control); ok {
				return func() { syscall.Close(receiver) }, nil
			}
		}
	}
	syscall.Close(receiver)
	return nil, errors.New("the kernel gives no receive times")
}

type cpuSet [16]uint64 // 1,024 CPUs, like in the C library.

func allowedCPUs() ([]int, error) {
	var set cpuSet
	if _, _, failure := syscall.RawSyscall(syscall.SYS_SCHED_GETAFFINITY, 0, unsafe.Sizeof(set), uintptr(unsafe.Pointer(&set))); failure != 0 {
		return nil, os.NewSyscallError("sched_getaffinity", failure)
	}
	var cpus []int
	for cpu := range len(set) * 64 {
		if set[cpu/64]>>(cpu%64)&1 == 1 {
			cpus = append(cpus, cpu)
		}
	}
	return cpus, nil
}

// useCPU binds the calling thread. The goroutine stays locked to it, so that both end together.
func useCPU(cpu int) error {
	runtime.LockOSThread()
	var set cpuSet
	set[cpu/64] = 1 << (cpu % 64)
	_, _, failure := syscall.RawSyscall(syscall.SYS_SCHED_SETAFFINITY, 0, unsafe.Sizeof(set), uintptr(unsafe.Pointer(&set)))
	if failure != 0 {
		return os.NewSyscallError("sched_setaffinity", failure)
	}
	return nil
}

func processCPU() int64 {
	var usage syscall.Rusage
	if err := syscall.Getrusage(syscall.RUSAGE_SELF, &usage); err != nil {
		log.Fatal(err)
	}
	return usage.Utime.Nano() + usage.Stime.Nano()
}

func measure(load load, cpus []int) result {
	clients := make([]*client, load.concurrency)
	for ordinal := range clients {
		clients[ordinal] = &client{ordinal: ordinal, fd: -1, left: load.firstBatch(ordinal)}
		out := &clients[ordinal].out
		lists := []*[]int64{&out.LatencyNS}
		if load.rate > 0 {
			lists = append(lists, &out.BlockedNS, &out.LateNS, &out.DialNS)
		}
		if load.arrivals {
			lists = append(lists, &out.ArrivalNS)
		}
		for _, list := range lists {
			*list = make([]int64, 0, load.perClient)
		}
	}
	if load.arrivals {
		end, err := startReceiveTimes()
		if err != nil {
			log.Fatal(err)
		}
		defer end()
	}
	cpus = cpus[:min(len(cpus), load.concurrency)]
	head := "GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n"
	var ready, done sync.WaitGroup
	start := make(chan struct{})
	for index, cpu := range cpus {
		ready.Add(1)
		done.Add(1)
		go func() {
			defer done.Done()
			if err := useCPU(cpu); err != nil {
				log.Fatal(err)
			}
			epoll, err := syscall.EpollCreate1(syscall.EPOLL_CLOEXEC)
			if err != nil {
				log.Fatal(os.NewSyscallError("epoll_create1", err))
			}
			defer syscall.Close(epoll)
			thread := &thread{load: &load, epoll: epoll, request: []byte(head + "\r\n"), closing: []byte(head + "Connection: close\r\n\r\n")}
			for ordinal := index; ordinal < load.concurrency; ordinal += len(cpus) {
				thread.clients = append(thread.clients, clients[ordinal])
			}
			thread.active = len(thread.clients)
			if load.rate > 0 && load.batch > 1 {
				// A reused connection exists before the schedule starts. Its connect belongs to no request.
				for position, client := range thread.clients {
					if err := thread.open(client, position); err != nil {
						thread.stop(client, err)
					}
				}
			}
			ready.Done()
			<-start
			thread.run()
		}()
	}
	ready.Wait()
	cpu := processCPU()
	load.begin = time.Now()
	close(start)
	done.Wait()
	end := time.Now()
	out := result{ElapsedNS: end.Sub(load.begin).Nanoseconds(), LatencyNS: []int64{}, Errors: []string{}}
	if load.rate > 0 {
		out.CPUNS = processCPU() - cpu
	}
	if load.arrivals {
		out.ClockDriftNS = end.UnixNano() - load.begin.UnixNano() - out.ElapsedNS
	}
	for _, client := range clients {
		out.Connections += client.out.Connections
		out.LatencyNS = append(out.LatencyNS, client.out.LatencyNS...)
		out.BlockedNS = append(out.BlockedNS, client.out.BlockedNS...)
		out.LateNS = append(out.LateNS, client.out.LateNS...)
		out.DialNS = append(out.DialNS, client.out.DialNS...)
		out.ArrivalNS = append(out.ArrivalNS, client.out.ArrivalNS...)
		out.Errors = append(out.Errors, client.out.Errors...)
	}
	return out
}

func main() {
	port := flag.Int("port", 0, "loopback server port")
	name := flag.String("workload", "plaintext", "must be plaintext")
	clients := flag.Int("clients", 1, "concurrent clients")
	perClient := flag.Int("requests", 1, "requests for each client")
	batch := flag.Int("batch", 1, "requests for each connection")
	stagger := flag.Duration("stagger", 0, "must be zero")
	rate := flag.Int("rate", 0, "requests per second of all clients together; zero sends each request after the last response")
	arrivals := flag.Bool("arrivals", false, "report when the kernel received each response")
	flag.Parse()
	if *port < 1 || *port > 65535 || *name != "plaintext" || *clients < 1 || *clients > 1024 ||
		*perClient < 1 || *perClient > 4096 || *batch < 1 || *batch > 100 || *stagger != 0 || *rate < 0 || flag.NArg() != 0 {
		log.Fatal("invalid load")
	}
	cpus, err := allowedCPUs()
	if err != nil {
		log.Fatal(err)
	}
	// The load allocates nothing in its loop, and a collection would stop all threads.
	debug.SetGCPercent(-1)
	out := measure(load{
		address:     syscall.SockaddrInet4{Port: *port, Addr: [4]byte{127, 0, 0, 1}},
		concurrency: *clients, perClient: *perClient, batch: *batch, rate: *rate, arrivals: *arrivals,
	}, cpus)
	if err := json.NewEncoder(os.Stdout).Encode(out); err != nil {
		log.Fatal(err)
	}
	if len(out.Errors) > 0 {
		os.Exit(1)
	}
}
