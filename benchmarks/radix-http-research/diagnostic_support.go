// Research-only Go runtime trace observer. No request-path changes.
package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"math"
	"os"
	"path/filepath"
	"regexp"
	"runtime/metrics"
	"runtime/trace"
	"strconv"
	"sync"
	"time"
)

const diagnosticMaxTrace = 128 << 20

var diagnosticNames = []string{
	"/gc/cycles/automatic:gc-cycles",
	"/gc/cycles/forced:gc-cycles",
	"/gc/cycles/total:gc-cycles",
	"/gc/heap/allocs:bytes",
	"/gc/heap/allocs:objects",
	"/cpu/classes/gc/mark/assist:cpu-seconds",
	"/cpu/classes/gc/total:cpu-seconds",
	"/sched/latencies:seconds",
	"/sched/pauses/total/gc:seconds",
	"/sched/pauses/total/other:seconds",
}

type diagnosticLimitedWriter struct {
	mu sync.Mutex
	f *os.File
	n int64
	failed bool
}

func (w *diagnosticLimitedWriter) Write(p []byte) (int,error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.failed || int64(len(p)) > diagnosticMaxTrace-w.n {
		w.failed=true
		return 0,errors.New("bounded diagnostic trace refused")
	}
	n,err:=w.f.Write(p)
	w.n+=int64(n)
	if err!=nil || n!=len(p) {
		w.failed=true
		if err==nil {err=io.ErrShortWrite}
	}
	return n,err
}

type diagnosticMetric struct {
	Name string `json:"name"`
	Kind string `json:"kind"`
	Uint *uint64 `json:"uint,omitempty"`
	Float *float64 `json:"float,omitempty"`
	Buckets []string `json:"buckets,omitempty"`
	Counts []uint64 `json:"counts,omitempty"`
}

type diagnosticAnchorRecord struct {
	Name string `json:"name"`
	Before int64 `json:"before_ns"`
	After int64 `json:"after_ns"`
}

type diagnosticContext struct {
	dir string
	writer *diagnosticLimitedWriter
	anchors []diagnosticAnchorRecord
	before,after []diagnosticMetric
	beforeStart,beforeEnd,afterStart,afterEnd time.Time
	begin time.Time
}

var diagnosticState *diagnosticContext

func diagnosticStart() error {
	if diagnosticState!=nil {
		return errors.New("duplicate diagnostic session")
	}
	dir:=os.Getenv("FANG_RADIX_DIAG_PRIVATE")
	ok:=filepath.IsAbs(dir) && filepath.Clean(dir)==dir && filepath.Base(filepath.Dir(dir))=="radix-diag-private" &&
		regexp.MustCompile("^(404|wild)-[12]-I$").MatchString(filepath.Base(dir))
	if !ok {return errors.New("wrong fixed diagnostic path")}
	for _,p:=range []string{filepath.Dir(dir),dir} {
		st,err:=os.Lstat(p)
		if err!=nil || !st.IsDir() || st.Mode().Perm()!=0700 {
			return errors.New("wrong private diagnostic directory")
		}
	}
	f,err:=os.OpenFile(filepath.Join(dir,"trace.bin"),os.O_WRONLY|os.O_CREATE|os.O_EXCL,0600)
	if err!=nil{return errors.New("diagnostic trace creation refused")}
	w:=&diagnosticLimitedWriter{f:f}
	if err=trace.Start(w);err!=nil{
		f.Close()
		return errors.New("diagnostic trace start refused")
	}
	diagnosticState=&diagnosticContext{dir:dir,writer:w}
	return nil
}

// These calls happen once per worker before the measured release, never
// per request. Tests of the original client function use no active observer.
func diagnosticWorker(ordinal int) {
	if diagnosticState!=nil{
		trace.Log(context.Background(),"fang-worker-ordinal",strconv.Itoa(ordinal))
	}
}

func diagnosticSnapshot() []diagnosticMetric {
	samples:=make([]metrics.Sample,len(diagnosticNames))
	for i,name:=range diagnosticNames {samples[i].Name=name}
	metrics.Read(samples)
	result:=make([]diagnosticMetric,len(samples))
	for i,s:=range samples {
		v:=diagnosticMetric{Name:s.Name,Kind:"unavailable"}
		switch s.Value.Kind(){
		case metrics.KindUint64:
			n:=s.Value.Uint64()
			v.Kind="uint64"
			v.Uint=&n
		case metrics.KindFloat64:
			n:=s.Value.Float64()
			if !math.IsNaN(n)&&!math.IsInf(n,0){v.Kind="float64";v.Float=&n}
		case metrics.KindFloat64Histogram:
			h:=s.Value.Float64Histogram()
			if len(h.Buckets)==len(h.Counts)+1 && len(h.Counts)>0 && len(h.Counts)<=512{
				v.Kind="histogram"
				v.Counts=append([]uint64(nil),h.Counts...)
				v.Buckets=make([]string,len(h.Buckets))
				for j,n:=range h.Buckets{v.Buckets[j]=strconv.FormatFloat(n,'g',-1,64)}
			}
		}
		result[i]=v
	}
	return result
}

// The first snapshot precedes heartbeat creation and the original timed
// CPU/start endpoints. The final snapshot follows the unchanged elapsed,
// CPU and heartbeat accounting. The original loop never reads metrics.
func diagnosticBeforeMetrics() {
	if d:=diagnosticState;d!=nil{
		d.beforeStart=time.Now()
		d.before=diagnosticSnapshot()
		d.beforeEnd=time.Now()
	}
}

func diagnosticAnchor(begin time.Time,name string) {
	if d:=diagnosticState;d!=nil{
		if name=="begin"{d.begin=begin}
		before:=time.Since(begin).Nanoseconds()
		trace.Log(context.Background(),"fang-phase-anchor",name)
		after:=time.Since(begin).Nanoseconds()
		d.anchors=append(d.anchors,diagnosticAnchorRecord{name,before,after})
	}
}

func diagnosticAfterMetrics() {
	if d:=diagnosticState;d!=nil{
		d.afterStart=time.Now()
		d.after=diagnosticSnapshot()
		d.afterEnd=time.Now()
	}
}

func diagnosticFinish() error {
	d:=diagnosticState
	if d==nil{return errors.New("missing I session")}
	trace.Stop()
	d.writer.mu.Lock()
	wrote,failed:=d.writer.n,d.writer.failed
	d.writer.mu.Unlock()
	syncErr:=d.writer.f.Sync()
	closeErr:=d.writer.f.Close()
	if failed || syncErr!=nil || closeErr!=nil || wrote<=0 || wrote>diagnosticMaxTrace ||
		len(d.anchors)!=2 || d.begin.IsZero() || len(d.before)!=len(diagnosticNames) || len(d.after)!=len(diagnosticNames){
		return errors.New("diagnostic I trace or metric evidence refused")
	}
	data:=struct {
		Schema string `json:"schema"`
		TraceBytes int64 `json:"trace_bytes"`
		Anchors []diagnosticAnchorRecord `json:"anchors"`
		Before []diagnosticMetric `json:"before"`
		After []diagnosticMetric `json:"after"`
		BeforeStart int64 `json:"before_start_ns"`
		BeforeEnd int64 `json:"before_end_ns"`
		AfterStart int64 `json:"after_start_ns"`
		AfterEnd int64 `json:"after_end_ns"`
	}{"fang-radix-go-trace-anchors-v1",wrote,d.anchors,d.before,d.after,
		d.beforeStart.Sub(d.begin).Nanoseconds(),d.beforeEnd.Sub(d.begin).Nanoseconds(),
		d.afterStart.Sub(d.begin).Nanoseconds(),d.afterEnd.Sub(d.begin).Nanoseconds()}
	f,err:=os.OpenFile(filepath.Join(d.dir,"anchors.json"),os.O_WRONLY|os.O_CREATE|os.O_EXCL,0600)
	if err!=nil{return errors.New("diagnostic I anchor creation refused")}
	err=json.NewEncoder(f).Encode(data)
	closeErr=f.Close()
	if err!=nil || closeErr!=nil{return errors.New("diagnostic I anchor write refused")}
	return nil
}
