package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"time"

	"github.com/gin-gonic/gin"
)

func run() error {
	waitMS := flag.Int("wait-ms", 0, "fixed handler delay in milliseconds")
	mixed := flag.Bool("mixed", false, "delay only JSON requests")
	sse := flag.Bool("sse", false, "register the held event stream fixture")
	flag.Parse()
	if flag.NArg() != 0 || (*waitMS != 0 && *waitMS != 1 && *waitMS != 20 && *waitMS != 100) {
		return errors.New("invalid benchmark arguments")
	}
	gin.SetMode(gin.ReleaseMode)
	router := gin.New()
	if err := router.SetTrustedProxies(nil); err != nil {
		return err
	}
	jsonBody := []byte(`{"message":"Hello, World!"}`)
	if *waitMS == 0 {
		router.GET("/plaintext", func(c *gin.Context) {
			c.String(http.StatusOK, "Hello, World!")
		})
		router.GET("/json", func(c *gin.Context) {
			c.Data(http.StatusOK, "application/json", jsonBody)
		})
	} else {
		delay := time.Duration(*waitMS) * time.Millisecond
		router.GET("/plaintext", func(c *gin.Context) {
			if !*mixed {
				time.Sleep(delay)
			}
			c.String(http.StatusOK, "Hello, World!")
		})
		router.GET("/json", func(c *gin.Context) {
			time.Sleep(delay)
			c.Data(http.StatusOK, "application/json", jsonBody)
		})
	}
	if *sse {
		router.GET("/events", func(c *gin.Context) {
			c.Header("Content-Type", "text/event-stream")
			if _, err := c.Writer.WriteString("data: ready\n\n"); err != nil {
				return
			}
			c.Writer.Flush()
			time.Sleep(3 * time.Second)
			_, _ = c.Writer.WriteString("data: done\n\n")
		})
	}
	listener, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		return err
	}
	server := &http.Server{
		Handler:        router,
		ReadTimeout:    5 * time.Second,
		WriteTimeout:   5 * time.Second,
		IdleTimeout:    5 * time.Second,
		MaxHeaderBytes: 8192,
	}
	stopped := make(chan error, 1)
	go func() {
		var b [1]byte
		_, readErr := os.Stdin.Read(b[:])
		if errors.Is(readErr, io.EOF) {
			readErr = nil
		}
		ctx, cancel := context.WithTimeout(context.Background(), 6*time.Second)
		defer cancel()
		stopped <- errors.Join(readErr, server.Shutdown(ctx))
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
