// orbit-edge terminates TLS at the public boundary. Only the device listener
// accepts EasyTier WebSocket upgrades. The optional admin listener is separate.
package main

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"net/netip"
	"os"
	"os/signal"
	"path/filepath"
	"sync/atomic"
	"syscall"
	"time"
)

type endpoint struct {
	listen netip.AddrPort
	target string
	socket string // empty on the admin endpoint
}

func settings(get func(string) string) ([]endpoint, error) {
	var endpoints []endpoint
	for _, name := range []string{"DEVICE", "ADMIN"} {
		key := "ORBIT_" + name
		bind := get(key + "_LISTEN")
		if name == "ADMIN" && bind == "" {
			continue
		}
		addr, err := netip.ParseAddrPort(bind)
		if err != nil || addr.Port() == 0 || addr.Addr().Zone() != "" || addr.Addr().Is4In6() {
			return nil, fmt.Errorf("invalid %s_LISTEN", key)
		}
		target, err := netip.ParseAddrPort(get(key + "_TARGET"))
		if err != nil || target.Port() == 0 || !target.Addr().IsLoopback() || target.Addr().Zone() != "" || target.Addr().Is4In6() {
			return nil, fmt.Errorf("%s_TARGET must be numeric loopback", key)
		}
		ep := endpoint{listen: addr, target: target.String()}
		if name == "DEVICE" {
			ep.socket = get("ORBIT_WS_SOCKET")
			if !filepath.IsAbs(ep.socket) || filepath.Clean(ep.socket) != ep.socket {
				return nil, errors.New("ORBIT_WS_SOCKET must be an absolute local path")
			}
		} else if endpoints[0].target == ep.target || endpoints[0].listen == addr {
			return nil, errors.New("device and admin endpoints must be distinct")
		}
		endpoints = append(endpoints, ep)
	}
	return endpoints, nil
}

type certificate struct {
	certFile string
	keyFile  string
	current  atomic.Pointer[tls.Certificate]
}

func (c *certificate) reload() error {
	pair, err := tls.LoadX509KeyPair(c.certFile, c.keyFile)
	if err != nil {
		return errors.New("unable to load ORBIT_TLS_CERT and ORBIT_TLS_KEY")
	}
	return c.use(pair)
}

func (c *certificate) use(pair tls.Certificate) error {
	leaf, err := x509.ParseCertificate(pair.Certificate[0])
	now := time.Now()
	if err != nil || now.Before(leaf.NotBefore) || !now.Before(leaf.NotAfter) {
		return errors.New("TLS certificate is not currently valid")
	}
	pair.Leaf = leaf
	c.current.Store(&pair)
	return nil
}

// The panel rotates a single file by rename. Never read the public and
// private halves separately or let an incomplete rotation replace live TLS.
func (c *certificate) refresh(path string, previous os.FileInfo) (os.FileInfo, error) {
	if path == "" {
		return previous, nil
	}
	info, err := os.Lstat(path)
	if errors.Is(err, os.ErrNotExist) && previous == nil {
		return nil, nil
	}
	if err != nil || !info.Mode().IsRegular() || info.Size() > 128<<10 {
		return previous, errors.New("invalid gateway file")
	}
	if previous != nil && os.SameFile(info, previous) && info.ModTime() == previous.ModTime() {
		return previous, nil
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return previous, err
	}
	pair, err := tls.X509KeyPair(data, data)
	if err != nil {
		return previous, err
	}
	if err = c.use(pair); err != nil {
		return previous, err
	}
	return info, nil
}

func (c *certificate) get(*tls.ClientHelloInfo) (*tls.Certificate, error) {
	return c.current.Load(), nil
}

// Even transport errors can contain URLs, device credentials, or file names.
// Emit only fixed operational diagnostics from run().
var quiet = log.New(io.Discard, "", 0)

func (ep endpoint) server(c *certificate) *http.Server {
	protocols := new(http.Protocols)
	protocols.SetHTTP1(true) // EasyTier config connections use HTTP/1.1 Upgrade.
	return &http.Server{
		Handler: ep.handler(), ErrorLog: quiet, Protocols: protocols,
		TLSConfig:         &tls.Config{MinVersion: tls.VersionTLS12, GetCertificate: c.get},
		ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 12 * time.Second,
		WriteTimeout: 25 * time.Second, IdleTimeout: 45 * time.Second,
		MaxHeaderBytes: 16 << 10,
	}
}

func run(check bool) error {
	endpoints, err := settings(os.Getenv)
	if err != nil {
		return err
	}
	c := &certificate{certFile: os.Getenv("ORBIT_TLS_CERT"), keyFile: os.Getenv("ORBIT_TLS_KEY")}
	override := os.Getenv("ORBIT_TLS_OVERRIDE")
	active, err := c.refresh(override, nil)
	if err != nil {
		return errors.New("invalid panel certificate; renew via the local management tunnel")
	}
	if active == nil {
		if err := c.reload(); err != nil {
			return err
		}
	}
	if check {
		return nil
	}
	signals := make(chan os.Signal, 2)
	signal.Notify(signals, os.Interrupt, syscall.SIGTERM, syscall.SIGHUP)
	defer signal.Stop(signals)

	// Bind both sockets before serving either. Numeric IPv4 wildcards should
	// never cause Go to open an IPv6 dual-stack socket.
	var listeners []net.Listener
	for _, ep := range endpoints {
		network := "tcp4"
		if ep.listen.Addr().Is6() {
			network = "tcp6"
		}
		ln, err := net.Listen(network, ep.listen.String())
		if err != nil {
			return errors.New("cannot bind TLS listener")
		}
		defer ln.Close()
		listeners = append(listeners, ln)
	}
	failed := make(chan struct{}, len(listeners))
	var servers []*http.Server
	for i, ln := range listeners {
		srv := endpoints[i].server(c)
		servers = append(servers, srv)
		go func() {
			if err := srv.ServeTLS(ln, "", ""); !errors.Is(err, http.ErrServerClosed) {
				failed <- struct{}{}
			}
		}()
	}
	var changes <-chan time.Time
	if override != "" {
		refresh := time.NewTicker(2 * time.Second)
		defer refresh.Stop()
		changes = refresh.C
	}
	reported := false
	for {
		select {
		case <-changes:
			active, err = c.refresh(override, active)
			if err != nil && !reported {
				log.Print("TLS refresh failed, keeping loaded certificate")
			}
			reported = err != nil
		case <-failed:
			return errors.New("TLS listener stopped unexpectedly")
		case sig := <-signals:
			if sig == syscall.SIGHUP {
				if active == nil {
					if err := c.reload(); err != nil {
						log.Print("TLS refresh failed, keeping loaded certificate")
					}
				}
				continue
			}
			ctx, cancel := context.WithTimeout(context.Background(), 6*time.Second)
			defer cancel()
			for _, srv := range servers {
				if srv.Shutdown(ctx) != nil {
					srv.Close()
				}
			}
			return nil
		}
	}
}

func main() {
	check := len(os.Args) == 2 && os.Args[1] == "-check"
	if len(os.Args) != 1 && !check {
		log.Fatal("usage: orbit-edge [-check]")
	}
	if err := run(check); err != nil {
		log.Fatal(err)
	}
}
