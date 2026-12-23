package main

import (
	"bufio"
	"bytes"
	"io"
	"net"
	"testing"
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
