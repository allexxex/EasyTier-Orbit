package main

import (
	"bufio"
	"bytes"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"encoding/pem"
	"fmt"
	"io"
	"math/big"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestConfiguration(t *testing.T) {
	env := map[string]string{
		"ORBIT_DEVICE_LISTEN": "127.0.0.1:18443",
		"ORBIT_DEVICE_TARGET": "127.0.0.1:17982",
		"ORBIT_WS_SOCKET":     filepath.Join(t.TempDir(), "web.sock"),
	}
	read := func(name string) string { return env[name] }
	if eps, err := settings(read); err != nil || len(eps) != 1 || eps[0].socket == "" {
		t.Fatal("expected device only by default")
	}
	env["ORBIT_ADMIN_LISTEN"] = "[::1]:19443"
	env["ORBIT_ADMIN_TARGET"] = "[::1]:17980"
	if eps, err := settings(read); err != nil || len(eps) != 2 || eps[1].socket != "" {
		t.Fatal("expected distinct admin endpoint")
	}
	for _, tc := range []struct{ key, bad string }{
		{"ORBIT_ADMIN_TARGET", "https://localhost"},
		{"ORBIT_ADMIN_TARGET", "127.0.0.1:17982"},
		{"ORBIT_DEVICE_TARGET", "0.0.0.0:17982"},
		{"ORBIT_DEVICE_TARGET", "192.0.2.1:17982"},
		{"ORBIT_ADMIN_LISTEN", "127.0.0.1:18443"},
		{"ORBIT_DEVICE_LISTEN", ":443"},
		{"ORBIT_DEVICE_LISTEN", "127.0.0.1:0"},
		{"ORBIT_WS_SOCKET", "relative.sock"},
	} {
		old := env[tc.key]
		env[tc.key] = tc.bad
		if _, err := settings(read); err == nil {
			t.Fatalf("accepted invalid %s", tc.key)
		}
		env[tc.key] = old
	}
}

func temporaryTLS(t *testing.T) (*certificate, *tls.Config) {
	t.Helper()
	pub, key, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	leaf := &x509.Certificate{
		SerialNumber: big.NewInt(1), IPAddresses: []net.IP{net.IPv4(127, 0, 0, 1)},
		NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour),
	}
	der, err := x509.CreateCertificate(rand.Reader, leaf, leaf, pub, key)
	if err != nil {
		t.Fatal(err)
	}
	private, err := x509.MarshalPKCS8PrivateKey(key)
	if err != nil {
		t.Fatal(err)
	}
	dir := t.TempDir()
	c := &certificate{certFile: filepath.Join(dir, "cert.pem"), keyFile: filepath.Join(dir, "key.pem")}
	for name, data := range map[string]pem.Block{
		c.certFile: {Type: "CERTIFICATE", Bytes: der},
		c.keyFile:  {Type: "PRIVATE KEY", Bytes: private},
	} {
		if err := os.WriteFile(name, pem.EncodeToMemory(&data), 0600); err != nil {
			t.Fatal(err)
		}
	}
	if err := c.reload(); err != nil {
		t.Fatal(err)
	}
	roots := x509.NewCertPool()
	roots.AddCert(c.current.Load().Leaf)
	return c, &tls.Config{RootCAs: roots, MinVersion: tls.VersionTLS12}
}

func startTLS(t *testing.T, ep endpoint, c *certificate) string {
	t.Helper()
	srv := ep.server(c)
	ln, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	go srv.ServeTLS(ln, "", "")
	t.Cleanup(func() { srv.Close() })
	return ln.Addr().String()
}

func TestHTTPIsolationAndTLS(t *testing.T) {
	c, tc := temporaryTLS(t)
	original := c.current.Load()
	if err := os.WriteFile(c.keyFile, []byte("invalid"), 0600); err != nil {
		t.Fatal(err)
	}
	if c.reload() == nil || c.current.Load() != original {
		t.Fatal("invalid key should never replace active TLS key pair")
	}
	backend := func(role string) string {
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.Header.Get("Authorization") != "Bearer fixture" || r.Header.Get("Content-Type") != "application/json" ||
				r.Header.Get("X-Real-IP") != "127.0.0.1" || len(r.Header.Values("X-Real-IP")) != 1 ||
				r.Header.Get("Forwarded") != "" || r.Header.Get("X-Forwarded-For") != "" ||
				r.Header.Get("X-Forwarded-Host") != "" || r.Header.Get("X-Internal-Auth") != "" ||
				r.Header.Get("Cookie") != "" || r.Host == "external.invalid" {
				t.Error("outbound headers were not rebuilt correctly")
			}
			data, _ := io.ReadAll(r.Body)
			fmt.Fprint(w, role+" "+r.RequestURI+" "+string(data))
		}))
		t.Cleanup(srv.Close)
		return srv.Listener.Addr().String()
	}
	device := startTLS(t, endpoint{target: backend("device"), socket: filepath.Join(t.TempDir(), "missing.sock")}, c)
	admin := startTLS(t, endpoint{target: backend("admin")}, c)
	client := &http.Client{Transport: &http.Transport{TLSClientConfig: tc}, Timeout: 4 * time.Second}
	defer client.CloseIdleConnections()
	for _, test := range []struct {
		addr, method, path, role string
	}{
		{device, "GET", "/healthz", "device"},
		{admin, "GET", "/healthz", "admin"},
		{device, "GET", "/api/my-rooms?roster=1", "device"},
		{device, "POST", "/api/register", "device"},
		{device, "POST", "/api/join", "device"},
		{device, "PUT", "/api/my-rooms/room-id", "device"},
		{admin, "GET", "/", "admin"},
		{admin, "GET", "/assets/app.js", "admin"},
		{admin, "POST", "/api/admin/login", "admin"},
		{device, "GET", "/", ""},
		{device, "POST", "/api/admin/login", ""},
		{admin, "POST", "/api/register", ""},
		{admin, "POST", "/validate-token", ""},
		{admin, "GET", "/api/internal/sessions", ""},
		{device, "GET", "/api/internal/sessions", ""},
		{device, "POST", "/lab/stop", ""},
	} {
		req, err := http.NewRequest(test.method, "https://"+test.addr+test.path, strings.NewReader("{}"))
		if err != nil {
			t.Fatal(err)
		}
		req.Host = "external.invalid"
		req.Header.Set("Authorization", "Bearer fixture")
		req.Header.Set("Content-Type", "application/json")
		for _, name := range []string{"X-Internal-Auth", "X-Real-IP", "X-Forwarded-For", "X-Forwarded-Host", "Forwarded", "Cookie"} {
			req.Header.Set(name, "discard")
		}
		resp, err := client.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		data, _ := io.ReadAll(resp.Body)
		resp.Body.Close()
		if test.role == "" {
			if resp.StatusCode != http.StatusNotFound {
				t.Fatalf("exposed %s", test.path)
			}
		} else if resp.StatusCode != http.StatusOK || string(data) != test.role+" "+test.path+" {}" {
			t.Fatalf("incorrect routing on %s", test.path)
		}
	}
}

func TestWebSocketUpgrade(t *testing.T) {
	// Keep the absolute socket path short enough for Windows AF_UNIX.
	dir, err := os.MkdirTemp("", "ows-")
	if err != nil {
		t.Fatal(err)
	}
	socket := filepath.Join(dir, "ws")
	defer os.Remove(dir)
	defer os.Remove(socket)
	ln, err := net.Listen("unix", socket)
	if err != nil {
		t.Fatal(err)
	}
	defer ln.Close()
	frame := []byte{0x82, 0x83, 1, 2, 3, 4, 1, 0xfd, 0x83}
	reply := []byte{0x82, 3, 0, 0xff, 0x80}
	const key = "dGhlIHNhbXBsZSBub25jZQ=="
	const uri = "/opaque/%2Fpath?x=q%2Bs"
	ws := &http.Server{Handler: http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/no-upgrade" {
			http.Error(w, "private error", http.StatusForbidden)
			return
		}
		if !websocket(r) || r.RequestURI != uri || r.Header.Get("Sec-WebSocket-Key") != key ||
			r.Header.Get("X-Internal-Auth") != "" || r.Header.Get("Authorization") != "" ||
			r.Header.Get("X-Real-IP") != "127.0.0.1" {
			t.Error("unexpected WS handshake")
			return
		}
		conn, rw, err := http.NewResponseController(w).Hijack()
		if err != nil {
			t.Error("unable to switch protocol")
			return
		}
		defer conn.Close()
		conn.SetDeadline(time.Now().Add(4 * time.Second))
		fmt.Fprint(rw, "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=\r\n\r\n")
		rw.Flush()
		buf := make([]byte, len(frame))
		if _, err := io.ReadFull(rw, buf); err != nil || !bytes.Equal(frame, buf) {
			t.Error("binary data not delivered to WS backend")
			return
		}
		conn.Write(reply)
	})}
	go ws.Serve(ln)
	defer ws.Close()
	c, tc := temporaryTLS(t)
	device := startTLS(t, endpoint{target: "127.0.0.1:0", socket: socket}, c)
	admin := startTLS(t, endpoint{target: "127.0.0.1:0"}, c)
	for _, test := range []struct {
		addr, uri, version string
		want               int
	}{
		{device, uri, "13", 101},
		{device, "/no-upgrade", "13", 502},
		{admin, uri, "13", 400},
		{device, "/healthz", "9", 400},
	} {
		conn, err := tls.DialWithDialer(&net.Dialer{Timeout: 4 * time.Second}, "tcp4", test.addr, tc)
		if err != nil {
			t.Fatal(err)
		}
		defer conn.Close()
		conn.SetDeadline(time.Now().Add(4 * time.Second))
		fmt.Fprintf(conn, "GET %s HTTP/1.1\r\nHost: %s\r\nConnection: keep-alive, Upgrade\r\nUpgrade: WebSocket\r\nSec-WebSocket-Key: %s\r\nSec-WebSocket-Version: %s\r\nAuthorization: discard\r\nX-Internal-Auth: discard\r\n\r\n", test.uri, test.addr, key, test.version)
		r := bufio.NewReader(conn)
		res, err := http.ReadResponse(r, nil)
		if err != nil {
			t.Fatal(err)
		}
		if res.StatusCode != test.want {
			t.Fatalf("status %d want %d", res.StatusCode, test.want)
		}
		if test.want == 101 {
			conn.Write(frame)
			buf := make([]byte, len(reply))
			if _, err := io.ReadFull(r, buf); err != nil || !bytes.Equal(reply, buf) {
				t.Fatal("binary data not delivered to TLS client")
			}
		}
		res.Body.Close()
		conn.Close()
	}
}
