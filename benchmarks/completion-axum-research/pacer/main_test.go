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


// Private writer-only controls. Old spin, worker timerfd and all existing
// tests above remain unchanged; these exercise only the new ownership.
type writerFakeConn struct {
	net.Conn
	write func([]byte)(int,error)
}
func(c *writerFakeConn)Write(p []byte)(int,error){return c.write(p)}

func fakeWriterIO(counter *uint64) *writerIO {
	return &writerIO{
		notify:func()error{*counter=*counter+1;return nil},
		drain:func()(uint64,error){v:=*counter;*counter=0;return v,nil},
		arm:func(time.Duration)error{return errors.New("unexpected fake arm")},
		expire:func()(uint64,error){return 0,errors.New("unexpected fake expire")},
		wait:func()(int,error){return 0,errors.New("unexpected fake wait")},
		close:func()(int,int,int,error){return 1,1,1,nil},
	}
}
func testWriterJob(worker,ordinal int,ready int64) *writerJob {
	return &writerJob{worker:worker,ordinal:ordinal,ready:ready,
		conn:&writerFakeConn{write:func(p []byte)(int,error){return len(p),nil}},
		request:"GET /plaintext HTTP/1.1\r\nHost: local\r\n\r\n",result:make(chan writerResult,1)}
}
func TestWriterExactGapAndBoundaries(t *testing.T){
	for _,v:=range []struct{rate int;gap int64;l1,l10 int64}{
		{1000,833334,3,12},{4000,222223,6,45},{8000,112360,11,89},
		{12000,75188,16,133},{16000,56498,21,177},{20000,45249,26,221},
	}{
		g:=writerGap(v.rate)
		if g!=v.gap||v.l1*g<1000000||v.l10*g<10000000{t.Fatal("fixed gap/cap proof changed",v)}
	}
	if writerGap(0)!=0||writerGap(1000001)!=0{t.Fatal("invalid writer rate")}
	var counter uint64
	w:=makeWriter(2,1,20000,time.Now().Add(time.Second),fakeWriterIO(&counter))
	a,b:=testWriterJob(0,0,0),testWriterJob(1,1,50000)
	begin:=time.Now().Add(-time.Second)
	w.mu.Lock()
	for _,job:=range []*writerJob{b,a}{
		if ok,err:=w.publishLocked(job);!ok||err!=nil{t.Fatal("publish",err)}
	}
	if err:=w.observeLocked(begin);err!=nil{t.Fatal(err)}
	if w.stats.EventReadSum!=2||b.observedSeq!=1||a.observedSeq!=2{t.Fatal("coalesced observation mismatch")}
	if got,_:=w.reserveLocked(0,-1,true);got!=nil{t.Fatal("armed timer bypass")}
	now:=time.Since(begin).Nanoseconds()
	job,r:=w.reserveLocked(now,-1,false)
	if job!=a||r.watermark!=2||r.observedSeq!=2||r.writeSeq!=1{t.Fatal("wrong observed min due")}
	w.inflight=nil
	if err:=w.returnLocked(job,r);err!=nil{t.Fatal(err)}
	if got,_:=w.reserveLocked(now+w.stats.GapNS-1,now,false);got!=nil{t.Fatal("early minimum gap")}
	job,r=w.reserveLocked(now+w.stats.GapNS,now,false)
	if job!=b||r.writeSeq!=2{t.Fatal("boundary reservation failed")}
	w.inflight=nil
	if err:=w.returnLocked(job,r);err!=nil{t.Fatal(err)}
	w.mu.Unlock()
	if (<-a.result).ordinal!=0||(<-b.result).ordinal!=1 {t.Fatal("lease returned to wrong worker")}
}
func TestWriterPublicationRaceAndAbortLease(t *testing.T){
	var counter uint64
	wake:=fakeWriterIO(&counter)
	w:=makeWriter(2,1,1000,time.Now().Add(time.Second),wake)
	orig:=wake.notify
	wake.notify=func()error{
		// The owner cannot snapshot a successful job while its wake is
		// still posting: publication/notify share this lock.
		if w.mu.TryLock(){w.mu.Unlock();t.Fatal("notification not under publication mutex")}
		if len(w.queue)==0{t.Fatal("notification before enqueue")}
		return orig()
	}
	first,second:=testWriterJob(1,1,1000000),testWriterJob(0,0,0)
	begin:=time.Now().Add(-time.Second)
	w.mu.Lock()
	if ok,err:=w.publishLocked(first);!ok||err!=nil{t.Fatal(err)}
	if err:=w.observeLocked(begin);err!=nil{t.Fatal(err)}
	now:=time.Since(begin).Nanoseconds()
	job,r:=w.reserveLocked(now,-1,false)
	if job!=first||r.watermark!=1{t.Fatal("unobserved earlier due incorrectly blocked")}
	if ok,err:=w.publishLocked(second);!ok||err!=nil{t.Fatal(err)}
	if err:=w.observeLocked(begin);err!=nil{t.Fatal(err)}
	w.abortLocked(errors.New("forced abort"))
	if got,_:=w.reserveLocked(now+2000000,now,false);got!=nil{t.Fatal("new claim after abort")}
	// Only the already reserved write may finish; the other lease is
	// cancelled and explicitly returned before its worker may close.
	w.inflight=nil
	if err:=w.returnLocked(job,r);err!=nil{t.Fatal(err)}
	if err:=w.cancelLocked(w.abortErr);err!=nil{t.Fatal(err)}
	if w.leased[0]||w.leased[1]||len(w.ready)!=0||len(w.queue)!=0{t.Fatal("unreturned lease")}
	w.mu.Unlock()
	if (<-first.result).ordinal!=1||(<-second.result).err==nil{t.Fatal("wrong completed/cancelled ownership")}
}
func TestWriterEnqueuedNotifyFailureAndFinishLedger(t *testing.T){
	var counter uint64
	wake:=fakeWriterIO(&counter)
	wake.notify=func()error{return errors.New("forced notify failure")}
	w:=makeWriter(1,1,1000,time.Now().Add(time.Second),wake)
	job:=testWriterJob(0,0,0)
	w.mu.Lock()
	published,err:=w.publishLocked(job)
	if !published||err==nil||w.admission||!w.leased[0]||w.stats.Notified!=0{t.Fatal("lost enqueued lease on notify failure")}
	if got,_:=w.reserveLocked(1000000,-1,false);got!=nil{t.Fatal("claim after failed notify")}
	if err:=w.cancelLocked(w.abortErr);err!=nil{t.Fatal(err)}
	w.mu.Unlock()
	if (<-job.result).err==nil||w.leased[0]{t.Fatal("failed-notify lease not returned")}

	for _,bad:=range []bool{false,true}{
		counter=1 // one previously notified job, coalesced with finish
		w=makeWriter(1,1,1000,time.Now().Add(time.Second),fakeWriterIO(&counter))
		w.stats.Published=1;w.stats.Notified=1;w.stats.Observed=1
		w.stats.Reserved=1;w.stats.Writes=1;w.stats.Returned=1;w.next[0]=1
		w.requestFinish()
		if bad {counter--}
		err:=w.loop(time.Now())
		if (err!=nil)!=bad||w.stats.FinishReconciled==bad{t.Fatal("finish counter gate",bad,err)}
	}
}
func TestWriterShortWriteAndInterruptedObserve(t *testing.T){
	var counter uint64
	wake:=fakeWriterIO(&counter)
	drain:=wake.drain
	interrupted:=false
	wake.drain=func()(uint64,error){
		if !interrupted{interrupted=true;return 0,writerInterruptedError()}
		return drain()
	}
	w:=makeWriter(1,1,1000,time.Now().Add(time.Second),wake)
	job:=testWriterJob(0,0,0)
	count:=0
	job.conn=&writerFakeConn{write:func(p []byte)(int,error){count++;return len(p)-1,nil}}
	w.mu.Lock()
	if ok,err:=w.publishLocked(job);!ok||err!=nil{t.Fatal(err)}
	w.mu.Unlock()
	w.run(time.Now())
	final:=<-w.done
	r:=<-job.result
	if final.err==nil||r.err==nil||count!=1||final.counts.Writes!=0||final.counts.Returned!=1||
		final.counts.Interrupted!=1||!final.counts.AdmissionClosed||!final.counts.LeasesEmpty{
		t.Fatal("short write retried or ownership not closed")
	}
}
func TestWriterActualMixedLeaseRoster(t *testing.T){
	previous:=researchPacer
	defer func(){researchPacer=previous}()
	researchPacer=writerPacer
	fast,_:=lookup("plaintext")
	waiting,_:=lookup("json")
	server:=httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request){
		want:=fast
		if r.URL.Path==waiting.path{want=waiting}else if r.URL.Path!=fast.path{http.NotFound(w,r);return}
		w.Header().Set("Content-Type",want.contentType)
		_,_=io.WriteString(w,want.body)
	}))
	defer server.Close()
	want,_:=lookup("mixed")
	const clients,per,batch,rate=8,6,4,1000
	n:=clients*per
	out:=measure(server.Listener.Addr().String(),want,clients,per,batch,false,0,rate)
	if out.failed()||out.Pacing==nil||out.Pacing.Writer==nil||len(out.LatencyNS)!=n{
		t.Fatalf("actual writer roster failed: %v %s %s",out.Errors,out.HeartbeatError,out.WriterError)
	}
	p:=out.Pacing;q:=p.Writer;c:=q.Counts
	if p.TimersCreated!=clients||p.TimersClosed!=clients||len(p.WorkerTimerArms)!=clients||
		c.Published!=n||c.Notified!=n||c.Observed!=n||c.Reserved!=n||c.Writes!=n||c.Returned!=n||
		c.FinishNotify!=1||c.EventReadSum!=uint64(n+1)||!c.FinishReconciled||!c.AdmissionClosed||!c.LeasesEmpty||
		c.TimerCreated!=1||c.TimerClosed!=1||c.EventCreated!=1||c.EventClosed!=1||c.EpollCreated!=1||c.EpollClosed!=1||
		c.Preconnected!=clients||c.TimerArms!=c.TimerFired||c.TimerCancelled!=0||c.GapNS!=writerGap(rate){
		t.Fatal("actual extra writer cleanup/worker timer retention")
	}
	for _,v:=range [][]int64{q.FreeAfterNS,q.DeadlineSetNS,q.WriteReadyNS,q.ObservedNS,q.ObservedSeq,
		q.Watermark,q.WriteSeq,q.ReadResumeNS,q.CloseStartNS,q.CloseEndNS}{
		if len(v)!=n{t.Fatal("incomplete raw writer evidence")}
	}
	starts:=make([]int64,n)
	seen:=make([]bool,n)
	for worker:=0;worker<clients;worker++{
		free:=int64(0)
		for j:=0;j<per;j++{
			i:=worker*per+j
			due:=int64(j*clients+worker)*1000000
			if out.BlockedNS[i]!=max(int64(0),free-due)||p.ReleaseNS[i]!=due+out.BlockedNS[i]+out.LateNS[i]||
				p.ReleaseNS[i]>q.DeadlineSetNS[i]||q.DeadlineSetNS[i]>q.WriteReadyNS[i]||
				q.WriteReadyNS[i]>q.ObservedNS[i]||q.ObservedNS[i]>p.BeforeWriteNS[i]||
				p.BeforeWriteNS[i]>p.AfterWriteNS[i]||p.AfterWriteNS[i]>q.ReadResumeNS[i]||
				q.ReadResumeNS[i]>due+out.LatencyNS[i]||q.FreeAfterNS[i]<due+out.LatencyNS[i]{
				t.Fatal("actual writer/free/read boundary mismatch",i)
			}
			k:=int(q.WriteSeq[i])-1
			if k<0||k>=n||seen[k]||q.ObservedSeq[i]>q.Watermark[i]{t.Fatal("invalid actual decision sequence")}
			seen[k]=true;starts[k]=p.BeforeWriteNS[i]
			free=q.FreeAfterNS[i]
		}
	}
	for i:=1;i<n;i++{if starts[i]-starts[i-1]<c.GapNS{t.Fatal("actual minimum gap refused")}}
}

func TestWriterAbortWhileReservedWriteBlocks(t *testing.T){
	var counter uint64
	w:=makeWriter(2,1,1000,time.Now().Add(2*time.Second),fakeWriterIO(&counter))
	first,other:=testWriterJob(0,0,0),testWriterJob(1,1,1000000)
	entered,release:=make(chan struct{}),make(chan struct{})
	var secondWrites atomic.Int32
	first.conn=&writerFakeConn{write:func(p []byte)(int,error){
		close(entered)
		<-release
		return len(p),nil
	}}
	other.conn=&writerFakeConn{write:func(p []byte)(int,error){secondWrites.Add(1);return len(p),nil}}
	w.mu.Lock()
	for _,job:=range []*writerJob{first,other}{
		if ok,err:=w.publishLocked(job);!ok||err!=nil{t.Fatal(err)}
	}
	w.mu.Unlock()
	go w.run(time.Now().Add(-time.Second))
	select {
	case <-entered:
	case <-time.After(time.Second):close(release);t.Fatal("writer never reserved first write")
	}
	if !w.mu.TryLock(){close(release);t.Fatal("writer held publication mutex across blocked WriteString")}
	w.abortLocked(errors.New("abort after reservation"))
	w.mu.Unlock()
	close(release)
	select {
	case final:=<-w.done:
		if final.err==nil||final.counts.Writes!=1||final.counts.Returned!=2||secondWrites.Load()!=0||
			!final.counts.AdmissionClosed||!final.counts.LeasesEmpty{t.Fatal("abort claimed another write")}
	case <-time.After(time.Second):t.Fatal("reserved write/abort cleanup failed to join")
	}
	if (<-first.result).err!=nil||(<-other.result).err==nil{t.Fatal("wrong reserved/cancelled lease result")}
}


// Actual owner-loop timer controls with a fixed fake monotonic clock.
// No fake speed measurement and no method fallback: only transition
// identity, exact timer consumption and definitive lease cleanup.
func TestWriterTimerWaitStateAndAbort(t *testing.T){
	for _,kind:=range []string{"normal","interrupted","malformed","early","abort"} {
		t.Run(kind,func(t *testing.T){
			var counter uint64
			wake:=fakeWriterIO(&counter)
			begin:=time.Now()
			now:=begin.Add(2*time.Millisecond)
			wake.clock=func()time.Time{return now}
			var target time.Time
			arms,waits,expirations,posts:=0,0,0,0
			finishWake:=make(chan struct{})
			notify:=wake.notify
			wake.notify=func()error{
				posts++
				err:=notify()
				if posts==3&&err==nil{close(finishWake)}
				return err
			}
			wake.arm=func(remaining time.Duration)error{
				arms++
				if remaining<=0||arms!=1{return errors.New("writer rearmed a retained timer")}
				target=now.Add(remaining);return nil
			}
			var w *singleWriter
			wake.wait=func()(int,error){
				waits++
				switch waits {
				case 1:
					if arms!=1{return 0,errors.New("wait without exact arm")}
					// Eventfd readiness/coalesced stale count before
					// timer expiry must preserve the already armed timer.
					now=now.Add(10*time.Microsecond)
					if kind=="abort"{w.abort(errors.New("abort while writer timer armed"))}
					return 1,nil
				case 2:
					if arms!=1{return 0,errors.New("eventfd wake changed timer")}
					now=target
					if kind=="early"{now=target.Add(-time.Nanosecond)}
					return 2,nil
				case 3:
					if kind=="interrupted"&&expirations==1{return 2,nil}
					fallthrough
				default:
					select {
					case <-finishWake:return 1,nil
					case <-time.After(time.Second):return 0,errors.New("missing exact finish wake")
					}
				}
			}
			wake.expire=func()(uint64,error){
				expirations++
				if arms!=1{return 0,errors.New("unexpected timer read")}
				if kind=="malformed"{return 2,nil}
				if kind=="interrupted"&&expirations==1{return 0,writerInterruptedError()}
				return 1,nil
			}
			w=makeWriter(2,1,1000,begin.Add(time.Second),wake)
			first,other:=testWriterJob(0,0,0),testWriterJob(1,1,1000000)
			calls:=0
			for _,job:=range []*writerJob{first,other}{
				job.conn=&writerFakeConn{write:func(p []byte)(int,error){calls++;now=now.Add(100*time.Nanosecond);return len(p),nil}}
			}
			w.mu.Lock()
			for _,job:=range []*writerJob{first,other}{
				if ok,err:=w.publishLocked(job);!ok||err!=nil{t.Fatal(err)}
			}
			w.mu.Unlock()
			go w.run(begin)
			rec:=func(job *writerJob)writerResult{
				select {
				case v:=<-job.result:return v
				case <-time.After(2*time.Second):t.Fatal("unreturned deterministic writer lease");return writerResult{}
				}
			}
			a,b:=rec(first),rec(other)
			valid:=kind=="normal"||kind=="interrupted"
			if valid{w.requestFinish()}
			var f writerFinal
			select {
			case f=<-w.done:
			case <-time.After(2*time.Second):t.Fatal("writer timer path failed to join")
			}
			if a.err!=nil||arms!=1||f.counts.TimerArms!=1||!f.counts.AdmissionClosed||!f.counts.LeasesEmpty||
				f.counts.Returned!=2||f.counts.TimerClosed!=1{t.Fatal("deterministic first write or timer cleanup failed")}
			if valid {
				if f.err!=nil||b.err!=nil||calls!=2||f.counts.TimerFired!=1||f.counts.TimerCancelled!=0||
					b.before-a.before<writerGap(1000)||!f.counts.FinishReconciled||f.counts.EventReadSum!=3{
					t.Fatal("eventfd wake bypassed/rearmed timer or final reconciliation failed",f.err)
				}
				if kind=="interrupted"&&(expirations!=2||f.counts.Interrupted!=1){t.Fatal("EINTR timer falsely consumed")}
				if kind=="normal"&&expirations!=1{t.Fatal("wrong timer expiry count")}
			}else{
				if f.err==nil||b.err==nil||calls!=1||f.counts.TimerFired!=0||f.counts.TimerCancelled!=1||
					f.counts.FinishReconciled{t.Fatal("invalid/aborted timer admitted second write")}
				if kind=="abort"&&expirations!=0{t.Fatal("aborted timer was consumed as a permit")}
			}
		})
	}
}

func TestWriterEventfdEmptyVersusNotifyFailure(t *testing.T){
	wake,err:=openWriterIO()
	if err!=nil{t.Fatal(err)}
	if v,err:=wake.drain();err!=nil||v!=0{t.Fatal("empty eventfd was not benign",v,err)}
	if err:=wake.notify();err!=nil{t.Fatal(err)}
	if v,err:=wake.drain();err!=nil||v!=1{t.Fatal("exact eventfd counter lost",v,err)}
	if v,err:=wake.drain();err!=nil||v!=0{t.Fatal("drained eventfd stale readiness")}
	if a,b,c,err:=wake.close();err!=nil||a!=1||b!=1||c!=1{t.Fatal("eventfd fixture cleanup")}
	var counter uint64
	wake=fakeWriterIO(&counter)
	wake.notify=func()error{return writerWouldBlockError()}
	w:=makeWriter(1,1,1000,time.Now().Add(time.Second),wake)
	job:=testWriterJob(0,0,0)
	w.mu.Lock()
	published,err:=w.publishLocked(job)
	if !published||!errors.Is(err,writerWouldBlockError())||w.admission||!w.leased[0]||
		w.stats.Notified!=0{t.Fatal("EAGAIN notify incorrectly treated like empty read")}
	w.mu.Unlock()
	go w.run(time.Now())
	select {
	case r:=<-job.result:if r.err==nil{t.Fatal("failed notification lease sent")}
	case <-time.After(time.Second):t.Fatal("failed notification lease not returned")
	}
	var f writerFinal
	select{case f=<-w.done:case <-time.After(time.Second):t.Fatal("failed notification cleanup did not join")}
	if f.err==nil||f.counts.Writes!=0||f.counts.Returned!=1||!f.counts.LeasesEmpty{t.Fatal("failed notification hidden")}
}

type writerExchangeFixture struct{
	net.Conn
	begin time.Time
	calls []string
	request string
	reply []byte
	deadline time.Time
	deadlineAt, writeAt, firstRead int64
}
func(c *writerExchangeFixture)SetDeadline(deadline time.Time)error{
	c.calls=append(c.calls,"deadline")
	c.deadline=deadline
	c.deadlineAt=time.Since(c.begin).Nanoseconds()
	return nil
}
func(c *writerExchangeFixture)Write(p []byte)(int,error){
	c.calls=append(c.calls,"write")
	c.writeAt=time.Since(c.begin).Nanoseconds()
	c.request=string(p)
	return len(p),nil
}
func(c *writerExchangeFixture)Read(p []byte)(int,error){
	if c.firstRead==0{c.firstRead=time.Since(c.begin).Nanoseconds()}
	c.calls=append(c.calls,"read")
	if len(c.reply)==0{return 0,io.EOF}
	n:=copy(p,c.reply);c.reply=c.reply[n:];return n,nil
}
func(c *writerExchangeFixture)Close()error{c.calls=append(c.calls,"close");return nil}

func TestWriterExactExchangeDeadlineRequestRead(t *testing.T){
	previous:=researchPacer
	defer func(){researchPacer=previous}()
	researchPacer=writerPacer
	wake,err:=openWriterIO()
	if err!=nil{t.Fatal(err)}
	begin:=time.Now()
	w:=makeWriter(1,1,1000,begin.Add(2*time.Second),wake)
	fake:=&writerExchangeFixture{begin:begin,reply:[]byte("HTTP/1.1 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Length: 13\r\nConnection: close\r\n\r\nHello, World!")}
	plan:=schedule{begin:begin,clients:1,batch:1,rate:1000}
	p:=&pacingTrace{writer:w,job:writerJob{result:make(chan writerResult,1)}}
	want,_:=lookup("plaintext")
	go w.run(begin)
	out:=worker("127.0.0.1:12345",want,1,1,begin,nil,0,&plan,fake,&oneShotTimer{},p)
	w.requestFinish()
	var final writerFinal
	select{case final=<-w.done:case <-time.After(2*time.Second):t.Fatal("writer exchange cleanup did not join")}
	if out.failed()||final.err!=nil||len(out.LatencyNS)!=1||out.Connections!=1||len(p.before)!=1||
		fake.request!="GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1:12345\r\nConnection: close\r\n\r\n"{
		t.Fatal("exact writer exchange/close/request changed",out.Errors,final.err)
	}
	if len(fake.calls)<4||fake.calls[0]!="deadline"||fake.calls[1]!="write"||
		fake.calls[2]!="read"||fake.calls[len(fake.calls)-1]!="close"{
		t.Fatal("writer changed original deadline/write/read/close order",fake.calls)
	}
	for _,event:=range fake.calls[2:len(fake.calls)-1]{if event!="read"{t.Fatal("duplicate deadline/write",fake.calls)}}
	if fake.deadline.Before(begin.Add(timeout))||fake.deadline.After(begin.Add(time.Duration(fake.deadlineAt)).Add(timeout))||
		fake.deadlineAt>p.deadlineSet[0]||p.deadlineSet[0]>p.writeReady[0]||p.writeReady[0]>p.before[0]||
		p.before[0]>fake.writeAt||fake.writeAt>p.after[0]||p.after[0]>p.readResume[0]||
		p.readResume[0]>fake.firstRead||fake.firstRead>out.LatencyNS[0]||p.freeAfter[0]>p.closeStart[0]{
		t.Fatal("writer deadline/request/read-adjacent boundary changed")
	}
}
