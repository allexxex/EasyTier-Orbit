package main

import (
	"net/http/httptest"
	"testing"
)

func TestInviteRouteIsDeviceOnly(t *testing.T) {
	for _, tc := range []struct {
		method, path string
		allowed      bool
	}{
		{"GET", "/invite", true}, {"HEAD", "/invite", true}, {"GET", "/invite/", false},
		{"GET", "/invite/ABC123", false}, {"GET", "/invite?code=ABC123", false},
		{"GET", "/invite?", false}, {"HEAD", "/inv%69te", false},
		{"POST", "/invite", false}, {"PUT", "/invite", false}, {"OPTIONS", "/invite", false},
	} {
		req := httptest.NewRequest(tc.method, tc.path, nil)
		if allowedHTTP(req, true) || allowedHTTP(req, false) != tc.allowed {
			t.Fatalf("wrong invitation route for %s %s", tc.method, tc.path)
		}
	}
}
