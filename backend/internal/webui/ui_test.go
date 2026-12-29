package webui

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"testing/fstest"
)

func serve(t *testing.T, h http.Handler, method, url string, status int) *httptest.ResponseRecorder {
	t.Helper()
	w := httptest.NewRecorder()
	h.ServeHTTP(w, httptest.NewRequest(method, url, nil))
	if w.Code != status {
		t.Fatalf("%s %s: got status %d, want %d", method, url, w.Code, status)
	}
	return w
}

func TestEmbeddedShellAndAPI(t *testing.T) {
	api := http.NewServeMux()
	api.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(204) })
	api.HandleFunc("POST /api/admin/login", func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(401) })
	h := WithAPI(api)
	res := serve(t, h, "GET", "/", 200)
	if !strings.HasPrefix(res.Header().Get("Content-Type"), "text/html") || res.Body.Len() == 0 ||
		res.Header().Get("Cache-Control") != "no-cache" ||
		!strings.Contains(res.Header().Get("Content-Security-Policy"), "script-src 'self';") ||
		res.Header().Get("X-Content-Type-Options") != "nosniff" {
		t.Fatalf("unexpected console response: %v", res.Header())
	}
	if serve(t, h, "HEAD", "/", 200).Body.Len() > 0 {
		t.Fatal("HEAD must not return a body")
	}
	serve(t, h, "POST", "/", 405)
	serve(t, h, "GET", "/healthz", 204)
	serve(t, h, "POST", "/api/admin/login", 401)
	for _, url := range []string{"/api/unknown", "/lab/stop", "/webhook", "/dist/index.html", "/index.html"} {
		serve(t, h, "GET", url, 404)
	}
}

func TestAssetsAreRegularFilesOnly(t *testing.T) {
	files := fstest.MapFS{
		"dist/index.html":             {Data: []byte("index")},
		"dist/assets/dir/main-abc.js": {Data: []byte("script")},
	}
	h := withFiles(http.NotFoundHandler(), files)
	res := serve(t, h, "GET", "/assets/dir/main-abc.js", 200)
	if res.Body.String() != "script" || !strings.HasPrefix(res.Header().Get("Content-Type"), "text/javascript") ||
		!strings.Contains(res.Header().Get("Cache-Control"), "immutable") {
		t.Fatalf("unexpected asset response: %v", res.Header())
	}
	serve(t, h, "PUT", "/assets/dir/main-abc.js", 405)
	for _, url := range []string{"/assets/", "/assets/dir", "/assets/dir/", "/assets/missing.js", "/assets/../index.html", "/assets/%2e%2e/index.html", "/assets/%5c..%5cindex.html"} {
		serve(t, h, "GET", url, 404)
	}
}
