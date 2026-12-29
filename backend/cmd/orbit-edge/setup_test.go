package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestMappedAuthorityAndClaimBoundary(t *testing.T) {
	received := make(chan http.Header, 2)
	api := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		received <- r.Header
		w.WriteHeader(http.StatusNoContent)
	}))
	defer api.Close()
	addr := strings.TrimPrefix(api.URL, "http://")
	device := httptest.NewServer(endpoint{target: addr, socket: filepath.Join(t.TempDir(), "test")}.handler())
	defer device.Close()
	admin := httptest.NewServer(endpoint{target: addr}.handler())
	defer admin.Close()
	for _, tc := range []struct {
		base, path string
		want       int
	}{
		{admin.URL, "/api/relay/claim", 404}, {device.URL, "/api/admin/tls", 404},
		{device.URL, "/api/relay/claim", 204}, {device.URL, "/api/register", 204},
	} {
		req, _ := http.NewRequest("POST", tc.base+tc.path, strings.NewReader("{}"))
		req.Host = "rooms.example.org:36211"
		req.Header.Set("X-Orbit-Device-Host", "spoof.invalid")
		req.Header.Set("X-Forwarded-Host", "spoof.invalid")
		res, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		io.Copy(io.Discard, res.Body)
		res.Body.Close()
		if res.StatusCode != tc.want {
			t.Fatal(tc.path, res.StatusCode)
		}
		if tc.want == 204 {
			h := <-received
			want := ""
			if tc.path == "/api/register" {
				want = req.Host
			}
			if h.Get("X-Orbit-Device-Host") != want || h.Get("X-Forwarded-Host") != "" {
				t.Fatal("unexpected authority forwarded")
			}
		}
	}
}

func TestPanelTLSRefreshKeepsLastValidPair(t *testing.T) {
	c, _ := temporaryTLS(t)
	old := c.current.Load()
	path := filepath.Join(t.TempDir(), "combined.pem")
	if info, err := c.refresh(path, nil); err != nil || info != nil {
		t.Fatal("missing override did not use bootstrap")
	}
	next, _ := temporaryTLS(t)
	cert, err := os.ReadFile(next.certFile)
	if err != nil {
		t.Fatal(err)
	}
	key, err := os.ReadFile(next.keyFile)
	if err != nil {
		t.Fatal(err)
	}
	if err = os.WriteFile(path, append(cert, key...), 0600); err != nil {
		t.Fatal(err)
	}
	info, err := c.refresh(path, nil)
	if err != nil || info == nil || c.current.Load() == old {
		t.Fatal("no certificate update")
	}
	current := c.current.Load()
	if err = os.WriteFile(path, cert, 0600); err != nil {
		t.Fatal(err)
	}
	if _, err = c.refresh(path, nil); err == nil || c.current.Load() != current {
		t.Fatal("damaged rotation replaced live certificate")
	}
}
