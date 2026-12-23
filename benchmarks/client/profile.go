package main

import (
	"log"
	"math"
	"os"
	"runtime"
	"runtime/metrics"
	"runtime/pprof"
	"strconv"
	"strings"
)

// profile describes one whole client process, which makes a single measurement.
type profile struct {
	Procs          int                `json:"procs"`
	Threads        int                `json:"threads"`
	RunnableNS     int64              `json:"thread_runnable_ns"`
	GoroutineDelay map[string]float64 `json:"goroutine_delay_us"`
	GCPause        map[string]float64 `json:"gc_pause_us"`
	GCCycles       uint64             `json:"gc_cycles"`
	AllocBytes     uint64             `json:"alloc_bytes"`
	AllocObjects   uint64             `json:"alloc_objects"`
	GCSeconds      float64            `json:"gc_cpu_seconds"`
}

func startProfile(path string) func() *profile {
	if path == "" {
		return func() *profile { return nil }
	}
	file, err := os.Create(path)
	if err != nil {
		log.Fatal(err)
	}
	if err := pprof.StartCPUProfile(file); err != nil {
		log.Fatal(err)
	}
	return func() *profile {
		out := &profile{Procs: runtime.GOMAXPROCS(0)}
		out.Threads, out.RunnableNS = runnable()
		samples := []metrics.Sample{
			{Name: "/sched/latencies:seconds"},
			{Name: "/sched/pauses/total/gc:seconds"},
			{Name: "/gc/cycles/total:gc-cycles"},
			{Name: "/gc/heap/allocs:bytes"},
			{Name: "/gc/heap/allocs:objects"},
			{Name: "/cpu/classes/gc/total:cpu-seconds"},
		}
		metrics.Read(samples)
		out.GoroutineDelay = quantiles(samples[0].Value.Float64Histogram())
		out.GCPause = quantiles(samples[1].Value.Float64Histogram())
		out.GCCycles = samples[2].Value.Uint64()
		out.AllocBytes = samples[3].Value.Uint64()
		out.AllocObjects = samples[4].Value.Uint64()
		out.GCSeconds = samples[5].Value.Float64()
		pprof.StopCPUProfile()
		if err := file.Close(); err != nil {
			log.Fatal(err)
		}
		return out
	}
}

// runnable sums the time that the live threads waited for a CPU.
func runnable() (int, int64) {
	tasks, err := os.ReadDir("/proc/self/task")
	if err != nil {
		log.Fatal(err)
	}
	var total int64
	for _, task := range tasks {
		data, err := os.ReadFile("/proc/self/task/" + task.Name() + "/schedstat")
		if err != nil {
			continue // The thread ended after the listing.
		}
		if fields := strings.Fields(string(data)); len(fields) == 3 {
			wait, _ := strconv.ParseInt(fields[1], 10, 64)
			total += wait
		}
	}
	return len(tasks), total
}

// quantiles reports the upper bound of the bucket that holds each quantile.
func quantiles(histogram *metrics.Float64Histogram) map[string]float64 {
	var total uint64
	for _, count := range histogram.Counts {
		total += count
	}
	out := map[string]float64{"count": float64(total)}
	for name, q := range map[string]float64{"p50": 0.5, "p95": 0.95, "p99": 0.99, "p999": 0.999} {
		var seen uint64
		for i, count := range histogram.Counts {
			seen += count
			if total > 0 && float64(seen) >= q*float64(total) {
				bound := histogram.Buckets[i+1]
				if math.IsInf(bound, 1) {
					bound = histogram.Buckets[i]
				}
				out[name] = math.Round(bound*1e8) / 100
				break
			}
		}
	}
	return out
}
