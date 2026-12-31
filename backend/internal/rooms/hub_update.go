package rooms

import (
	"bufio"
	"bytes"
	"encoding/json"
	"io"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"time"
)

const hubVersion = "0.11.10"

var updateVersion = regexp.MustCompile("^(?:0\\.11\\.(?:0|[1-9][0-9]{0,2}))$")

type hubUpdateStatus struct {
	CoreVersion    string `json:"core_version,omitempty"`
	CoreAvailable  string `json:"core_available,omitempty"`
	CoreResult     string `json:"core_result,omitempty"`
	Version        string `json:"version"`
	Enabled        bool   `json:"enabled"`
	Channel        string `json:"channel"`
	Result         string `json:"result"`
	Available      string `json:"available,omitempty"`
	CheckedAt      int64  `json:"checked_at,omitempty"`
	PanelAvailable bool   `json:"panel_available"`
}

// Root updater writes a fixed, read-only status file in the parent of the
// daemon-owned data directory. It contains no URL, command or credential.
func (s *Service) hubUpdate() hubUpdateStatus {
	fallback := hubUpdateStatus{Version: hubVersion, Channel: "stable", Result: "disabled", PanelAvailable: s.panelAvailable()}
	path := filepath.Join(filepath.Dir(s.opt.Dir), "hub-update-status.json")
	info, err := os.Lstat(path)
	if err != nil || !info.Mode().IsRegular() || info.Size() > 4096 {
		return fallback
	}
	f, err := os.Open(path)
	if err != nil {
		return fallback
	}
	defer f.Close()
	dec := json.NewDecoder(io.LimitReader(f, 4097))
	dec.DisallowUnknownFields()
	var state hubUpdateStatus
	if dec.Decode(&state) != nil || dec.Decode(new(any)) != io.EOF {
		return fallback
	}
	if !updateVersion.MatchString(state.Version) || state.Channel != "stable" && state.Channel != "preview" {
		return fallback
	}
	switch state.Result {
	case "enabled", "disabled", "up_to_date", "available", "updated", "failed", "checking", "updating", "configuring":
	default:
		return fallback
	}
	if state.Available != "" && !updateVersion.MatchString(state.Available) {
		return fallback
	}
	if state.CoreVersion != "" && !coreVersion.MatchString(state.CoreVersion) ||
		state.CoreAvailable != "" && !coreVersion.MatchString(state.CoreAvailable) {
		return fallback
	}
	switch state.CoreResult {
	case "", "up_to_date", "available", "updated", "failed", "checking":
	default:
		return fallback
	}
	state.Version = hubVersion
	state.PanelAvailable = s.panelAvailable()
	if state.Available == state.Version {
		state.Available = ""
	}
	return state
}

type hubUpdateRequest struct {
	Action  string `json:"action"`
	Channel string `json:"channel"`
}

func (r hubUpdateRequest) valid() bool {
	if r.Channel != "stable" && r.Channel != "preview" {
		return false
	}
	switch r.Action {
	case "check", "apply", "enable", "disable":
		return true
	}
	return false
}

func (s *Service) panelAvailable() bool {
	return s.opt.Quick && s.hubUpdateAvailable != nil && s.hubUpdateAvailable()
}

func (s *Service) requestHubUpdate(w http.ResponseWriter, r *http.Request) error {
	// A device administrator does not own the deployment. Initial-password
	// sessions are already blocked by admin(), and the owner is checked again
	// here. Only four enums cross the local service boundary.
	grant, ok := s.getAdminSession(digest(bearer(r)))
	if !ok {
		return unauthorized
	}
	if grant.DeviceID != "" || grant.Restricted || !s.opt.Quick {
		return forbidden
	}
	if err := s.limit("hub-update:"+s.ipOf(r), 8); err != nil {
		return err
	}
	r.Body = http.MaxBytesReader(w, r.Body, 512)
	var input hubUpdateRequest
	if err := parse(w, r, &input, true); err != nil {
		return err
	}
	if !input.valid() {
		return bad("invalid_hub_update_request")
	}
	latest, ok := s.getAdminSession(digest(bearer(r)))
	if !ok || latest != grant {
		return unauthorized
	}
	if !s.panelAvailable() || s.hubUpdateCall == nil {
		return &problem{503, "hub_update_unavailable"}
	}
	if err := s.hubUpdateCall(input); err != nil {
		return err
	}
	return write(w, 202, object{"accepted": true})
}

const hubUpdateSocket = "/run/et-orbit-update-panel.sock"

func localHubUpdateAvailable() bool {
	info, err := os.Lstat(hubUpdateSocket)
	return err == nil && info.Mode()&os.ModeSocket != 0
}

func localHubUpdate(input hubUpdateRequest) error {
	if !input.valid() {
		return bad("invalid_hub_update_request")
	}
	if !localHubUpdateAvailable() {
		return &problem{503, "hub_update_unavailable"}
	}
	conn, err := net.DialTimeout("unix", hubUpdateSocket, 2*time.Second)
	if err != nil {
		return &problem{503, "hub_update_unavailable"}
	}
	defer conn.Close()
	if err = conn.SetDeadline(time.Now().Add(7 * time.Second)); err != nil {
		return &problem{503, "hub_update_unavailable"}
	}
	data, err := json.Marshal(input)
	if err != nil {
		return bad("invalid_hub_update_request")
	}
	if _, err = conn.Write(data); err != nil {
		return &problem{503, "hub_update_unavailable"}
	}
	unix, ok := conn.(*net.UnixConn)
	if !ok || unix.CloseWrite() != nil {
		return &problem{503, "hub_update_unavailable"}
	}
	line, err := bufio.NewReader(io.LimitReader(conn, 513)).ReadBytes(10)
	if err != nil || len(line) > 512 {
		return &problem{503, "hub_update_unavailable"}
	}
	var reply struct {
		Accepted bool   `json:"accepted"`
		Error    string `json:"error"`
	}
	dec := json.NewDecoder(bytes.NewReader(line))
	dec.DisallowUnknownFields()
	if dec.Decode(&reply) != nil || dec.Decode(new(any)) != io.EOF {
		return &problem{503, "hub_update_unavailable"}
	}
	if reply.Accepted && reply.Error == "" {
		return nil
	}
	if reply.Error == "busy" {
		return &problem{409, "hub_update_busy"}
	}
	return &problem{503, "hub_update_unavailable"}
}
