package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"testing"
)

func TestNetworkGuardDeviceOnlyExactRoute(t *testing.T) {
	for _, tc := range []struct {
		method, path string
		allow        bool
	}{
		{"GET", "/api/network-guard", true}, {"PUT", "/api/network-guard", true},
		{"HEAD", "/api/network-guard", false}, {"POST", "/api/network-guard", false},
		{"PATCH", "/api/network-guard", false}, {"DELETE", "/api/network-guard", false},
		{"GET", "/api/network-guard/", false}, {"PUT", "/api/network-guard/id", false},
		{"GET", "/api/network-guard?", false}, {"PUT", "/api/network-guard?token=bad", false},
		{"GET", "/api/network%2dguard", false}, {"PUT", "/api//network-guard", false},
	} {
		r := httptest.NewRequest(tc.method, tc.path, nil)
		if allowedHTTP(r, true) || allowedHTTP(r, false) != tc.allow {
			t.Fatalf("unexpected guard route %s %s", tc.method, tc.path)
		}
	}
}

func TestNetworkGuardProxyForwardsDecisionAndBearerOnly(t *testing.T) {
	const path = "/api/network-guard"
	const body = `{"rooms":[{"instance_id":"fixture","virtual_ip":"10.1.2.3","allowed":false}]}`
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		payload, err := io.ReadAll(r.Body)
		if err != nil || r.RequestURI != path || r.Header.Get("Authorization") != "Bearer scoped-fixture" ||
			r.Header.Get("X-Internal-Auth") != "" || r.Header.Get("X-HTTP-Method-Override") != "" || r.Header.Get("Cookie") != "" {
			t.Error("guard headers or target changed")
		}
		switch r.Method {
		case "GET":
			if len(payload) != 0 {
				t.Error("unexpected GET body")
			}
		case "PUT":
			if string(payload) != body || r.Header.Get("Content-Type") != "application/json" {
				t.Error("guard decision altered in transit")
			}
		default:
			t.Error("unexpected guard method")
		}
		w.Header().Set("Cache-Control", "no-store")
		w.WriteHeader(200)
	}))
	defer upstream.Close()
	device := endpoint{target: upstream.Listener.Addr().String(), socket: filepath.Join(t.TempDir(), "unused.sock")}.handler()
	for _, method := range []string{"GET", "PUT"} {
		var input io.Reader
		if method == "PUT" {
			input = strings.NewReader(body)
		}
		r := httptest.NewRequest(method, path, input)
		r.Header.Set("Authorization", "Bearer scoped-fixture")
		r.Header.Set("Content-Type", "application/json")
		r.Header.Set("X-Internal-Auth", "discard")
		r.Header.Set("X-HTTP-Method-Override", "POST")
		r.Header.Set("Cookie", "discard")
		w := httptest.NewRecorder()
		device.ServeHTTP(w, r)
		if w.Code != 200 || w.Header().Get("Cache-Control") != "no-store" {
			t.Fatal("guard request was not proxied with caching disabled")
		}
	}
}
