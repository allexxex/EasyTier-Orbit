package rooms

import (
	"crypto/sha256"
	"encoding/base64"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
)

func TestInvitePageStaticAndPrivate(t *testing.T) {
	mux := (&Service{}).DeviceAPI()
	var page string
	for _, method := range []string{"GET", "HEAD"} {
		req := httptest.NewRequest(method, "/invite", nil)
		req.Host = "untrusted.example.test"
		req.Header.Set("Authorization", "Bearer not-a-real-credential")
		req.Header.Set("X-Forwarded-Host", "injected.example.test")
		rec := httptest.NewRecorder()
		mux.ServeHTTP(rec, req)
		if rec.Code != 200 || rec.Header().Get("Content-Type") != "text/html; charset=utf-8" ||
			rec.Header().Get("Content-Length") != strconv.Itoa(len(inviteDocument)) ||
			rec.Header().Get("Cache-Control") != "no-store" || rec.Header().Get("Referrer-Policy") != "no-referrer" ||
			rec.Header().Get("X-Content-Type-Options") != "nosniff" || rec.Header().Get("X-Frame-Options") != "DENY" ||
			rec.Header().Get("Set-Cookie") != "" {
			t.Fatalf("%s response has unexpected status or headers", method)
		}
		if method == http.MethodHead {
			if rec.Body.Len() != 0 {
				t.Fatal("HEAD returned content")
			}
			continue
		}
		page = rec.Body.String()
		if page != inviteDocument || !strings.Contains(page, "复制邀请链接") || !strings.Contains(page, "邀请链接无效") {
			t.Fatal("missing the static invitation document")
		}
		for _, token := range []string{"example.test", "not-a-real-credential", "innerHTML", "document.cookie", "localStorage", "fetch(", "XMLHttpRequest", "WebSocket", "https://", "http://", "/api/"} {
			if strings.Contains(page, token) {
				t.Fatalf("invitation page contains unexpected %q", token)
			}
		}
		policy := rec.Header().Get("Content-Security-Policy")
		for _, part := range []string{"default-src 'none'", "connect-src 'none'", "frame-ancestors 'none'", "base-uri 'none'", "form-action 'none'"} {
			if !strings.Contains(policy, part) {
				t.Fatalf("missing policy %q", part)
			}
		}
		if strings.Contains(policy, "unsafe-") {
			t.Fatal("unsafe inline content allowed")
		}
		for _, tag := range []string{"script", "style"} {
			_, rest, found := strings.Cut(page, "<"+tag+">")
			value, _, closed := strings.Cut(rest, "</"+tag+">")
			sum := sha256.Sum256([]byte(value))
			if !found || !closed || !strings.Contains(policy, tag+"-src 'sha256-"+base64.StdEncoding.EncodeToString(sum[:])+"'") {
				t.Fatalf("incorrect CSP hash for %s", tag)
			}
		}
	}
}

func TestInviteRejectsAliasesAndAdminListener(t *testing.T) {
	s := &Service{}
	device, admin := s.DeviceAPI(), s.AdminAPI()
	for _, tc := range []struct {
		h            http.Handler
		method, path string
	}{
		{admin, "GET", "/invite"}, {admin, "HEAD", "/invite"}, {device, "POST", "/invite"},
		{device, "GET", "/invite/"}, {device, "GET", "/inv%69te"}, {device, "GET", "/invite?"},
		{device, "GET", "/invite?code=ABC123"}, {device, "GET", "/invite/ABC123"},
	} {
		rec := httptest.NewRecorder()
		tc.h.ServeHTTP(rec, httptest.NewRequest(tc.method, tc.path, nil))
		if rec.Code != 404 && rec.Code != 405 {
			t.Fatalf("exposed %s %s", tc.method, tc.path)
		}
		if strings.Contains(rec.Body.String(), "ABC123") {
			t.Fatal("query reflected")
		}
	}
}
