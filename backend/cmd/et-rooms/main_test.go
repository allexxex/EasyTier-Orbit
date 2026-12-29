package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"etrooms/internal/rooms"
)

func TestListen(t *testing.T) {
	if _, err := listen("0.0.0.0:0"); err == nil {
		t.Fatal("accepted non-loopback")
	}
	ln, err := listen("127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	ln.Close()
}

func TestListenerSeparation(t *testing.T) {
	t.Setenv("ROOMS_ADDR", "")
	t.Setenv("ROOMS_DEVICE_ADDR", "")
	t.Setenv("ROOMS_HOOK_ADDR", "")
	byAddr := make(map[string]http.Handler)
	for _, p := range endpoints(&rooms.Service{}, nil) {
		byAddr[p.server.Addr] = p.server.Handler
	}
	admin, device, hook := byAddr["127.0.0.1:17980"], byAddr["127.0.0.1:17982"], byAddr["127.0.0.1:17981"]
	if len(byAddr) != 3 || admin == nil || device == nil || hook == nil {
		t.Fatal("expected three distinct local listeners")
	}
	probe := func(h http.Handler, method, path string, want int) *httptest.ResponseRecorder {
		t.Helper()
		w := httptest.NewRecorder()
		h.ServeHTTP(w, httptest.NewRequest(method, path, nil))
		if w.Code != want {
			t.Fatalf("%s %s got %d, want %d", method, path, w.Code, want)
		}
		return w
	}
	if !strings.HasPrefix(probe(admin, "GET", "/", 200).Header().Get("Content-Type"), "text/html") {
		t.Fatal("admin listener lacks its UI")
	}
	for service, handler := range map[string]http.Handler{"admin": admin, "device": device} {
		w := probe(handler, "GET", "/healthz", 200)
		var v map[string]any
		if json.Unmarshal(w.Body.Bytes(), &v) != nil || v["service"] != service || v["status"] != "ok" || w.Header().Get("Cache-Control") != "no-store" {
			t.Fatalf("wrong %s service identity", service)
		}
		if service == "admin" && len(v) != 2 || service == "device" && (len(v) != 3 || v["registration_password_required"] != false) {
			t.Fatalf("unexpected %s health fields", service)
		}
		probe(handler, "POST", "/validate-token", 404)
		probe(handler, "POST", "/lab/stop", 404)
		probe(handler, "GET", "/api/nonexistent", 404)
	}
	probe(hook, "GET", "/", 403)
	probe(device, "GET", "/", 404)
	probe(device, "GET", "/index.html", 404)
	probe(device, "GET", "/api/register", 405)
	probe(admin, "GET", "/api/admin/login", 405)
	for _, r := range [][2]string{
		{"POST", "/api/admin/login"}, {"POST", "/api/admin/logout"}, {"GET", "/api/admin/rooms"},
		{"PATCH", "/api/admin/settings"}, {"GET", "/api/admin/settings"}, {"GET", "/api/admin/devices"},
		{"GET", "/api/admin/audit"}, {"PUT", "/api/admin/rooms/r/members/d"},
	} {
		probe(device, r[0], r[1], 404)
	}
	for _, r := range [][2]string{
		{"POST", "/api/register"}, {"POST", "/api/join"}, {"GET", "/api/my-rooms"}, {"PUT", "/api/my-rooms/r"},
	} {
		probe(admin, r[0], r[1], 404)
	}
	t.Setenv("ROOMS_DEVICE_ADDR", "127.0.0.1:21473")
	for _, p := range endpoints(&rooms.Service{}, nil) {
		if p.name == "device" && p.server.Addr != "127.0.0.1:21473" {
			t.Fatal("device override ignored")
		}
	}
}

func TestRefuseInvalidSetup(t *testing.T) {
	for _, tc := range []struct{ k, v, expected string }{
		{"LAB", "maybe", "invalid ROOMS_LAB"},
		{"QUICK", "true", "invalid ROOMS_QUICK"},
		{"QUICK", "invalid", "invalid ROOMS_QUICK"},
		{"TTL", "10days", "invalid ROOMS_TTL"},
		{"RELAY_TRANSPORT", "udp", "invalid ROOMS_RELAY_TRANSPORT"},
		{"RELAY_TRANSPORT", "", "invalid ROOMS_RELAY_TRANSPORT"},
		{"ADMIN_PASSWORD", "short", "set distinct"},
		{"HOOK_KEY", strings.Repeat("b", 48), "set distinct"},
		{"CONFIG_SERVER", "udp://127.0.0.1:20000/embedded-secret", "base URL"},
		{"CONFIG_SERVER", "udp://192.0.2.1:20000", "loopback"},
		{"PEERS", "tcp://192.0.2.1:12345", "lab peers"},
		{"LAB", "false", "wss://"},
		{"WEB_URL", "http://192.0.2.1:12345", "only loopback"},
		{"TRUST_PROXY_IP", "xyz", "invalid ROOMS_TRUST_PROXY_IP"},
	} {
		t.Run(tc.k, func(t *testing.T) {
			for k, v := range map[string]string{
				"LAB": "true", "ADMIN_PASSWORD": strings.Repeat("a", 36), "HOOK_KEY": strings.Repeat("x", 48), "WEB_TOKEN": strings.Repeat("b", 48),
				"TTL": "24h", "CONFIG_SERVER": "udp://127.0.0.1:20900", "PEERS": "tcp://127.0.0.1:20901",
				"TRUST_PROXY_IP": "false", "DIR": t.TempDir(), "WEB_URL": "http://127.0.0.1:20902", "CORE": "missing-test-file",
				"RELAY_TRANSPORT": "dual", "QUICK": "false",
			} {
				t.Setenv("ROOMS_"+k, v)
			}
			t.Setenv("ROOMS_"+tc.k, tc.v)
			if err := run(); err == nil || !strings.Contains(err.Error(), tc.expected) || strings.Contains(err.Error(), "embedded-secret") {
				t.Fatalf("wrong validation of %s", tc.k)
			}
		})
	}
}
