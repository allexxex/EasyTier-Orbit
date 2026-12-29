package rooms

import (
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"strings"
	"time"

	"golang.org/x/crypto/bcrypt"
)

type handler func(http.ResponseWriter, *http.Request) error

func write(w http.ResponseWriter, code int, value any) error {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(value)
	return nil
}
func respond(h handler) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "no-store")
		w.Header().Set("X-Content-Type-Options", "nosniff")
		if err := h(w, r); err != nil {
			p := &problem{500, "internal_error"}
			if !errors.As(err, &p) {
				p = &problem{500, "internal_error"}
			}
			write(w, p.code, map[string]string{"error": p.msg})
		}
	}
}
func parse(w http.ResponseWriter, r *http.Request, dst any, strict bool) error {
	d := json.NewDecoder(http.MaxBytesReader(w, r.Body, 128<<10))
	if strict {
		d.DisallowUnknownFields()
	}
	if d.Decode(dst) != nil || d.Decode(new(any)) != io.EOF {
		return bad("invalid_json")
	}
	return nil
}
func bearer(r *http.Request) string {
	prefix, value, ok := strings.Cut(r.Header.Get("Authorization"), " ")
	if !ok || prefix != "Bearer" || len(value) < 32 || len(value) > 128 {
		return ""
	}
	return value
}

type window struct {
	count int
	reset time.Time
}

func (s *Service) limit(key string, max int) error {
	s.authMu.Lock()
	defer s.authMu.Unlock()
	now := time.Now()
	if len(s.limits) > 2048 {
		for k, w := range s.limits {
			if !now.Before(w.reset) {
				delete(s.limits, k)
			}
		}
		if len(s.limits) > 2048 {
			return &problem{429, "rate_limited"}
		}
	}
	w := s.limits[key]
	if !now.Before(w.reset) {
		w = window{reset: now.Add(time.Minute)}
	}
	w.count++
	s.limits[key] = w
	if w.count > max {
		return &problem{429, "rate_limited"}
	}
	return nil
}

// Only opt in behind a loopback reverse proxy that overwrites X-Real-IP.
// A forwarded chain or malformed address never becomes a rate-limit key.
func (s *Service) ipOf(r *http.Request) string {
	host, _, _ := net.SplitHostPort(r.RemoteAddr)
	if s.opt.TrustProxyIP && net.ParseIP(host).IsLoopback() && len(r.Header.Values("X-Real-IP")) == 1 {
		if ip := net.ParseIP(r.Header.Get("X-Real-IP")); ip != nil {
			return ip.String()
		}
	}
	return host
}
func (s *Service) login(w http.ResponseWriter, r *http.Request) error {
	if err := s.limit("login:"+s.ipOf(r), 8); err != nil {
		return err
	}
	var input struct {
		Password string `json:"password"`
	}
	if err := parse(w, r, &input, true); err != nil {
		return err
	}
	checked := s.adminHash()
	if len(input.Password) > 72 || bcrypt.CompareHashAndPassword([]byte(checked), []byte(input.Password)) != nil {
		return unauthorized
	}
	secret := token(32)
	until := time.Now().Add(8 * time.Hour)
	if !s.commitLogin(checked, digest(secret), until) {
		return unauthorized
	}
	return write(w, 200, map[string]any{"token": secret, "expires_at": until.UTC()})
}

func (s *Service) commitLogin(checked, session string, until time.Time) bool {
	s.mu.RLock()
	defer s.mu.RUnlock()
	if s.opt.Quick && s.st.Settings[defaultsKey].AdminHash != checked {
		return false
	}
	s.authMu.Lock()
	defer s.authMu.Unlock()
	for k, v := range s.sessions {
		if v.Before(time.Now()) {
			delete(s.sessions, k)
		}
	}
	s.sessions[session] = until
	return true
}

func (s *Service) sessionActive(session string) bool {
	s.authMu.Lock()
	defer s.authMu.Unlock()
	return time.Now().Before(s.sessions[session])
}
func (s *Service) admin(h handler) http.HandlerFunc {
	return respond(func(w http.ResponseWriter, r *http.Request) error {
		if !s.sessionActive(digest(bearer(r))) {
			return unauthorized
		}
		return h(w, r)
	})
}
func (s *Service) authenticate(r *http.Request) (device, error) {
	t := bearer(r)
	if t == "" {
		return device{}, unauthorized
	}
	hash := digest(t)
	for _, d := range s.snapshot().Devices {
		if matches(hash, d.AccessHash) {
			if d.Blocked {
				return device{}, forbidden
			}
			return d, nil
		}
	}
	return device{}, unauthorized
}

func (s *Service) apiMux(service string) *http.ServeMux {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", respond(func(w http.ResponseWriter, r *http.Request) error {
		result := object{"status": "ok", "service": service}
		if service == "device" {
			result["registration_password_required"] = s.snapshot().registrationHash() != ""
		}
		return write(w, 200, result)
	}))
	return mux
}

// DeviceAPI exposes only the routes used by a managed device.
func (s *Service) DeviceAPI() http.Handler {
	mux := s.apiMux("device")
	if s.opt.Quick {
		mux.HandleFunc("POST /api/relay/claim", respond(s.redeemRelay))
	}
	mux.HandleFunc("GET /invite", respond(invite))
	mux.HandleFunc("POST /api/register", respond(s.register))
	mux.HandleFunc("GET /api/my-rooms", respond(s.myRooms))
	mux.HandleFunc("PUT /api/my-rooms/{rid}", respond(s.toggle))
	mux.HandleFunc("POST /api/join", respond(s.join))
	return mux
}

// AdminAPI is mounted alongside the management UI on a separate listener.
func (s *Service) AdminAPI() http.Handler {
	mux := s.apiMux("admin")
	if s.opt.Quick {
		mux.HandleFunc("POST /api/admin/password", s.admin(s.changeAdminPassword))
		mux.HandleFunc("POST /api/admin/relay-profile", s.admin(s.exportRelay))
		mux.HandleFunc("POST /api/admin/relay-code", s.admin(s.issueRelayCode))
		s.certificateAPI(mux)
	}
	mux.HandleFunc("POST /api/admin/login", respond(s.login))
	mux.HandleFunc("POST /api/admin/logout", s.admin(func(w http.ResponseWriter, r *http.Request) error {
		s.authMu.Lock()
		delete(s.sessions, digest(bearer(r)))
		s.authMu.Unlock()
		w.WriteHeader(204)
		return nil
	}))
	mux.HandleFunc("GET /api/admin/devices", s.admin(s.devices))
	mux.HandleFunc("PATCH /api/admin/devices/{did}", s.admin(s.patchDevice))
	mux.HandleFunc("GET /api/admin/rooms", s.admin(s.rooms))
	mux.HandleFunc("POST /api/admin/rooms", s.admin(s.editRoom))
	mux.HandleFunc("GET /api/admin/rooms/{rid}", s.admin(s.detail))
	mux.HandleFunc("PATCH /api/admin/rooms/{rid}", s.admin(s.editRoom))
	mux.HandleFunc("DELETE /api/admin/rooms/{rid}", s.admin(s.deleteRoom))
	mux.HandleFunc("PUT /api/admin/rooms/{rid}/members/{did}", s.admin(s.editMember))
	mux.HandleFunc("DELETE /api/admin/rooms/{rid}/members/{did}", s.admin(s.editMember))
	mux.HandleFunc("GET /api/admin/relay-networks", s.admin(s.relayNames))
	mux.HandleFunc("GET /api/admin/settings", s.admin(s.settings))
	mux.HandleFunc("PATCH /api/admin/settings", s.admin(s.settings))
	mux.HandleFunc("GET /api/admin/audit", s.admin(func(w http.ResponseWriter, r *http.Request) error {
		list, err := s.audit(r.Context())
		if err != nil {
			return err
		}
		return write(w, 200, list)
	}))
	return mux
}

type object = map[string]any
