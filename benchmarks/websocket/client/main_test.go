package main

import (
	"bufio"
	"bytes"
	"io"
	"net"
	"testing"
	"time"
)

func TestMaskedClientFrame(t *testing.T) {
	left, right := net.Pipe()
	defer left.Close()
	defer right.Close()
	s := &ws{conn:left,buf:bufio.NewReader(left)}
	done:=make(chan error,1)
	go func(){done<-s.send(2,[]byte{0,255,1})}()
	var wire [9]byte
	if _,err:=io.ReadFull(right,wire[:]);err!=nil {t.Fatal(err)}
	if wire[0]!=0x82 || wire[1]!=0x83 {t.Fatalf("incorrect masked frame header: %x",wire[:2])}
	decoded:=[]byte{wire[6]^wire[2],wire[7]^wire[3],wire[8]^wire[4]}
	if !bytes.Equal(decoded,[]byte{0,255,1}) {t.Fatal("incorrect masking")}
	if err:=<-done;err!=nil {t.Fatal(err)}
}

func TestReceiveRejectsBadFraming(t *testing.T) {
	for _, raw:=range [][]byte{{0x01,0},{0x82,0x80},{0x82,126,0,1},{0x89,126,0,126}} {
		s:=&ws{buf:bufio.NewReader(bytes.NewReader(raw))}
		if _,_,err:=s.receive();err==nil{t.Fatalf("accepted frame %x",raw)}
	}
	s:=&ws{buf:bufio.NewReader(bytes.NewReader([]byte{0x82,3,0,255,1}))}
	op,data,err:=s.receive()
	if err!=nil || op!=2 || !bytes.Equal(data,[]byte{0,255,1}) {t.Fatal("valid frame failed")}
}

func TestParallelCounts(t *testing.T) {
	result:=parallel(17,4,func(i int)([]int64,error){return []int64{int64(i)},nil})
	if len(result.LatencyNS)!=17 || len(result.Errors)!=0 {t.Fatal("wrong outcome count")}
	seen:=map[int64]bool{}
	for _,i:=range result.LatencyNS {if seen[i]{t.Fatal("duplicate job")};seen[i]=true}
}

func closeFrame(code uint16, reason string) []byte {
	return append([]byte{0x88,byte(2+len(reason)),byte(code>>8),byte(code)},reason...)
}

func TestCloseValidationIsTheSameForBothCodes(t *testing.T) {
	for _, code:=range []uint16{closeGoingAway,closeTooBig} {
		other:=uint16(closeGoingAway+closeTooBig)-code
		for _, test:=range []struct{name string;wire []byte;want closeResult}{
			{"no reason",closeFrame(code,""),closeExpected},
			{"reason",closeFrame(code,"bye"),closeExpected},
			{"multibyte reason",closeFrame(code,"\u00e9"),closeExpected},
			{"longest reason",closeFrame(code,string(bytes.Repeat([]byte{'a'},123))),closeExpected},
			{"invalid UTF-8",closeFrame(code,"\xff"),closeInvalid},
			{"cut UTF-8",closeFrame(code,"bye\xc3"),closeInvalid},
			{"other code",closeFrame(other,""),closeInvalid},
			{"no code",[]byte{0x88,0},closeInvalid},
			{"one byte",[]byte{0x88,1,3},closeInvalid},
			{"not a Close",[]byte{0x82,2,byte(code>>8),byte(code)},closeInvalid},
			{"masked",[]byte{0x88,0x82,0,0,0,0,byte(code>>8),byte(code)},closeInvalid},
			{"fragmented",[]byte{0x08,2,byte(code>>8),byte(code)},closeInvalid},
			{"oversized control frame",[]byte{0x88,126,0,126},closeInvalid},
			{"disconnect",nil,closeAbrupt},
			{"disconnect inside the frame",closeFrame(code,"bye")[:4],closeAbrupt},
		} {
			s:=&ws{buf:bufio.NewReader(bytes.NewReader(test.wire))}
			op,data,err:=s.receive()
			if got:=classifyClose(op,data,err,code);got!=test.want {t.Errorf("%d %s: got %d, want %d",code,test.name,got,test.want)}
		}
	}
}

func TestShutdownAcknowledgesOnlyAValidClose(t *testing.T) {
	for _, test:=range []struct{name string;wire []byte;want closeResult}{
		{"going away with a reason",closeFrame(closeGoingAway,"bye"),closeExpected},
		{"invalid reason",closeFrame(closeGoingAway,"\xff"),closeInvalid},
		{"disconnect",nil,closeAbrupt},
	} {
		server,client:=net.Pipe()
		reply:=make(chan []byte,1)
		go func(){
			if test.wire==nil {server.Close()} else {_,_ = server.Write(test.wire)}
			_ = server.SetReadDeadline(time.Now().Add(ioTimeout))
			data,_ := io.ReadAll(server)
			reply<-data
		}()
		s:=&ws{conn:client,buf:bufio.NewReader(client)}
		if got:=s.awaitShutdown(ioTimeout);got!=test.want {t.Errorf("%s: got %d, want %d",test.name,got,test.want)}
		client.Close()
		data:=<-reply
		server.Close()
		if test.want!=closeExpected {
			if len(data)!=0 {t.Errorf("%s: unexpected reply %x",test.name,data)}
			continue
		}
		if len(data)!=8 || data[0]!=0x88 || data[1]!=0x82 || data[6]^data[2]!=3 || data[7]^data[3]!=233 {t.Errorf("%s: incorrect acknowledgement %x",test.name,data)}
	}
}

func TestShutdownTimeoutIsInvalid(t *testing.T) {
	server,client:=net.Pipe()
	defer server.Close()
	defer client.Close()
	s:=&ws{conn:client,buf:bufio.NewReader(client)}
	if got:=s.awaitShutdown(10*time.Millisecond);got!=closeInvalid {t.Fatalf("timeout classified as %d",got)}
}
