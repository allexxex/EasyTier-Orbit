package main

import (
	"bufio"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"
)

// Check the actual 2.6.4 client's HTTP Upgrade against the same routing
// handler as production. This uses loopback WS; TestWebSocketUpgrade tests
// the TLS and binary frame transport separately with a disposable CA.
func TestCoreUpgradeCompatibility(t *testing.T) {
	dir := os.Getenv("ETROOMS_TEST_BIN")
	if dir == "" {
		t.Skip("set ETROOMS_TEST_BIN to the pinned EasyTier 2.6.4 directory")
	}
	binary := "easytier-core"
	want := "35b854e0c5853c02733870488c977200f6aa06d09c08d5dc7f9f9e150e7be8d5"
	if runtime.GOOS == "windows" {
		binary += ".exe"
		want = "da7eb2d24b5416f3d3407636949e964a0750e3f9dc53a828cb6799a57ead445d"
	}
	core, err := filepath.Abs(filepath.Join(dir, binary))
	if err != nil {
		t.Fatal("unable to resolve test core")
	}
	data, err := os.ReadFile(core)
	digest := sha256.Sum256(data)
	if err != nil || hex.EncodeToString(digest[:]) != want {
		t.Fatal("expected pinned EasyTier 2.6.4 amd64 test binary")
	}
	// Keep the path within the Windows AF_UNIX bound.
	work, err := os.MkdirTemp("", "oc-")
	if err != nil {
		t.Fatal(err)
	}
	defer os.RemoveAll(work)
	socket := filepath.Join(work, "ws")
	ln, err := net.ListenUnix("unix", &net.UnixAddr{Name: socket, Net: "unix"})
	if err != nil {
		t.Fatal(err)
	}
	defer ln.Close()
	edge := httptest.NewServer(endpoint{target: "127.0.0.1:0", socket: socket}.handler())
	defer edge.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 12*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, core, "--no-tun", "--no-listener", "--rpc-portal", "127.0.0.1:0",
		"--disable-p2p", "--disable-ipv6", "--disable-upnp", "--disable-udp-hole-punching",
		"--disable-tcp-hole-punching", "--stun-servers", "--stun-servers-v6", "--file-log-level", "off",
		"--console-log-level", "off", "--machine-id", "30000000-0000-4000-8000-000000000001")
	cmd.Dir = work
	cmd.Env = []string{"NO_PROXY=*", "ET_CONFIG_SERVER=ws://" + edge.Listener.Addr().String() + "/" + strings.Repeat("a", 30)}
	for _, name := range []string{"SystemRoot", "WINDIR", "SystemDrive"} {
		if value := os.Getenv(name); value != "" {
			cmd.Env = append(cmd.Env, name+"="+value)
		}
	}
	for _, name := range []string{"HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "TMPDIR", "TMP", "TEMP"} {
		cmd.Env = append(cmd.Env, name+"="+work)
	}
	if err := cmd.Start(); err != nil {
		t.Fatal("unable to start test core")
	}
	defer func() { cancel(); _ = cmd.Wait() }()
	deadline, _ := ctx.Deadline()
	ln.SetDeadline(deadline)
	conn, err := ln.Accept()
	if err != nil {
		t.Fatal("no configuration upgrade received from EasyTier")
	}
	defer conn.Close()
	conn.SetDeadline(deadline)
	req, err := http.ReadRequest(bufio.NewReader(conn))
	if err != nil || !websocket(req) || req.Header.Get("X-Real-IP") != "127.0.0.1" {
		t.Fatal("unexpected configuration handshake")
	}
	req.Body.Close()
}
