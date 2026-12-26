package main

import (
 "bufio"
 "fmt"
 "io"
 "net"
 "strings"
 "testing"
)

func TestConnectionProfileExactFieldsAndClosing(t *testing.T) {
 address := "127.0.0.1:45678"
 cases := []struct{name string; open, close int; value string}{
  {"stock",1,2,""}, {"conn2",2,2,"keep-alive"},
  {"conn12early",12,12,"keep-alive"}, {"conn32early",32,32,"keep-alive"},
  {"conn32late",32,32,"keep-alive"}, {"conn32double",32,32,"other, , keep-alive"},
  {"conn-dense",2,2,strings.Repeat("x,",507)+"keep-alive"},
 }
 for _, c := range cases {
  t.Run(c.name,func(t *testing.T) {
   open,ok:=headerProfile(c.name,address,"/plaintext",false)
   closed,ok2:=headerProfile(c.name,address,"/plaintext",true)
   if !ok||!ok2||strings.Count(open,"\r\n")!=c.open+1||strings.Count(closed,"\r\n")!=c.close+1 {t.Fatal("wrong field count")}
   if !strings.HasPrefix(open,"GET /plaintext HTTP/1.1\r\nHost: "+address+"\r\n") {t.Fatal("wrong route/host")}
   if c.name=="stock" && open!="GET /plaintext HTTP/1.1\r\nHost: "+address+"\r\n" {t.Fatal("stock request changed")}
   if c.value!=""&&!strings.Contains(open,"Connection: "+c.value+"\r\n") {t.Fatal("wrong open token")}
   if !strings.Contains(closed,"close\r\n")||strings.Contains(open,"close\r\n") {t.Fatal("wrong explicit close")}
   if c.name=="conn32early" && !strings.Contains(open,"Connection: keep-alive\r\nX-Cost-00:") {t.Fatal("wrong early field")}
   if c.name=="conn32late" && !strings.HasSuffix(open,"Connection: keep-alive\r\n") {t.Fatal("wrong late field")}
   if c.name=="conn32double" && strings.Count(open,"Connection: ")!=2 {t.Fatal("wrong duplicate Connection fields")}
  })
 }
 if _,ok:=headerProfile("unknown",address,"/plaintext",false);ok {t.Fatal("unknown profile accepted")}
 if _,ok:=headerProfile("conn2",address,"/json",false);ok {t.Fatal("nonidentical route accepted")}
}

func TestConnectionProfileActualExchangeWire(t *testing.T) {
 want,_:=lookup("plaintext")
 for _, name:=range []string{"stock","conn2","conn12early","conn32early","conn32late","conn32double","conn-dense"} {
  for _, ending:=range []bool{false,true} {
   address:="127.0.0.1:45678"
   raw,ok:=headerProfile(name,address,want.path,ending);if !ok {t.Fatal("invalid fixture")}
   if name!="stock" {
     profileOpen,_=headerProfile(name,address,want.path,false)
     profileClose,_=headerProfile(name,address,want.path,true)
   }
   server,client:=net.Pipe()
   done:=make(chan error,1)
   go func() {
    defer server.Close()
    data:=make([]byte,len(raw)+2)
    if _,err:=io.ReadFull(server,data);err!=nil {done<-err;return}
    if string(data)!=raw+"\r\n" {done<-fmt.Errorf("actual request differs");return}
    closeField:="";if ending {closeField="Connection: close\r\n"}
    _,err:=io.WriteString(server,"HTTP/1.1 200 OK\r\n"+closeField+"Content-Type: text/plain; charset=utf-8\r\nContent-Length: 13\r\n\r\nHello, World!")
    done<-err
   }()
   err:=exchange(client,bufio.NewReader(client),address,want,make([]byte,13),ending)
   client.Close();profileOpen,profileClose="",""
   if err!=nil {t.Fatalf("%s: %v",name,err)}
   if err=<-done;err!=nil {t.Fatal(err)}
  }
 }
}
