package rooms

import (
	"bytes"
	"encoding/json"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"reflect"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"
)

const (
	codePath    = "/api/admin/relay-code"
	profilePath = "/api/admin/relay-profile"
	claimPath   = "/api/relay/claim"
)

func quickFixture(t *testing.T) *fixture {
	t.Helper()
	dir := t.TempDir()
	t.Setenv("CREDENTIALS_DIRECTORY", dir)
	mesh := relayMesh{Name: "orbit-" + token(16), Secret: token(32), Networks: []string{"room-" + token(16), "room-" + token(16)}}
	raw, _ := json.Marshal(mesh)
	if err := os.WriteFile(filepath.Join(dir, "mesh.json"), raw, 0600); err != nil {
		t.Fatal(err)
	}
	f := &fixture{T: t, fake: &fakeNet{}, opt: Options{
		Dir: t.TempDir(), AdminPassword: token(16), HookKey: token(24), Quick: true, TrustProxyIP: true,
		NetworkPool: mesh.Networks, RelayTransport: "tcp", InitialPool: "10.72.0.0/16",
	}}
	f.open()
	t.Cleanup(func() { f.s.Close() })
	return f
}

func TestStandaloneNeedsTrustedGatewayAndMatchingNetworkPool(t *testing.T) {
	f := quickFixture(t)
	for _, edit := range []func(*Options){
		func(o *Options) { o.Lab = true },
		func(o *Options) { o.TrustProxyIP = false },
		func(o *Options) { o.ConfigServer = "wss://device.test" },
		func(o *Options) { o.Peers = []string{"tcp://127.0.0.1:21010"} },
		func(o *Options) { o.NetworkPool = o.NetworkPool[1:] },
		func(o *Options) { o.NetworkPool = nil },
	} {
		opt := f.opt
		opt.Dir = t.TempDir()
		edit(&opt)
		if s, err := New(opt, f.fake, f.fake); err == nil {
			s.Close()
			t.Fatal("accepted invalid standalone hub")
		}
	}
	t.Setenv("CREDENTIALS_DIRECTORY", t.TempDir())
	if _, err := loadMesh(f.opt.NetworkPool); err == nil {
		t.Fatal("missing mesh credential accepted")
	}
}

func TestBlankHubStartsAndStoresRelayChanges(t *testing.T) {
	f := quickFixture(t)
	for _, endpoint := range []string{"/healthz", "/invite"} {
		if request(f.deviceAPI, "GET", endpoint, "", "", nil).Code != 200 {
			t.Fatal("empty hub lost device landing pages")
		}
	}
	settings := f.call(200, "GET", settingsPath, f.admin, nil)
	if settings["quick_setup"] != true || settings["device_url"] != "" || settings["config_server"] != "" ||
		!reflect.DeepEqual(settings["peers"], []any{}) || !reflect.DeepEqual(settings["relay_status"], []any{}) {
		t.Fatal("unconfigured settings must have empty arrays and no guessed origin")
	}
	for _, target := range []string{"/api/admin/rooms", profilePath, codePath} {
		if result := f.call(409, "POST", target, f.admin, object{}); result["error"] != "relay_not_configured" {
			t.Fatal("missing relay not explained")
		}
	}
	if len(f.s.snapshot().Rooms) != 0 {
		t.Fatal("failed creation consumed a room")
	}
	f.call(200, "PATCH", settingsPath, f.admin, object{"registration_password": token(8)})
	f.call(200, "PATCH", settingsPath, f.admin, object{"registration_password": ""})
	f.call(400, "PATCH", settingsPath, f.admin, object{"peers": nil})
	const tcp = "tcp://10.1.2.3:32888"
	f.call(200, "PATCH", settingsPath, f.admin, object{"peers": []string{tcp, "udp://10.1.2.3:32888"}})
	id := f.create(object{})
	f.call(200, "PATCH", settingsPath, f.admin, object{"peers": []string{}})
	f.s.Close()
	f.opt.RequireInitialized = true
	f.open()
	if !slices.Equal(f.s.snapshot().Rooms[id].PeerURLs, []string{tcp}) ||
		!reflect.DeepEqual(f.call(200, "GET", settingsPath, f.admin, nil)["peers"], []any{}) {
		t.Fatal("clearing peers changed existing room or failed to persist")
	}
	f.call(409, "POST", "/api/admin/rooms", f.admin, object{"name": "second"})
}

func TestRegistrationUsesOnlyValidatedEdgeOrConfiguredOrigin(t *testing.T) {
	f := quickFixture(t)
	requestRegistration := func(expect int, remote string, hosts ...string) string {
		t.Helper()
		data, _ := json.Marshal(object{"hostname": "node", "platform": "windows"})
		req := httptest.NewRequest("POST", "/api/register", bytes.NewReader(data))
		req.RemoteAddr = remote
		req.Header.Set("X-Forwarded-Host", "wrong-host.test")
		req.Header.Set("Forwarded", "host=wrong-host.test")
		for _, h := range hosts {
			req.Header.Add("X-Orbit-Device-Host", h)
		}
		rec := httptest.NewRecorder()
		f.deviceAPI.ServeHTTP(rec, req)
		if rec.Code != expect {
			t.Fatalf("registration returned %d, wanted %d", rec.Code, expect)
		}
		if expect != 201 {
			return ""
		}
		var reply struct {
			Config string `json:"config_server"`
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &reply); err != nil {
			t.Fatal(err)
		}
		at := strings.LastIndex(reply.Config, "/")
		if at < 0 || !lowerHex(reply.Config[at+1:], 30) {
			t.Fatal("invalid device token format")
		}
		return reply.Config[:at]
	}
	const fromProxy = "127.0.0.1:8080"
	requestRegistration(400, fromProxy)
	requestRegistration(400, "10.0.0.1:8000", "bad.test")
	requestRegistration(400, fromProxy, "a.test", "b.test")
	requestRegistration(400, fromProxy, "user@bad.test")
	if len(f.s.snapshot().Devices) != 0 {
		t.Fatal("device stored before configuration was validated")
	}
	for _, host := range []string{"EDGE.example:32456", "10.1.1.2:30101", "[::1]:20443"} {
		if requestRegistration(201, fromProxy, host) != "wss://"+strings.ToLower(host) {
			t.Fatal("wrong NAT port or header selected")
		}
	}
	for _, bad := range []any{nil, 42, "http://example.org", "https://a:", "https://a:0", "https://a:66000", "https://a:03",
		"https://" + url.UserPassword("fixture", token(8)).String() + "@a", "https://a?secret", "https://a#anything", "https://a/room",
		"https://a/", "https://[fe80::1%25eth0]", "https://host.test..", "https://0.0.0.0", "https://[::]", "https://[example]"} {
		f.call(400, "PATCH", settingsPath, f.admin, object{"device_url": bad})
	}
	f.call(200, "PATCH", settingsPath, f.admin, object{"device_url": "https://Devices.example:38000"})
	f.s.Close()
	f.open()
	settings := f.call(200, "GET", settingsPath, f.admin, nil)
	if settings["device_url"] != "https://devices.example:38000" || settings["config_server"] != "wss://devices.example:38000" ||
		requestRegistration(201, fromProxy, "x.example") != settings["config_server"] {
		t.Fatal("explicit device origin was not persisted or used")
	}
	f.call(200, "PATCH", settingsPath, f.admin, object{"device_url": ""})
	if requestRegistration(201, fromProxy, "another.test") != "wss://another.test" {
		t.Fatal("could not switch back to automatic discovery")
	}
}

func TestStandaloneRelayProfileAndSingleUseClaim(t *testing.T) {
	f := quickFixture(t)
	address := "10.10.10.10:32012"
	spec := object{"endpoint": address, "listen_port": 22555}
	f.call(200, "PATCH", settingsPath, f.admin, object{
		"peers":      []string{"tcp://10.10.10.10:32011", "udp://10.10.10.10:32011", "tcp://" + address},
		"device_url": "https://site.test:32443",
	})
	for _, path := range []string{profilePath, codePath} {
		f.call(401, "POST", path, "", spec)
		if request(f.deviceAPI, "POST", path, f.admin, "", spec).Code != 404 {
			t.Fatal("management route available to devices")
		}
		for _, invalid := range []object{
			{"endpoint": "10.10.10.10:32013"}, {"endpoint": address, "listen_port": 1023},
			{"endpoint": address, "listen_port": 0},
			{"endpoint": address, "listen_port": 21111}, {"endpoint": address, "listen_port": 65536},
			{"endpoint": address, "role": "hub"},
		} {
			f.call(400, "POST", path, f.admin, invalid)
		}
	}
	if request(f.adminAPI, "POST", claimPath, f.admin, "", object{}).Code != 404 {
		t.Fatal("claim route available to administrative port")
	}
	exported := f.call(200, "POST", profilePath, f.admin, spec)
	var profile relayProfile
	b, _ := json.Marshal(exported)
	if json.Unmarshal(b, &profile) != nil || len(exported) != 4 || profile.Role != "relay" || profile.LocalRelay != "relay2" ||
		!reflect.DeepEqual(profile.Backbone, f.s.mesh) || !reflect.DeepEqual(profile.Relays, []relayNode{
		{"relay1", "0.0.0.0:21010", "10.10.10.10:32011"}, {"relay2", "0.0.0.0:22555", address},
	}) {
		t.Fatal("invalid profile")
	}
	grant := f.call(201, "POST", codePath, f.admin, spec)
	code, _ := grant["code"].(string)
	expiry, err := time.Parse(time.RFC3339Nano, grant["expires_at"].(string))
	if !lowerHex(code, 64) || err != nil || time.Until(expiry) > 10*time.Minute || time.Until(expiry) < 9*time.Minute ||
		grant["device_url"] != "https://site.test:32443" || len(grant) != 3 {
		t.Fatal("invalid grant")
	}
	f.call(403, "POST", claimPath, "", object{"code": token(32)})
	// Simultaneous claims must not issue the same credential twice.
	var group sync.WaitGroup
	results := make(chan *httptest.ResponseRecorder, 6)
	for range cap(results) {
		group.Go(func() { results <- request(f.deviceAPI, "POST", claimPath, "", "", object{"code": code}) })
	}
	group.Wait()
	close(results)
	success := 0
	for response := range results {
		if response.Header().Get("Cache-Control") != "no-store" {
			t.Fatal("secret responses can be cached")
		}
		if response.Code == 200 {
			success++
			var claimed relayProfile
			if json.Unmarshal(response.Body.Bytes(), &claimed) != nil || !reflect.DeepEqual(claimed, profile) {
				t.Fatal("wrong profile claimed")
			}
		} else if response.Code != 403 {
			t.Fatal("unexpected duplicate claim status")
		}
	}
	if success != 1 {
		t.Fatal("ticket not single use")
	}
	for _, path := range []string{settingsPath, "/api/admin/audit", "/api/admin/devices", "/api/admin/rooms", "/healthz"} {
		b := request(f.adminAPI, "GET", path, f.admin, "", nil).Body.String()
		for _, secret := range []string{code, digest(code), f.s.mesh.Secret, f.s.mesh.Name} {
			if strings.Contains(b, secret) {
				t.Fatal("credential leaked")
			}
		}
	}
}

func TestRelayCodeInvalidationAndTopologyChecks(t *testing.T) {
	f := quickFixture(t)
	const node = "10.1.1.1:20000"
	set := func(peers ...string) { f.call(200, "PATCH", settingsPath, f.admin, object{"peers": peers}) }
	spec := object{"endpoint": node}
	for _, extra := range []string{"tcp://other.example:21010", "tcp://[::1]:21010", "tcp://0.0.0.0:21010",
		"tcp://192.0.2.5:21010", "tcp://198.51.100.123:21010", "tcp://203.0.113.10:21010",
		"tcp://169.254.1.1:21010", "tcp://224.0.1.1:21010", "tcp://240.0.0.1:21010"} {
		set("tcp://"+node, extra)
		f.call(400, "POST", codePath, f.admin, spec)
		f.call(400, "POST", profilePath, f.admin, spec)
	}
	set("tcp://" + node)
	profile := f.call(200, "POST", profilePath, f.admin, spec)
	if profile["relays"].([]any)[0].(object)["listen"] != "0.0.0.0:21010" {
		t.Fatal("default relay port missing")
	}
	issue := func() string { return f.call(201, "POST", codePath, f.admin, spec)["code"].(string) }
	rejected := func(code string) { f.call(403, "POST", claimPath, "", object{"code": code}) }
	first := issue()
	second := issue()
	rejected(first)
	set("tcp://"+node, "tcp://10.1.1.2:20000")
	set("tcp://" + node)
	rejected(second)
	changed := issue()
	f.call(200, "PATCH", settingsPath, f.admin, object{"device_url": "https://different.test"})
	rejected(changed)
	expired := issue()
	ticket := f.s.tickets[digest(expired)]
	ticket.Expires = time.Now().Add(-time.Second)
	f.s.tickets[digest(expired)] = ticket
	rejected(expired)
	restart := issue()
	f.s.Close()
	f.open()
	rejected(restart)
	for range 19 {
		rejected(token(32))
	}
	f.call(429, "POST", claimPath, "", object{"code": token(32)})
}

func TestLegacyHubDoesNotExposeSetup(t *testing.T) {
	f := setup(t)
	for _, path := range []string{claimPath, profilePath, codePath} {
		if request(f.apiFor(path), "POST", path, f.admin, "", nil).Code != 404 {
			t.Fatal("standalone endpoint enabled on legacy hub")
		}
	}
	f.call(400, "PATCH", settingsPath, f.admin, object{"device_url": "https://server.test"})
}
