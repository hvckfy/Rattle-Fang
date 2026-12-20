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
	default:
		return workload{}, false
	}
}

type result struct {
	ElapsedNS   int64    `json:"elapsed_ns"`
	Connections int      `json:"connections"`
	LatencyNS   []int64  `json:"latency_ns"`
	Errors      []string `json:"errors"`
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
func worker(address string, want workload, requests, batch int) result {
	var out result
	data := make([]byte, len(want.body))
	for remaining := requests; remaining > 0; {
		onConn := min(remaining, batch)
		start := time.Now()
		conn, err := net.DialTimeout("tcp4", address, timeout)
		if err != nil {
			out.Errors = append(out.Errors, err.Error())
			break
		}
		out.Connections++
		reader := bufio.NewReader(conn)
		for i := 1; i <= onConn; i++ {
			err = exchange(conn, reader, address, want, data, i == onConn)
			if err != nil {
				out.Errors = append(out.Errors, err.Error())
				break
			}
			out.LatencyNS = append(out.LatencyNS, time.Since(start).Nanoseconds())
			start = time.Now()
		}
		conn.Close()
		if err != nil {
			break
		}
		remaining -= onConn
	}
	return out
}

func measure(address string, want workload, clients, perClient, batch int) result {
	results := make([]result, clients)
	var ready, done sync.WaitGroup
	ready.Add(clients)
	done.Add(clients)
	start := make(chan struct{})
	for i := range clients {
		go func() {
			defer done.Done()
			ready.Done()
			<-start
			results[i] = worker(address, want, perClient, batch)
		}()
	}
	ready.Wait()
	begin := time.Now()
	close(start)
	done.Wait()
	out := result{ElapsedNS: time.Since(begin).Nanoseconds(), LatencyNS: []int64{}, Errors: []string{}}
	for _, worker := range results {
		out.Connections += worker.Connections
		out.LatencyNS = append(out.LatencyNS, worker.LatencyNS...)
		out.Errors = append(out.Errors, worker.Errors...)
	}
	return out
}

func main() {
	port := flag.Int("port", 0, "server loopback port")
	clients := flag.Int("clients", 1, "simultaneous sequential clients")
	perClient := flag.Int("requests", 1, "requests per client")
	batch := flag.Int("batch", 1, "maximum requests per connection")
	name := flag.String("workload", "plaintext", "plaintext or static JSON workload")
	flag.Parse()
	want, ok := lookup(*name)
	if *port < 1 || *port > 65535 || *clients < 1 || *clients > 1024 ||
		*perClient < 1 || *perClient > 4096 || *batch < 1 || *batch > 100 || !ok || flag.NArg() != 0 {
		log.Fatal("invalid loopback benchmark workload")
	}
	address := net.JoinHostPort("127.0.0.1", strconv.Itoa(*port))
	out := measure(address, want, *clients, *perClient, *batch)
	if err := json.NewEncoder(os.Stdout).Encode(out); err != nil {
		log.Fatal(err)
	}
	if len(out.Errors) != 0 {
		os.Exit(1)
	}
}
