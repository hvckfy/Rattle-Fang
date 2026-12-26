package main

import (
	"encoding/binary"
	"errors"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"sync/atomic"
	"testing"
	"time"
)

func TestMeasureConnectionPolicies(t *testing.T) {
	for _, tc := range []struct {
		name        string
		workload    string
		batch       int
		connections int
	}{{"new plaintext", "plaintext", 1, 10}, {"reuse JSON", "json", 4, 4}} {
		t.Run(tc.name, func(t *testing.T) {
			want, ok := lookup(tc.workload)
			if !ok {
				t.Fatal("invalid test workload")
			}
			var accepted atomic.Int32
			server := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Method != "GET" || r.URL.Path != want.path {
					http.NotFound(w, r)
					return
				}
				w.Header().Set("Content-Type", want.contentType)
				io.WriteString(w, want.body)
			}))
			server.Config.ConnState = func(_ net.Conn, state http.ConnState) {
				if state == http.StateNew {
					accepted.Add(1)
				}
			}
			server.Start()
			defer server.Close()
			plain := measure(server.Listener.Addr().String(), want, 2, 5, tc.batch, false, 0, 0)
			if len(plain.LatencyNS) != 10 || len(plain.Workers) != 0 || len(plain.Errors) != 0 ||
				plain.Connections != tc.connections || int(accepted.Load()) != tc.connections {
				t.Fatalf("unexpected untraced result: %+v, accepted=%d", plain, accepted.Load())
			}
			got := measure(server.Listener.Addr().String(), want, 2, 5, tc.batch, true, time.Millisecond, 0)
			if len(got.LatencyNS) != 10 || len(got.Errors) != 0 ||
				got.Connections != tc.connections || int(accepted.Load()) != 2*tc.connections {
				t.Fatalf("unexpected result: %+v, accepted=%d", got, accepted.Load())
			}
			for _, unpaced := range []result{plain, got} {
				if unpaced.HeartbeatNS != 0 || unpaced.HeartbeatExpirations != 0 || unpaced.HeartbeatError != "" {
					t.Fatalf("a measurement without a rate has a heartbeat: %+v", unpaced)
				}
			}
			if len(got.Workers) != 2 {
				t.Fatal("missing worker timelines")
			}
			for i, w := range got.Workers {
				if len(w.Requests) != 5 || w.ReadyNS > 0 || w.ReleasedNS < 0 ||
					w.StartedNS < w.ReleasedNS || w.StartedNS < int64(i)*time.Millisecond.Nanoseconds() ||
					w.CompletedNS > got.ElapsedNS {
					t.Fatalf("unexpected worker timeline: %+v", w)
				}
				prev := w.StartedNS
				for j, r := range w.Requests {
					hasDial := r.DialStartNS != nil && r.DialEndNS != nil
					hasFirstByte := r.FirstByteNS != nil
					if r.StartNS < prev || r.ExchangeNS < r.StartNS || r.ValidatedNS < r.ExchangeNS ||
						!hasFirstByte || *r.FirstByteNS < r.ExchangeNS || *r.FirstByteNS > r.ValidatedNS ||
						r.ValidatedNS-r.StartNS != got.LatencyNS[i*5+j] ||
						(j%tc.batch == 0) != hasDial ||
						(hasDial && (*r.DialStartNS < r.StartNS || *r.DialEndNS < *r.DialStartNS ||
							*r.DialEndNS > r.ExchangeNS)) ||
						((j+1)%tc.batch == 0 || j == 4) != (r.CloseEndNS != 0) {
						t.Fatalf("unexpected request timeline: %+v", r)
					}
					prev = r.ValidatedNS
					if r.CloseEndNS != 0 {
						if r.CloseStartNS < prev || r.CloseEndNS < r.CloseStartNS {
							t.Fatalf("unexpected socket close: %+v", r)
						}
						prev = r.CloseEndNS
					}
				}
				if prev > w.CompletedNS {
					t.Fatal("worker completed before its last socket close")
				}
			}
		})
	}
}

func TestMeasureRejectsWrongBody(t *testing.T) {
	want, ok := lookup("plaintext")
	if !ok {
		t.Fatal("invalid test workload")
	}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", want.contentType)
		io.WriteString(w, "Wrong, World!")
	}))
	defer server.Close()
	got := measure(server.Listener.Addr().String(), want, 1, 2, 1, false, 0, 0)
	if len(got.Workers) != 0 || len(got.LatencyNS) != 0 || len(got.Errors) != 1 || len(got.LateNS) != 0 {
		t.Fatalf("unexpected result: %+v", got)
	}
}

func TestMixedMeasureAlternatesAndSeparatesLatency(t *testing.T) {
	fast, _ := lookup("plaintext")
	waiting, _ := lookup("json")
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		want := fast
		if r.URL.Path == waiting.path {
			want = waiting
		} else if r.URL.Path != fast.path {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", want.contentType)
		io.WriteString(w, want.body)
	}))
	defer server.Close()
	want, ok := lookup("mixed")
	if !ok {
		t.Fatal("invalid mixed workload")
	}
	got := measure(server.Listener.Addr().String(), want, 2, 5, 4, false, 0, 0)
	if len(got.Errors) != 0 || got.Connections != 4 || len(got.LatencyNS) != 10 ||
		len(got.FastLatencyNS) != 5 || len(got.WaitLatencyNS) != 5 {
		t.Fatalf("unexpected mixed result: %+v", got)
	}
}

func plaintextServer(handle func()) *httptest.Server {
	want, _ := lookup("plaintext")
	return httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		handle()
		w.Header().Set("Content-Type", want.contentType)
		io.WriteString(w, want.body)
	}))
}

func TestScheduleOffersAConstantRate(t *testing.T) {
	plan := schedule{clients: 3, batch: 4, rate: 7}
	previous := time.Duration(-1)
	for request := range 5 {
		for worker := range 3 {
			due := plan.due(worker, request)
			if want := time.Second * time.Duration(request*3+worker) / 7; due != want || due <= previous {
				t.Fatalf("request %d of worker %d is due at %v, want %v", request, worker, due, want)
			}
			previous = due
		}
	}
	// The longest accepted schedule does not overflow.
	plan = schedule{clients: 1024, batch: 100, rate: 1}
	if due := plan.due(1023, 4095); due != (4096*1024-1)*time.Second {
		t.Fatalf("unexpected end of the longest schedule: %v", due)
	}
}

func TestScheduleSpreadsReconnects(t *testing.T) {
	for _, tc := range []struct{ clients, batch, most int }{{1024, 64, 16}, {64, 64, 1}, {3, 64, 1}, {256, 1, 256}} {
		plan := schedule{clients: tc.clients, batch: tc.batch, rate: 1}
		together := map[int]int{}
		for worker := range tc.clients {
			first := plan.firstBatch(worker)
			if first < 1 || first > tc.batch {
				t.Fatalf("the first connection of worker %d takes %d requests", worker, first)
			}
			together[first]++
		}
		for first, workers := range together {
			if workers > tc.most {
				t.Fatalf("%d of %d workers reconnect after request %d", workers, tc.clients, first)
			}
		}
	}
}

func TestAwaitSplitsTheDelay(t *testing.T) {
	plan := schedule{begin: time.Now().Add(-time.Hour), clients: 1, batch: 1, rate: 1}
	due := plan.begin.Add(5 * time.Second)
	// The worker finished its previous request two seconds after the due time.
	start, blocked, late := plan.await(0, 5, due.Add(2*time.Second))
	if !start.Equal(due) || blocked != (2*time.Second).Nanoseconds() || late < (time.Hour-8*time.Second).Nanoseconds() {
		t.Fatalf("busy worker: start %v, blocked %d, late %d", start.Sub(due), blocked, late)
	}
	// The worker was free before the due time.
	_, blocked, late = plan.await(0, 5, due.Add(-time.Second))
	if blocked != 0 || late < (time.Hour-6*time.Second).Nanoseconds() {
		t.Fatalf("free worker: blocked %d, late %d", blocked, late)
	}
}

// fakeTimer returns one read per step and waits for Close after the last one.
type fakeTimer struct {
	steps  chan func([]byte) (int, error)
	closed chan struct{}
}

func (timer *fakeTimer) Read(p []byte) (int, error) {
	select {
	case step := <-timer.steps:
		return step(p)
	case <-timer.closed:
		return 0, os.ErrClosed
	}
}

func (timer *fakeTimer) Close() error {
	close(timer.closed)
	return nil
}

func expire(n int, count uint64) func([]byte) (int, error) {
	return func(p []byte) (int, error) {
		binary.NativeEndian.PutUint64(p, count)
		return n, nil
	}
}

func TestHeartbeatReportsBrokenReads(t *testing.T) {
	broken := errors.New("broken timer")
	for name, step := range map[string]func([]byte) (int, error){
		"failed": func([]byte) (int, error) { return 0, broken },
		"ended":  func([]byte) (int, error) { return 0, io.EOF },
		"short":  expire(4, 1),
		"zero":   expire(8, 0),
		"closed": func([]byte) (int, error) { return 0, os.ErrClosed }, // Without a stop.
	} {
		t.Run(name, func(t *testing.T) {
			timer := &fakeTimer{steps: make(chan func([]byte) (int, error)), closed: make(chan struct{})}
			go func() { timer.steps <- step }()
			if beat, err := newHeartbeat(timer, timeout); beat != nil || err == nil {
				t.Fatalf("a timer without a valid expiration starts: %v", err)
			}
			select {
			case <-timer.closed:
			default:
				t.Fatal("the rejected timer stays open")
			}

			// The same read after a valid expiration fails the measurement that is running.
			timer = &fakeTimer{steps: make(chan func([]byte) (int, error)), closed: make(chan struct{})}
			go func() { timer.steps <- expire(8, 3) }()
			beat, err := newHeartbeat(timer, timeout)
			if err != nil {
				t.Fatal(err)
			}
			timer.steps <- step
			beat.ended <- <-beat.ended // The reader ends before the stop.
			if err := beat.stop(); err == nil {
				t.Fatal("stop hides the failed read")
			}
			if got := beat.expirations.Load(); got != 3 {
				t.Fatalf("counted %d expirations, want 3", got)
			}
		})
	}
}

func TestHeartbeatFailureIsNotARequestError(t *testing.T) {
	timer := &fakeTimer{steps: make(chan func([]byte) (int, error)), closed: make(chan struct{})}
	go func() { timer.steps <- expire(8, 1) }()
	open := openTimer
	openTimer = func() (io.ReadCloser, error) { return timer, nil }
	defer func() { openTimer = open }()
	var requests atomic.Int32
	server := plaintextServer(func() {
		if requests.Add(1) == 1 {
			timer.steps <- expire(8, 0) // Returns when the reader takes it.
		}
	})
	defer server.Close()
	want, _ := lookup("plaintext")
	got := measure(server.Listener.Addr().String(), want, 2, 4, 4, false, 0, 100)
	if len(got.LatencyNS) != 8 || len(got.Errors) != 0 {
		t.Fatalf("the requests do not all count as successes: %+v", got)
	}
	if got.HeartbeatError == "" || !got.failed() {
		t.Fatalf("the failed heartbeat is hidden: %+v", got)
	}
}

func TestHeartbeatThatNeverStartsIsClosed(t *testing.T) {
	timer, err := periodicTimer(time.Hour)
	if err != nil {
		t.Fatal(err)
	}
	// It returns only after the reader has ended.
	if beat, err := newHeartbeat(timer, time.Millisecond); beat != nil || err == nil {
		t.Fatalf("a timer without an expiration starts: %v", err)
	}
	if err := timer.Close(); !errors.Is(err, os.ErrClosed) {
		t.Fatalf("the rejected timer stays open: %v", err)
	}
}

func TestHeartbeatMustCoverTheSchedule(t *testing.T) {
	timer := &fakeTimer{steps: make(chan func([]byte) (int, error)), closed: make(chan struct{})}
	go func() { timer.steps <- expire(8, 1) }() // The timer never expires again.
	open := openTimer
	openTimer = func() (io.ReadCloser, error) { return timer, nil }
	defer func() { openTimer = open }()
	server := plaintextServer(func() {})
	defer server.Close()
	want, _ := lookup("plaintext")
	got := measure(server.Listener.Addr().String(), want, 1, 4, 4, false, 0, 100)
	if len(got.LatencyNS) != 4 || len(got.Errors) != 0 || got.HeartbeatExpirations != 0 ||
		got.HeartbeatError == "" || !got.failed() {
		t.Fatalf("the stalled heartbeat is hidden: %+v", got)
	}
}

func TestHeartbeatRunsUntilItIsStopped(t *testing.T) {
	timer, err := periodicTimer(time.Millisecond)
	if err != nil {
		t.Fatal(err)
	}
	beat, err := newHeartbeat(timer, timeout)
	if err != nil {
		t.Fatal(err)
	}
	first := beat.expirations.Load()
	for deadline := time.Now().Add(timeout); beat.expirations.Load() == first; time.Sleep(time.Millisecond) {
		if time.Now().After(deadline) {
			t.Fatal("the timer expired only once")
		}
	}
	stopped := make(chan error, 1)
	go func() { stopped <- beat.stop() }()
	select {
	case err := <-stopped:
		if err != nil {
			t.Fatal(err)
		}
	case <-time.After(timeout):
		t.Fatal("stop does not end the reader")
	}
}

func TestRateCountsTheDelayBehindASlowResponse(t *testing.T) {
	const pause = 100 * time.Millisecond
	var requests atomic.Int32
	server := plaintextServer(func() {
		if requests.Add(1) == 1 {
			time.Sleep(pause)
		}
	})
	defer server.Close()
	want, _ := lookup("plaintext")
	// One worker sends a request each millisecond, so the first response delays the next requests.
	got := measure(server.Listener.Addr().String(), want, 1, 8, 4, false, 0, 1000)
	if len(got.Errors) != 0 || got.Connections != 2 || len(got.LatencyNS) != 8 ||
		len(got.BlockedNS) != 8 || len(got.LateNS) != 8 || len(got.DialNS) != 8 || got.CPUNS <= 0 {
		t.Fatalf("unexpected result: %+v", got)
	}
	// The slow response alone takes many intervals.
	if got.HeartbeatNS != heartbeatInterval.Nanoseconds() || got.HeartbeatExpirations == 0 ||
		got.HeartbeatError != "" || got.failed() {
		t.Fatalf("the heartbeat did not run: %+v", got)
	}
	for i, latency := range got.LatencyNS {
		parts := got.BlockedNS[i] + got.LateNS[i] + got.DialNS[i]
		if got.BlockedNS[i] < 0 || got.LateNS[i] < 0 || parts > latency {
			t.Fatalf("request %d has latency %d and parts of %d", i, latency, parts)
		}
		if (got.DialNS[i] > 0) != (i == 4) {
			t.Fatalf("request %d has a connect of %d ns", i, got.DialNS[i])
		}
	}
	if got.BlockedNS[0] != 0 || got.LatencyNS[0] < pause.Nanoseconds() {
		t.Fatalf("unexpected first request: %+v", got)
	}
	if least := (pause - time.Millisecond).Nanoseconds(); got.BlockedNS[1] < least || got.LatencyNS[1] < least {
		t.Fatalf("the delay behind the first response is hidden: %+v", got)
	}
}

func TestRateConnectionPolicies(t *testing.T) {
	server := plaintextServer(func() {})
	defer server.Close()
	want, _ := lookup("plaintext")
	address := server.Listener.Addr().String()
	fresh := measure(address, want, 2, 4, 1, false, 0, 1000)
	if len(fresh.Errors) != 0 || fresh.Connections != 8 || len(fresh.DialNS) != 8 {
		t.Fatalf("unexpected result: %+v", fresh)
	}
	for _, dial := range fresh.DialNS {
		if dial <= 0 {
			t.Fatalf("a new connection has no connect time: %v", fresh.DialNS)
		}
	}
	// The connections of the first worker take 4 and 2 requests, those of the second 2 and 4.
	reused := measure(address, want, 2, 6, 4, false, 0, 1000)
	if len(reused.Errors) != 0 || reused.Connections != 4 || len(reused.LatencyNS) != 12 {
		t.Fatalf("unexpected result: %+v", reused)
	}
}

func TestRateReportsFailedConnects(t *testing.T) {
	server := plaintextServer(func() {})
	address := server.Listener.Addr().String()
	server.Close()
	want, _ := lookup("plaintext")
	for _, batch := range []int{1, 4} {
		got := measure(address, want, 2, 3, batch, false, 0, 1000)
		if len(got.Errors) != 2 || len(got.LatencyNS) != 0 || len(got.LateNS) != 0 || got.Connections != 0 {
			t.Fatalf("unexpected result: %+v", got)
		}
	}
}

func TestPacingAllExactDueOrdinals(t *testing.T) {
	for _, rate := range []int{1000,4000,8000,12000,16000,20000} {
		plan := schedule{clients:512,batch:16,rate:rate}
		prev := time.Duration(-1)
		for j := 0; j<240; j++ {
			for w:=0;w<512;w++ {
				want := time.Duration((int64(j)*512+int64(w))*1000000000/int64(rate))
				got := plan.due(w,j)
				if got != want || got <= prev { t.Fatalf("due roster changed %d/%d/%d",rate,w,j) }
				prev = got
			}
		}
	}
}

func TestPacingReuseActualOneShotAndOverdue(t *testing.T) {
	timer,err := openOneShot(time.Now().Add(4*time.Second))
	if err != nil { t.Fatal(err) }
	defer func(){ if err := timer.close();err!=nil { t.Fatal(err) } }()
	plan := schedule{begin:time.Now().Add(3*time.Millisecond),clients:1,batch:8,rate:100}
	for j:=0;j<4;j++ {
		want:=plan.begin.Add(plan.due(0,j))
		due,blocked,late,release,err := plan.awaitPaced(0,j,want.Add(-time.Millisecond),timer,timerPacer)
		if err!=nil || !due.Equal(want) || blocked!=0 || late<0 ||
			release != plan.due(0,j).Nanoseconds()+late || time.Now().Before(want) {
			t.Fatalf("one-shot due invariant %v %v %d %d %d",err,due,blocked,late,release)
		}
	}
	if timer.arms<1 || timer.arms>4 { t.Fatalf("actual one-shot arm count %d",timer.arms) }
	arms:=timer.arms
	plan.begin = time.Now().Add(-time.Second)
	_,blocked,late,release,err:=plan.awaitPaced(0,0,plan.begin.Add(time.Millisecond),timer,timerPacer)
	if err!=nil || blocked!=int64(time.Millisecond) || late<0 ||
		release!=blocked+late || arms!=timer.arms { t.Fatalf("overdue timer armed or moved due: %v",err) }
}

func TestPacingRefusesMalformedOneShotAndEarlyEvent(t *testing.T) {
	failure:=errors.New("forced pacing failure")
	for _,name:=range []string{"arm","read","short","zero","multiple","early"} {
		t.Run(name,func(t *testing.T){
			reads:=0
			timer:=&oneShotTimer{
				arm:func(d time.Duration)error { if d<=0 { t.Fatal("bad arm") }; if name=="arm" {return failure}; return nil },
				read:func(data []byte)(int,error){
					reads++
					switch name {
					case "read":return 0,failure
					case "short":return 7,nil
					case "zero":return 8,nil
					case "multiple":binary.NativeEndian.PutUint64(data,2); return 8,nil
					default:binary.NativeEndian.PutUint64(data,1); return 8,nil
					}
				},
			}
			plan:=schedule{begin:time.Now().Add(time.Second),clients:1,batch:8,rate:100}
			if _,_,_,_,err:=plan.awaitPaced(0,0,time.Now(),timer,timerPacer);err==nil {
				t.Fatal("invalid one-shot accepted")
			}
			if name=="arm" {if reads!=0 || timer.arms!=0 {t.Fatal("failed arm was read/redone")}} else if reads!=1 || timer.arms!=1 { t.Fatal("failed event retried") }
		})
	}
}

func TestPacingInitialFutureWaitFailureDoesNotDial(t *testing.T) {
	oldMethod:=researchPacer
	defer func(){researchPacer=oldMethod}()
	researchPacer=timerPacer
	var requests atomic.Int32
	server:=plaintextServer(func(){requests.Add(1)})
	defer server.Close()
	want,_:=lookup("plaintext")
	begin:=time.Now().Add(2*time.Second)
	plan:=schedule{begin:begin,clients:1,batch:1,rate:1}
	timer:=&oneShotTimer{arm:func(time.Duration)error{return errors.New("initial arm failure")}}
	got:=worker(server.Listener.Addr().String(),want,1,1,begin,nil,0,&plan,nil,timer,&pacingTrace{})
	if !got.failed() || got.Connections!=0 || requests.Load()!=0 || len(got.LatencyNS)!=0 {t.Fatal("failed initial wait sent request")}
}

func TestPacingSetupAndCleanupFaults(t *testing.T) {
	oldMethod,oldOpen := researchPacer,openPacingTimer
	defer func(){ researchPacer,openPacingTimer = oldMethod,oldOpen }()
	researchPacer=timerPacer
	want,_:=lookup("plaintext")
	server:=plaintextServer(func(){})
	defer server.Close()
	created,closed:=0,0
	openPacingTimer=func(deadline time.Time)(*oneShotTimer,error){
		created++
		if created==2 {return nil,errors.New("forced opener failure")}
		return &oneShotTimer{close:func()error{closed++;return nil}},nil
	}
	got:=measure(server.Listener.Addr().String(),want,3,2,4,false,0,100)
	if !got.failed() || closed!=1 || created!=2 || len(got.LatencyNS)!=0 { t.Fatal("partial opener cleanup failed") }

	// The zero-due first request can succeed; every later request's exact
	// future timer event fails. There is no hidden alternate send path.
	for _,name:=range []string{"arm","close"} {
		openPacingTimer=func(deadline time.Time)(*oneShotTimer,error){
			if name=="arm" {return &oneShotTimer{
				arm:func(time.Duration)error{return errors.New("forced arm failure")},
				close:func()error{return nil},
			},nil}
			timer,err:=oldOpen(deadline)
			if err!=nil{return nil,err}
			closeActual:=timer.close
			timer.close=func()error{return errors.Join(closeActual(),errors.New("forced close failure"))}
			return timer,nil
		}
		got=measure(server.Listener.Addr().String(),want,1,2,1,false,0,2)
		if !got.failed() {t.Fatal("worker wait/close failure hidden",name)}
		if name=="arm" && len(got.LatencyNS)>1 { t.Fatal("failed future request sent") }
	}
}

func TestPacingActual512MixedRosterBothMethods(t *testing.T) {
	original:=researchPacer
	defer func(){researchPacer=original}()
	fast,_:=lookup("plaintext")
	waiting,_:=lookup("json")
	server:=httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request){
		want:=fast
		if r.URL.Path==waiting.path {want=waiting} else if r.URL.Path!=fast.path {http.NotFound(w,r);return}
		w.Header().Set("Content-Type",want.contentType)
		_,_=io.WriteString(w,want.body)
	}))
	defer server.Close()
	want,_:=lookup("mixed")
	for _,method:=range []string{spinPacer,timerPacer} {
		researchPacer=method
		got:=measure(server.Listener.Addr().String(),want,512,2,16,false,0,1000)
		p:=got.Pacing
		if got.failed() || len(got.LatencyNS)!=1024 || len(got.FastLatencyNS)!=512 || len(got.WaitLatencyNS)!=512 ||
			p==nil || p.Method!=method || len(p.ReleaseNS)!=1024 || len(p.BeforeWriteNS)!=1024 || len(p.AfterWriteNS)!=1024 ||
			len(p.WorkerTimerArms)!=512 || p.SetupElapsedNS<=0 || p.SetupCPUNS<=0 {
			t.Fatalf("fixed mixed roster failed: %s errs=%v heartbeat=%s",method,got.Errors,got.HeartbeatError)
		}
		expected:=0
		for worker:=0;worker<512;worker++ {
			first:=16-worker*16/512
			expected++
			if first<2 {expected++}
			last:=int64(0)
			for j:=0;j<2;j++{
				index:=worker*2+j
				due:=int64(j*512+worker)*1000000
				release:=p.ReleaseNS[index]
				if release != due+got.BlockedNS[index]+got.LateNS[index] || release<due || release<last ||
					p.BeforeWriteNS[index]<release || p.AfterWriteNS[index]<p.BeforeWriteNS[index] ||
					p.AfterWriteNS[index]>due+got.LatencyNS[index] {
					t.Fatalf("wrong retained launch/write boundary at %s/%d",method,index)
				}
				last=due+got.LatencyNS[index]
			}
		}
		if expected!=got.Connections {t.Fatal("changed reconnect roster",got.Connections,expected)}
		if method==timerPacer {
			if p.TimersCreated!=512 || p.TimersClosed!=512 {t.Fatal("missing actual timer cleanup")}
			total:=0
			for _,arms:=range p.WorkerTimerArms {if arms<0||arms>2{t.Fatal("impossible arm count")};total+=arms}
			if total==0 {t.Fatal("one-shot method not exercised")}
		} else {
			if p.TimersCreated!=0 || p.TimersClosed!=0 {t.Fatal("spin method unexpectedly opened pacing timer")}
			for _,arms:=range p.WorkerTimerArms {if arms!=0 {t.Fatal("spin arm count")}}
		}
	}
	for _,method:=range []string{spinPacer,timerPacer}{
		researchPacer=method
		got:=measure(server.Listener.Addr().String(),want,2,2,16,false,0,0)
		if got.failed()||got.Pacing!=nil || len(got.LatencyNS)!=4 {t.Fatal("unpaced behavior changed")}
	}
}
