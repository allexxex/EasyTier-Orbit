package rooms

import (
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"regexp"
)

const hubVersion = "0.11.5"

var updateVersion = regexp.MustCompile("^(?:0\\.11\\.(?:0|[1-9][0-9]{0,2}))$")

type hubUpdateStatus struct {
	Version   string `json:"version"`
	Enabled   bool   `json:"enabled"`
	Channel   string `json:"channel"`
	Result    string `json:"result"`
	Available string `json:"available,omitempty"`
	CheckedAt int64  `json:"checked_at,omitempty"`
}

// Root updater writes a fixed, read-only status file in the parent of the
// daemon-owned data directory. It contains no URL, command or credential.
func (s *Service) hubUpdate() hubUpdateStatus {
	fallback := hubUpdateStatus{Version: hubVersion, Channel: "stable", Result: "disabled"}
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
	case "enabled", "disabled", "up_to_date", "available", "updated", "failed":
	default:
		return fallback
	}
	if state.Available != "" && !updateVersion.MatchString(state.Available) {
		return fallback
	}
	state.Version = hubVersion
	if state.Available == state.Version {
		state.Available = ""
	}
	return state
}
