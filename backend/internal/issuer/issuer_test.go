package issuer

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"testing"
	"time"
)

const fixedID = "a41144d1-7511-4246-85f8-74271f6a3dac"

func TestValidation(t *testing.T) {
	for _, raw := range []string{"", "file:///etc/passwd", "tcp://127.0.0.1", "udp://localhost:0", "tcp://user:password@host:100", "tcp://localhost:65536", "tcp://h:12/--listen"} {
		if _, err := New(Options{Dir: t.TempDir(), Peers: []string{raw}}); !errors.Is(err, errInvalid) {
			t.Errorf("unexpected relay validation for %q", raw)
		}
	}
	m := &Manager{}
	for _, tc := range []struct {
		id     string
		groups []string
		ttl    time.Duration
	}{
		{"fake", nil, time.Minute}, {fixedID, []string{"member,admin"}, time.Minute},
		{fixedID, []string{"--allow-relay"}, time.Minute}, {fixedID, nil, time.Millisecond},
	} {
		if s, e := m.Issue(t.Context(), Network{ID: "1", Name: "room", Secret: "secret"}, tc.id, tc.groups, tc.ttl); s != "" || !errors.Is(e, errInvalid) {
			t.Error("invalid issuance parameters accepted")
		}
	}
	if err := m.Revoke(t.Context(), Network{}, "--help"); !errors.Is(err, errInvalid) {
		t.Error("invalid revoke accepted")
	}
	if err := m.Ensure(t.Context(), Network{ID: "r", Name: "--peers", Secret: "secret"}); !errors.Is(err, errInvalid) {
		t.Error("invalid room accepted")
	}
	if err := m.Ensure(t.Context(), Network{ID: "r", Name: "room", Secret: "secret", Peers: []string{"--listen"}}); !errors.Is(err, errInvalid) {
		t.Error("invalid room peer accepted")
	}
}
func TestPerRoomOnlyRejectsEmptySnapshotAndGlobalFallback(t *testing.T) {
	m := &Manager{opts: Options{PerRoomOnly: true}}
	if err := m.Ensure(t.Context(), Network{ID: "r", Name: "room", Secret: "fixture"}); !errors.Is(err, errInvalid) {
		t.Fatal("empty room reached the authority")
	}
	if _, err := New(Options{Dir: t.TempDir(), PerRoomOnly: true, Peers: []string{"tcp://127.0.0.1:21010"}}); !errors.Is(err, errInvalid) {
		t.Fatal("implicit peer configured in per-room mode")
	}
}

func TestEnvironment(t *testing.T) {
	t.Setenv("ET_NETWORK_SECRET", "must-not-leak")
	t.Setenv("SENSITIVE_BACKEND_TOKEN", "must-not-leak")
	cmd := exec.Command("unused")
	dir := t.TempDir()
	command(cmd, dir)
	if strings.Contains(strings.Join(cmd.Env, "\n"), "must-not-leak") {
		t.Error("inherited secrets")
	}
	if cmd.Dir != dir {
		t.Error("wrong process directory")
	}
}

func TestStopCancelsQueuedOperations(t *testing.T) {
	life, stop := context.WithCancel(t.Context())
	r := &room{gate: make(chan struct{}, 1), life: life, stop: stop}
	r.gate <- struct{}{}
	m := &Manager{rooms: map[string]*room{"room": r}}
	finished := make(chan struct{})
	go func() {
		m.Stop("room")
		close(finished)
	}()
	select {
	case <-life.Done():
	case <-time.After(time.Second):
		t.Fatal("Stop did not interrupt pending work")
	}
	<-r.gate
	select {
	case <-finished:
	case <-time.After(time.Second):
		t.Fatal("Stop blocked")
	}
	m.Close()
	m.Close()
	if !errors.Is(m.Ensure(t.Context(), Network{ID: "room", Name: "room", Secret: "secret"}), errClosed) {
		t.Error("closed manager started a room")
	}
}

func randomSecret(t *testing.T) string {
	t.Helper()
	b := make([]byte, 32)
	if _, e := rand.Read(b); e != nil {
		t.Fatal(e)
	}
	return hex.EncodeToString(b)
}

func TestCredentialDefaultReplies(t *testing.T) {
	for _, tc := range []struct {
		raw, key        string
		legacy, current bool
	}{
		{`{"success":true}`, "success", true, true},
		{`{"success":false}`, "success", true, true},
		{`{"credentials":[]}`, "credentials", true, true},
		{`{}`, "success", false, true},
		{`{}`, "credentials", false, true},
		{`null`, "success", false, false},
		{`{"success":null}`, "success", false, false},
		{`{"success":"false"}`, "success", false, false},
		{`{"credentials":null}`, "credentials", false, false},
		{`{"credentials":{}}`, "credentials", false, false},
		{`{"error":"unknown"}`, "credentials", false, false},
		{`{"success":true,"error":true}`, "success", false, false},
	} {
		var fields map[string]json.RawMessage
		if err := json.Unmarshal([]byte(tc.raw), &fields); err != nil {
			t.Fatal(err)
		}
		for _, omit := range []bool{false, true} {
			m := Manager{omitDefaults: omit}
			var dst any = new(bool)
			if tc.key == "credentials" {
				dst = new([]struct{})
			}
			want := tc.legacy
			if omit {
				want = tc.current
			}
			if ok := m.credentialReply(fields, tc.key, dst) == nil; ok != want {
				t.Errorf("%s %s omitDefaults=%v: accepted=%v", tc.key, tc.raw, omit, ok)
			}
		}
	}
}

// ETROOMS_TEST_BIN must point to an independently verified compatible release.
// Never starts any service, external listener, or TUN device.
func TestLoopback(t *testing.T) {
	bin := os.Getenv("ETROOMS_TEST_BIN")
	if bin == "" {
		t.Skip("set ETROOMS_TEST_BIN to run the isolated EasyTier integration test")
	}
	suffix := ""
	if runtime.GOOS == "windows" {
		suffix = ".exe"
	}
	ctx, cancel := context.WithTimeout(t.Context(), 30*time.Second)
	defer cancel()
	core := filepath.Join(bin, "easytier-core"+suffix)
	cli := filepath.Join(bin, "easytier-cli"+suffix)
	relayDir := t.TempDir()
	listen, e := localAddr()
	if e != nil {
		t.Fatal(e)
	}
	peerURL := "tcp://" + listen
	rpc, e := localAddr()
	if e != nil {
		t.Fatal(e)
	}
	network := Network{ID: "../../test", Name: "test-" + randomSecret(t)[:16], Secret: randomSecret(t)}
	relay := exec.CommandContext(ctx, core, "-l", peerURL, "--network-name", "relay-"+randomSecret(t)[:16],
		"--private-mode", "false", "--relay-network-whitelist", network.Name, "--relay-all-peer-rpc", "false",
		"--hostname", "test-relay", "--secure-mode", "true", "--rpc-portal", rpc,
		"--no-tun", "--disable-p2p", "--disable-upnp", "--disable-ipv6", "--disable-udp-hole-punching",
		"--disable-tcp-hole-punching", "--bind-device", "false", "--stun-servers", "--stun-servers-v6",
		"--console-log-level", "off", "--file-log-level", "off")
	command(relay, relayDir)
	relay.Env = append(relay.Env, "ET_NETWORK_SECRET="+randomSecret(t))
	if err := relay.Start(); err != nil {
		t.Fatal("relay failed to start")
	}
	defer func() { _ = relay.Process.Kill(); _ = relay.Wait() }()
	m, e := New(Options{Core: core, CLI: cli, Dir: t.TempDir(), Peers: []string{peerURL}})
	if e != nil {
		t.Fatal(e)
	}
	defer m.Close()
	if e = m.Ensure(ctx, network); e != nil {
		t.Fatal("waiting for relay:", e)
	}
	p := m.rooms[network.ID].core
	if filepath.Dir(p.dir) != m.opts.Dir {
		t.Fatal("room directory escaped private root")
	}
	groups := []string{"player", "groupA"}
	issue := func() (string, error) { return m.Issue(ctx, network, fixedID, groups, 2*time.Minute) }
	first, e := issue()
	if e != nil || first == "" {
		t.Fatal("initial issue:", e)
	}
	if strings.Contains(strings.Join(p.cmd.Args, " "), network.Secret) {
		t.Fatal("secret in command line")
	}
	var wg sync.WaitGroup
	for range 3 {
		wg.Add(1)
		go func() {
			defer wg.Done()
			val, e := issue()
			if val != first || e != nil {
				t.Error("concurrent idempotent issuance:", e)
			}
		}()
	}
	wg.Wait()
	if m.rooms[network.ID].core != p {
		t.Fatal("healthy issuer was replaced")
	}
	if val, e := m.Issue(ctx, network, fixedID, []string{"different"}, 2*time.Minute); e == nil || val != "" {
		t.Fatal("privilege change silently reused old credential")
	}
	m.Stop(network.ID)
	if p.alive() {
		t.Fatal("Stop did not reap issuer")
	}
	if second, e := issue(); e != nil || first != second {
		t.Fatal("idempotence after restart:", e)
	}
	// The issuer has no virtual IP or listener. A credential issued before
	// restart must still admit a guest through the independent shared relay.
	guestRPC, e := localAddr()
	if e != nil {
		t.Fatal(e)
	}
	guest := exec.CommandContext(ctx, core, "--no-listener", "--peers", peerURL, "--network-name", network.Name,
		"--hostname", "guest", "--secure-mode", "true", "--rpc-portal", guestRPC, "--ipv4", "10.253.240.2/24",
		"--no-tun", "--disable-p2p", "--disable-upnp", "--disable-ipv6", "--disable-udp-hole-punching",
		"--disable-tcp-hole-punching", "--bind-device", "false", "--stun-servers", "--stun-servers-v6",
		"--console-log-level", "off", "--file-log-level", "off")
	command(guest, t.TempDir())
	guest.Env = append(guest.Env, "ET_CREDENTIAL="+first)
	if e := guest.Start(); e != nil {
		t.Fatal("guest failed to start")
	}
	defer func() { _ = guest.Process.Kill(); _ = guest.Wait() }()
	authority := m.rooms[network.ID].core
	expectGuest := func(want bool) {
		t.Helper()
		until := time.Now().Add(8 * time.Second)
		for time.Now().Before(until) && ctx.Err() == nil {
			var rows []peer
			if err := authority.call(ctx, &rows, "peer", "list"); err != nil {
				t.Fatal(err)
			}
			hasGuest, hasRelay := false, false
			for _, row := range rows {
				if row.Hostname == "guest" && row.Cost == "relay(2)" {
					hasGuest = true
				}
				if row.Hostname == "PublicServer_test-relay" && row.Cost == "p2p" {
					hasRelay = true
				}
			}
			if hasRelay && hasGuest == want {
				return
			}
			time.Sleep(180 * time.Millisecond)
		}
		t.Fatalf("shared-relay guest membership did not reach %v", want)
	}
	expectGuest(true)
	if e := m.Revoke(ctx, network, fixedID); e != nil {
		t.Fatal("revoke:", e)
	}
	expectGuest(false)
	if e := m.Revoke(ctx, network, fixedID); e != nil {
		t.Fatal("second revoke:", e)
	}
	m.Stop(network.ID)
	if third, e := issue(); e != nil || third == first {
		t.Fatal("stale credential restored after revoke:", e)
	}
	p = m.rooms[network.ID].core
	m.Close()
	if p.alive() {
		t.Fatal("Close did not reap issuer")
	}

	// Unreachable loopback endpoint: an RPC-ready process must not mint credentials.
	bad, e := localAddr()
	if e != nil {
		t.Fatal(e)
	}
	off, e := New(Options{Core: core, CLI: cli, Dir: t.TempDir(), Peers: []string{"tcp://" + bad}})
	if e != nil {
		t.Fatal(e)
	}
	defer off.Close()
	short, end := context.WithTimeout(ctx, 1500*time.Millisecond)
	defer end()
	if val, e := off.Issue(short, network, fixedID, groups, time.Minute); val != "" || !errors.Is(e, context.DeadlineExceeded) {
		t.Fatal("offline issue did not time out:", e)
	}
	if rows, e := off.rooms[network.ID].core.records(); e != nil || len(rows) > 0 {
		t.Fatal("offline credential persisted")
	}
	// A newly created room can use a different relay from the daemon default.
	off.Stop(network.ID)
	network.ID = "override"
	network.Peers = []string{peerURL}
	if e := off.Ensure(ctx, network); e != nil {
		t.Fatal("room-specific relay did not override the offline default:", e)
	}
}
