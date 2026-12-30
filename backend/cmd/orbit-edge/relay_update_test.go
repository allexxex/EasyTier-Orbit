package main

import (
	"net/http/httptest"
	"testing"
)

func TestRelayHeartbeatOnlyOnDevicePortWithNoQuery(t *testing.T) {
	for _, path := range []string{"/api/relay/heartbeat", "/api/relay/heartbeat?token=x", "/api/relay/heartbeat?", "/api/relay/%68eartbeat", "/api/relay/heartbeat/"} {
		for _, method := range []string{"POST", "GET", "PUT", "HEAD", "DELETE"} {
			r := httptest.NewRequest(method, path, nil)
			if allowedHTTP(r, false) {
				t.Fatal("heartbeat without credentials")
			}
			r.Header.Set("Authorization", "Bearer fixture")
			if allowedHTTP(r, true) || allowedHTTP(r, false) != (path == "/api/relay/heartbeat" && method == "POST") {
				t.Fatal("heartbeat route filter", method, path)
			}
			r.Header.Add("Authorization", "Bearer other")
			if allowedHTTP(r, false) {
				t.Fatal("ambiguous heartbeat credential")
			}
		}
	}
}
