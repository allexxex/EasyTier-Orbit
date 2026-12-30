package main

import (
	"context"
	"encoding/base64"
	"errors"
	"net"
	"net/http"
	"net/http/httputil"
	"net/netip"
	"path"
	"strings"
	"time"
)

func token(values []string, name string) bool {
	for _, line := range values {
		for word := range strings.SplitSeq(line, ",") {
			if strings.EqualFold(strings.TrimSpace(word), name) {
				return true
			}
		}
	}
	return false
}

func websocket(r *http.Request) bool {
	key, err := base64.StdEncoding.DecodeString(r.Header.Get("Sec-WebSocket-Key"))
	return r.Method == http.MethodGet && r.ProtoMajor == 1 && r.ProtoMinor == 1 &&
		r.ContentLength == 0 && len(r.TransferEncoding) == 0 &&
		token(r.Header.Values("Connection"), "upgrade") &&
		len(r.Header.Values("Upgrade")) == 1 && strings.EqualFold(r.Header.Get("Upgrade"), "websocket") &&
		len(r.Header.Values("Sec-WebSocket-Version")) == 1 && r.Header.Get("Sec-WebSocket-Version") == "13" &&
		len(r.Header.Values("Sec-WebSocket-Key")) == 1 && err == nil && len(key) == 16
}

func allowedHTTP(r *http.Request, admin bool) bool {
	p := r.URL.Path
	if p != path.Clean(p) || strings.Contains(p, "\\") || p != r.URL.EscapedPath() {
		return false
	}
	get := r.Method == http.MethodGet || r.Method == http.MethodHead
	if p == "/healthz" {
		return get
	}
	if admin {
		return (get && (p == "/" || strings.HasPrefix(p, "/assets/"))) || strings.HasPrefix(p, "/api/admin/")
	}
	if p == "/api/network-guard" {
		return (r.Method == http.MethodGet || r.Method == http.MethodPut) && r.URL.RawQuery == "" && !r.URL.ForceQuery
	}
	if p == "/api/relay/heartbeat" {
		return r.Method == http.MethodPost && r.URL.RawQuery == "" && !r.URL.ForceQuery &&
			len(r.Header.Values("Authorization")) == 1
	}
	switch r.Method {
	case http.MethodGet, http.MethodHead:
		// Invitation codes live in the browser fragment. Never forward a
		// query containing a room number, password or other credentials.
		return p == "/api/my-rooms" || (p == "/invite" && r.URL.RawQuery == "" && !r.URL.ForceQuery)
	case http.MethodPost:
		return p == "/api/register" || p == "/api/join" || p == "/api/relay/claim"
	case http.MethodPut:
		id, ok := strings.CutPrefix(p, "/api/my-rooms/")
		return ok && !strings.Contains(id, "/")
	}
	return false
}

func (ep endpoint) handler() http.Handler {
	api := proxy(ep.target, "")
	var ws http.Handler
	if ep.socket != "" {
		ws = proxy("localhost", ep.socket)
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.IsAbs() || !strings.HasPrefix(r.RequestURI, "/") || r.Method == http.MethodConnect || len(r.Trailer) != 0 {
			http.Error(w, "bad request", http.StatusBadRequest)
			return
		}
		// Route by actual protocol, never by a guessed token path. In
		// particular, malformed Upgrade requests must not enter the REST API.
		if r.Header.Values("Upgrade") != nil || token(r.Header.Values("Connection"), "upgrade") ||
			r.Header.Values("Sec-WebSocket-Key") != nil || r.Header.Values("Sec-WebSocket-Version") != nil {
			if ws == nil || !websocket(r) {
				http.Error(w, "bad upgrade", http.StatusBadRequest)
				return
			}
			ws.ServeHTTP(w, r)
			return
		}
		if !allowedHTTP(r, ws == nil) {
			http.NotFound(w, r)
			return
		}
		api.ServeHTTP(w, r)
	})
}

func proxy(target, socket string) http.Handler {
	// Neither a user-controlled Host nor the machine's proxy environment
	// participates in choosing the destination.
	dialer := &net.Dialer{Timeout: 4 * time.Second}
	network, address := "tcp", target
	if socket != "" {
		network, address = "unix", socket
	}
	return &httputil.ReverseProxy{
		ErrorLog: quiet,
		Transport: &http.Transport{
			DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
				return dialer.DialContext(ctx, network, address)
			},
			DisableCompression: true, IdleConnTimeout: 30 * time.Second,
			ResponseHeaderTimeout: 18 * time.Second, MaxResponseHeaderBytes: 32 << 10,
		},
		Rewrite: func(p *httputil.ProxyRequest) {
			p.Out.URL.Scheme, p.Out.URL.Host, p.Out.Host = "http", target, target
			// Build new headers, so no forwarded address chain, internal
			// authentication, cookies or method override can pass through.
			h := make(http.Header)
			if remote, err := netip.ParseAddrPort(p.In.RemoteAddr); err == nil {
				h.Set("X-Real-IP", remote.Addr().Unmap().String())
			}
			if socket == "" {
				// Never use forwarded headers for discovery. Only the device
				// registration path needs the public authority used for this request.
				if p.In.URL.Path == "/api/register" {
					h.Set("X-Orbit-Device-Host", p.In.Host)
				}
				for _, name := range []string{"Accept", "Content-Type", "Authorization", "If-Modified-Since", "If-None-Match"} {
					if v := p.Out.Header.Get(name); v != "" {
						h.Set(name, v)
					}
				}
			} else {
				p.Out.URL.RawQuery = p.In.URL.RawQuery
				h.Set("Connection", "Upgrade")
				h.Set("Upgrade", "websocket")
				for _, name := range []string{"Sec-WebSocket-Key", "Sec-WebSocket-Version", "Sec-WebSocket-Protocol", "Sec-WebSocket-Extensions"} {
					for _, value := range p.In.Header.Values(name) {
						h.Add(name, value)
					}
				}
			}
			p.Out.Trailer = nil
			p.Out.Header = h
		},
		ModifyResponse: func(res *http.Response) error {
			if (res.StatusCode == http.StatusSwitchingProtocols) != (socket != "") {
				return errors.New("unexpected upstream protocol")
			}
			return nil
		},
		ErrorHandler: func(w http.ResponseWriter, _ *http.Request, _ error) {
			http.Error(w, "upstream unavailable", http.StatusBadGateway)
		},
	}
}
