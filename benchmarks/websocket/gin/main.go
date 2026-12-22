package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"sync"
	"time"
	"unicode/utf8"

	"github.com/coder/websocket"
	"github.com/gin-gonic/gin"
)

const maxSessions = 1024
const maxMessage = 65536

type sessions struct {
	mu sync.Mutex
	active map[*websocket.Conn]struct{}
	reserved int
	stopping bool
	wg sync.WaitGroup
}

func (s *sessions) reserve() bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.stopping || s.reserved >= maxSessions {
		return false
	}
	s.reserved++
	s.wg.Add(1)
	return true
}

func (s *sessions) release(conn *websocket.Conn) {
	s.mu.Lock()
	delete(s.active, conn)
	s.reserved--
	s.mu.Unlock()
	s.wg.Done()
}

func (s *sessions) echo(c *gin.Context) {
	// Match Fang's absent configured origin, which rejects all Origin fields.
	if len(c.Request.Header.Values("Origin")) != 0 {
		c.Status(http.StatusForbidden)
		return
	}
	if !s.reserve() {
		c.Status(http.StatusServiceUnavailable)
		return
	}
	conn, err := websocket.Accept(c.Writer, c.Request, &websocket.AcceptOptions{
		CompressionMode: websocket.CompressionDisabled,
	})
	if err != nil {
		s.release(nil)
		return
	}
	defer s.release(conn)
	defer conn.CloseNow()
	s.mu.Lock()
	stopping := s.stopping
	if !stopping {
		s.active[conn] = struct{}{}
	}
	s.mu.Unlock()
	if stopping {
		_ = conn.Close(websocket.StatusGoingAway, "")
		return
	}
	conn.SetReadLimit(maxMessage)
	for {
		ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
		kind, data, err := conn.Read(ctx)
		cancel()
		if err != nil {
			return
		}
		if kind == websocket.MessageText && !utf8.Valid(data) {
			_ = conn.Close(websocket.StatusInvalidFramePayloadData, "")
			return
		}
		// At most one application message is pending; no additional echo queue.
		ctx, cancel = context.WithTimeout(context.Background(), 5*time.Second)
		err = conn.Write(ctx, kind, data)
		cancel()
		if err != nil {
			return
		}
	}
}

func (s *sessions) stop() {
	s.mu.Lock()
	s.stopping = true
	active := make([]*websocket.Conn, 0, len(s.active))
	for conn := range s.active {
		active = append(active, conn)
	}
	s.mu.Unlock()
	var closing sync.WaitGroup
	for _, conn := range active {
		closing.Add(1)
		go func(conn *websocket.Conn) {
			defer closing.Done()
			_ = conn.Close(websocket.StatusGoingAway, "")
		}(conn)
	}
	closing.Wait()
	s.wg.Wait()
}

func run() error {
	gin.SetMode(gin.ReleaseMode)
	router := gin.New()
	if err := router.SetTrustedProxies(nil); err != nil {
		return err
	}
	state := &sessions{active: make(map[*websocket.Conn]struct{})}
	router.GET("/health", func(c *gin.Context) { c.String(http.StatusOK, "ok") })
	router.GET("/echo", state.echo)
	listener, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		return err
	}
	server := &http.Server{Handler: router, ReadHeaderTimeout: 15*time.Second, IdleTimeout: 30*time.Second, MaxHeaderBytes: 8192}
	stopped := make(chan error, 1)
	go func() {
		var b [1]byte
		_, readErr := os.Stdin.Read(b[:])
		if errors.Is(readErr, io.EOF) {
			readErr = nil
		}
		ctx, cancel := context.WithTimeout(context.Background(), 8*time.Second)
		defer cancel()
		shutdown := server.Shutdown(ctx)
		state.stop()
		stopped <- errors.Join(readErr, shutdown)
	}()
	fmt.Printf("READY %d\n", listener.Addr().(*net.TCPAddr).Port)
	if err := server.Serve(listener); !errors.Is(err, http.ErrServerClosed) {
		return err
	}
	return <-stopped
}

func main() {
	if err := run(); err != nil {
		log.Fatal(err)
	}
}
