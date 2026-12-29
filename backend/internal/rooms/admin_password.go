package rooms

import (
	"net/http"
	"strings"
	"time"

	"golang.org/x/crypto/bcrypt"
)

func (s *Service) adminHash() string {
	if !s.opt.Quick {
		return s.legacyPasswordHash
	}
	return s.snapshot().Settings[defaultsKey].AdminHash
}

func (s *Service) changeAdminPassword(w http.ResponseWriter, r *http.Request) error {
	if grant, ok := s.getAdminSession(digest(bearer(r))); !ok || grant.DeviceID != "" {
		return forbidden
	}
	if err := s.limit("admin-password:"+s.ipOf(r), 8); err != nil {
		return err
	}
	var input struct {
		Current string `json:"current_password"`
		New     string `json:"new_password"`
	}
	if err := parse(w, r, &input, true); err != nil {
		return err
	}
	if len(input.New) < 12 || len(input.New) > 72 || strings.TrimSpace(input.New) == "" {
		return bad("invalid_admin_password")
	}
	checked := s.adminHash()
	if len(input.Current) > 72 || bcrypt.CompareHashAndPassword([]byte(checked), []byte(input.Current)) != nil {
		return &problem{http.StatusForbidden, "wrong_current_password"}
	}
	if input.Current == input.New {
		return bad("invalid_admin_password")
	}
	updated, err := bcrypt.GenerateFromPassword([]byte(input.New), bcrypt.DefaultCost)
	if err != nil {
		return err
	}
	if err := s.rotateAdminPassword(checked, string(updated), digest(bearer(r))); err != nil {
		return err
	}
	w.WriteHeader(http.StatusNoContent)
	return nil
}

// Check the authorizing session and password again after bcrypt. All
// operations that take both locks use mu before authMu. A successful change
// invalidates pending grants and sessions before any new login can commit.
func (s *Service) rotateAdminPassword(checked, updated, session string) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.authMu.Lock()
	defer s.authMu.Unlock()
	cfg := s.st.Settings[defaultsKey]
	if !time.Now().Before(s.sessions[session].Until) || s.sessions[session].DeviceID != "" || checked != cfg.AdminHash {
		return unauthorized
	}
	next := s.st.clone()
	cfg.AdminHash = updated
	next.Settings[defaultsKey] = cfg
	if err := s.persist(next, []event{{"admin", "admin.password", "global"}}); err != nil {
		return err
	}
	clear(s.sessions)
	clear(s.tickets)
	return nil
}

func (s *Service) changeDeviceAdminPassword(w http.ResponseWriter, r *http.Request) error {
	if err := s.limit("admin-device-password:"+s.ipOf(r), 8); err != nil {
		return err
	}
	var input struct {
		Current string `json:"current_password"`
		New     string `json:"new_password"`
	}
	if err := parse(w, r, &input, true); err != nil {
		return err
	}
	if len(input.New) < 12 || len(input.New) > 72 || strings.TrimSpace(input.New) == "" || input.Current == input.New {
		return bad("invalid_admin_password")
	}
	session := digest(bearer(r))
	g, ok := s.getAdminSession(session)
	if !ok || g.DeviceID == "" {
		return forbidden
	}
	if len(input.Current) > 72 || bcrypt.CompareHashAndPassword([]byte(g.Hash), []byte(input.Current)) != nil {
		return &problem{403, "wrong_current_password"}
	}
	updated, err := bcrypt.GenerateFromPassword([]byte(input.New), bcrypt.DefaultCost)
	if err != nil {
		return err
	}
	err = s.update(func(st state) ([]event, error) {
		latest, valid := s.getAdminSession(session)
		d := st.Devices[g.DeviceID]
		if !valid || latest != g || d.Blocked || !d.Admin || d.AdminHash != g.Hash {
			return nil, unauthorized
		}
		d.AdminHash = string(updated)
		d.MustChangeAdminPassword = false
		st.Devices[g.DeviceID] = d
		return []event{{g.DeviceID, "admin.device_password", g.DeviceID}}, nil
	})
	if err != nil {
		return err
	}
	w.WriteHeader(204)
	return nil
}
