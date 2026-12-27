package main

import (
	"bufio"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"os"
	"strings"
	"syscall"
	"testing"
	"time"
)

type fakeOwnedConn struct {
	closed int
	closeError bool
	writes int
	atWrite func()
	body io.Reader
}
func (c *fakeOwnedConn) Read(p []byte)(int,error){ if c.body==nil{return 0,io.EOF};return c.body.Read(p) }
func (c *fakeOwnedConn) Write(p []byte)(int,error){c.writes++;if c.atWrite!=nil{c.atWrite()};return len(p),nil}
func (c *fakeOwnedConn) Close()error{c.closed++;if c.closeError{return errors.New("fake close")};return nil}
func (c *fakeOwnedConn) LocalAddr()net.Addr{return nil}
func (c *fakeOwnedConn) RemoteAddr()net.Addr{return nil}
func (c *fakeOwnedConn) SetDeadline(time.Time)error{return nil}
func (c *fakeOwnedConn) SetReadDeadline(time.Time)error{return nil}
func (c *fakeOwnedConn) SetWriteDeadline(time.Time)error{return nil}

func TestFixedPacedOwnerAllOrdinalsAndExactlyOnceTransfer(t *testing.T){
	now:=time.Unix(1,0);base:=now
	active,peak:=0,0
	var got []*fakeOwnedConn
	c:=setupClock{now:func()time.Time{return now},wait:func(due time.Time){if now.Before(due){now=due}},
		dial:func(addr string,timeout time.Duration)(net.Conn,error){
			if addr!="127.0.0.1:1234" || timeout<=0 || timeout>preconnectDialBudget{t.Fatal("wrong dial")}
			active++;peak=max(peak,active)
			now=now.Add(50*time.Microsecond)
			x:=&fakeOwnedConn{};got=append(got,x);active--;return x,nil
		}}
	s,ok:=pacedOpen("127.0.0.1:1234",fixedClients,c)
	if !ok || peak!=1 || s.attempted!=fixedClients || s.acquired!=fixedClients || len(s.rows)!=fixedClients || s.origin!=base || s.durationNS>int64(preconnectBudget){t.Fatal("incomplete exact paced vector")}
	for i,r:=range s.rows{
		if r.Ordinal!=i || r.DialStartNS!=int64(time.Duration(i)*preconnectSpacing) || r.DialEndNS-r.DialStartNS!=50000 || r.FirstWriteNS!=0{t.Fatal("wrong exact ordinal timing")}
		if s.take(i)!=got[i] || s.take(i)!=nil{t.Fatal("socket not transferred exactly once")}
		if got[i].Close()!=nil{t.Fatal("close")}
	}
	s.closeUntransferred()
	if s.closed!=0 || s.closeErrors!=0{t.Fatal("owner retained transferred socket")}
	for _,x:=range got{if x.closed!=1{t.Fatal("double close")}}
}

func TestFixedPacedOwnerNoCatchupAndPartialAbort(t *testing.T){
	now:=time.Unix(1,0)
	var begins []time.Time
	var got []*fakeOwnedConn
	c:=setupClock{now:func()time.Time{return now},wait:func(due time.Time){if now.Before(due){now=due}},
		dial:func(_ string,_ time.Duration)(net.Conn,error){
			begins=append(begins,now)
			if len(begins)==1{now=now.Add(6*time.Millisecond)}
			x:=&fakeOwnedConn{};got=append(got,x)
			if len(got)==3{x.closeError=true;return x,errors.New("fake third refusal")}
			return x,nil
		}}
	s,ok:=pacedOpen("127.0.0.1:1234",4,c)
	if ok || len(begins)!=3 || s.attempted!=3 || s.acquired!=3 || begins[1].Sub(begins[0])<preconnectMinGap || begins[2].Sub(begins[1])<preconnectMinGap{t.Fatal("burst or partial success")}
	s.closeUntransferred();s.closeUntransferred()
	if s.closed!=2 || s.closeErrors!=1 || s.take(0)!=nil{t.Fatal("partial ownership")}
	for _,x:=range got{if x.closed!=1{t.Fatal("double close")}}
}

func TestFixedPacedOwnerDeadlineAndInvalidCount(t *testing.T){
	now:=time.Unix(1,0)
	calls:=0
	c:=setupClock{now:func()time.Time{return now},wait:func(due time.Time){now=due.Add(preconnectBudget)},
		dial:func(_ string,_ time.Duration)(net.Conn,error){calls++;return nil,errors.New("unexpected")}}
	if s,ok:=pacedOpen("127.0.0.1:1",4,c);ok || s.acquired!=0 || calls!=0{t.Fatal("expired dial admitted")}
	if _,ok:=pacedOpen("127.0.0.1:1",-1,c);ok{t.Fatal("invalid count")}
}

func TestFixedFirstWriteWitnessPrecedesActualWrite(t *testing.T){
	want,_:=lookup("json")
	origin:=time.Now().Add(-time.Second)
	r:=initialRecord{Ordinal:0,DialStartNS:0,DialEndNS:1}
	w:=firstWriteWitness{origin:origin,row:&r}
	response:=fmt.Sprintf("HTTP/1.1 200 OK\r\nContent-Type: %s\r\nContent-Length: %d\r\nConnection: close\r\n\r\n%s",want.contentType,len(want.body),want.body)
	c:=&fakeOwnedConn{body:strings.NewReader(response),atWrite:func(){if r.FirstWriteNS<r.DialEndNS || r.FirstWriteNS-r.DialStartNS>=int64(preconnectFirstAge){t.Fatal("missing prewrite witness")}}}
	if err:=exchange(c,bufio.NewReader(c),"127.0.0.1:1",want,make([]byte,len(want.body)),true,&w);err!=nil || c.writes!=1{t.Fatal("exact exchange failed",err)}
	if w.record(){t.Fatal("double first-write observation")}
	old:=initialRecord{Ordinal:0,DialStartNS:0,DialEndNS:1}
	bad:=firstWriteWitness{origin:time.Now().Add(-5*time.Second),row:&old}
	c2:=&fakeOwnedConn{body:strings.NewReader(response)}
	if exchange(c2,bufio.NewReader(c2),"127.0.0.1:1",want,make([]byte,len(want.body)),true,&bad)==nil || c2.writes!=0{t.Fatal("stale first socket written")}
}

func inheritedPipeEnd(t *testing.T,end *os.File)*os.File{
	t.Helper()
	fd,err:=syscall.Dup(int(end.Fd()))
	if err!=nil{t.Fatal(err)}
	if err=syscall.SetNonblock(fd,true);err!=nil{syscall.Close(fd);t.Fatal(err)}
	f,err:=controlFile(fd)
	if err!=nil{t.Fatal(err)}
	return f
}

func TestFixedControlExactTokenAndWriterEOF(t *testing.T){
	r,w,err:=os.Pipe();if err!=nil{t.Fatal(err)}
	child:=inheritedPipeEnd(t,w);w.Close()
	if !writeReady(child){r.Close();t.Fatal("READY")}
	data,err:=io.ReadAll(r);r.Close()
	if err!=nil || string(data)!=readyToken{t.Fatal("READY framing")}
	for _,sample:=range []struct{word string;valid bool}{{goToken,true},{goToken+goToken,false},{"bad",false},{goToken+"x",false},{"",false}}{
		r,w,err:=os.Pipe();if err!=nil{t.Fatal(err)}
		child:=inheritedPipeEnd(t,r);r.Close()
		if _,err=w.WriteString(sample.word);err!=nil{w.Close();child.Close();t.Fatal(err)}
		w.Close()
		if readGo(child)!=sample.valid{t.Fatal("GO framing")}
	}
	r,w,err=os.Pipe();if err!=nil{t.Fatal(err)}
	child=inheritedPipeEnd(t,r);r.Close()
	if _,err=w.WriteString(goToken);err!=nil{w.Close();child.Close();t.Fatal(err)}
	// A complete token with a still-open writer is not authorization.
	if readGo(child){w.Close();t.Fatal("GO without EOF")}
	w.Close()
}

func TestFixedResultEncodingKeepsExactOriginalArraysAndReceipt(t *testing.T) {
	out:=fixedResult{result:result{ElapsedNS:1,Connections:1,LatencyNS:[]int64{1},Errors:[]string{},
		BlockedNS:[]int64{0},LateNS:[]int64{0},DialNS:[]int64{0},CPUNS:1,HeartbeatNS:100000,HeartbeatExpirations:1},
		Profile:"fang-231-fixed-client-v1",Preconnect:preconnectReceipt{SetupElapsedNS:1,ScheduleOriginNS:2,Attempted:1,Acquired:1,Transferred:1,Records:[]initialRecord{{Ordinal:0,DialStartNS:0,DialEndNS:1,FirstWriteNS:2}}}}
	data,err:=json.Marshal(out);if err!=nil{t.Fatal(err)}
	var fields map[string]json.RawMessage
	if json.Unmarshal(data,&fields)!=nil{t.Fatal("fixed result encoding")}
	keys:=[]string{"profile","preconnect","elapsed_ns","connections","latency_ns","errors","blocked_ns","late_ns","dial_ns","cpu_ns","heartbeat_ns","heartbeat_expirations"}
	if len(fields)!=len(keys){t.Fatal("fixed result field roster")}
	for _,key:=range keys{if _,ok:=fields[key];!ok{t.Fatal("missing",key)}}
	if string(fields["errors"])!="[]" || string(fields["blocked_ns"])!="[0]"{t.Fatal("incorrect raw array encoding")}
}
