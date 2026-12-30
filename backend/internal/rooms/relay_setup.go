package rooms

import (
	"encoding/hex"
	"encoding/json"
	"errors"
	"net/http"
	"net/netip"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"time"
)

// Matches deploy/layout.py. The backbone secret stays in a systemd
// credential and in dedicated profile responses, never in room settings.
type relayMesh struct {
	Name     string   `json:"name"`
	Secret   string   `json:"secret"`
	Networks []string `json:"networks"`
}

func lowerHex(value string, length int) bool {
	if len(value) != length || value != strings.ToLower(value) {
		return false
	}
	_, err := hex.DecodeString(value)
	return err == nil
}

func loadMesh(pool []string) (relayMesh, error) {
	invalid := errors.New("missing or invalid relay mesh credential")
	root := os.Getenv("CREDENTIALS_DIRECTORY")
	if !filepath.IsAbs(root) || len(pool) == 0 || len(pool) > 256 {
		return relayMesh{}, invalid
	}
	path := filepath.Join(root, "mesh.json")
	info, err := os.Lstat(path)
	if err != nil || !info.Mode().IsRegular() || info.Size() > 64<<10 {
		return relayMesh{}, invalid
	}
	data, err := os.ReadFile(path)
	var mesh relayMesh
	if err != nil || json.Unmarshal(data, &mesh) != nil ||
		!strings.HasPrefix(mesh.Name, "orbit-") || !lowerHex(strings.TrimPrefix(mesh.Name, "orbit-"), 32) ||
		!lowerHex(mesh.Secret, 64) || !slices.Equal(mesh.Networks, pool) {
		return relayMesh{}, invalid
	}
	return mesh, nil
}

type relaySpec struct {
	Managed    bool   `json:"managed,omitempty"`
	Endpoint   string `json:"endpoint"`
	ListenPort int    `json:"listen_port"`
}

type relayTicket struct {
	Spec    relaySpec
	Expires time.Time
}

type relayNode struct {
	ID       string `json:"id"`
	Listen   string `json:"listen"`
	Endpoint string `json:"endpoint"`
}

type relayProfile struct {
	Update     *relayEnrollment `json:"update,omitempty"`
	Role       string           `json:"role"`
	LocalRelay string           `json:"local_relay"`
	Relays     []relayNode      `json:"relays"`
	Backbone   relayMesh        `json:"backbone"`
}

const relayPort = 21010

// Keep profile issuance consistent with deploy/standalone.py. An unusable
// endpoint in another relay would also invalidate this node's configuration.
func usableRelayIP(ip netip.Addr) bool {
	if !ip.Is4() || ip.IsUnspecified() || ip.IsMulticast() || ip.IsLinkLocalUnicast() || ip.As4()[0] >= 240 {
		return false
	}
	switch netip.PrefixFrom(ip, 24).Masked().Addr().As4() {
	case [4]byte{192, 0, 2}, [4]byte{198, 51, 100}, [4]byte{203, 0, 113}:
		return false
	}
	return true
}

// Derive profiles only from committed endpoints. A caller cannot supply
// arbitrary peer destinations or override the room whitelist or secret.
func (s *Service) relayProfile(spec relaySpec) (relayProfile, error) {
	if spec.ListenPort < 1024 || spec.ListenPort > 65535 || spec.ListenPort == 21111 {
		return relayProfile{}, bad("invalid_relay_port")
	}
	set := relays(s.defaultPeers(s.st))
	if len(set.addresses) == 0 {
		return relayProfile{}, &problem{409, "relay_not_configured"}
	}
	if set.index[spec.Endpoint] == 0 {
		return relayProfile{}, bad("invalid_relay_endpoint")
	}
	p := relayProfile{Role: "relay", Backbone: s.mesh}
	for idx, host := range set.addresses {
		address, err := netip.ParseAddrPort(host)
		if err != nil || !usableRelayIP(address.Addr()) || set.protocols["tcp://"+host] == "" || idx >= 8 {
			return relayProfile{}, bad("relay_profile_requires_ipv4_tcp")
		}
		id := "relay" + strconv.Itoa(idx+1)
		port := relayPort
		if host == spec.Endpoint {
			p.LocalRelay, port = id, spec.ListenPort
		}
		p.Relays = append(p.Relays, relayNode{ID: id, Endpoint: host, Listen: "0.0.0.0:" + strconv.Itoa(port)})
	}
	return p, nil
}

func (s *Service) exportRelay(w http.ResponseWriter, r *http.Request) error {
	return s.prepareRelay(w, r, false)
}

func (s *Service) issueRelayCode(w http.ResponseWriter, r *http.Request) error {
	return s.prepareRelay(w, r, true)
}

func (s *Service) prepareRelay(w http.ResponseWriter, r *http.Request, issue bool) error {
	input := relaySpec{ListenPort: relayPort}
	if err := parse(w, r, &input, true); err != nil {
		return err
	}
	value, err := s.prepareRelayLocked(input, issue, digest(bearer(r)))
	if err != nil {
		return err
	}
	if issue {
		return write(w, http.StatusCreated, value)
	}
	return write(w, http.StatusOK, value)
}

func (s *Service) prepareRelayLocked(input relaySpec, issue bool, session string) (any, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	grant, ok := s.getAdminSession(session)
	if !ok || grant.Restricted {
		return nil, unauthorized
	}
	if input.Managed && grant.DeviceID != "" {
		return nil, forbidden
	}
	profile, err := s.relayProfile(input)
	if err != nil {
		return nil, err
	}
	action := "relay.export"
	if issue {
		action = "relay.issue"
	}
	next := s.st
	if !issue && input.Managed {
		next = s.st.clone()
		profile.Update = next.enrollRelay(input.Endpoint)
	}
	if err := s.persist(next, []event{{"admin", action, profile.LocalRelay}}); err != nil {
		return nil, err
	}
	if !issue {
		return profile, nil
	}
	now := time.Now().UTC()
	for hash, ticket := range s.tickets {
		if !now.Before(ticket.Expires) || ticket.Spec.Endpoint == input.Endpoint {
			delete(s.tickets, hash)
		}
	}
	code := token(32)
	until := now.Add(10 * time.Minute)
	s.tickets[digest(code)] = relayTicket{Spec: input, Expires: until}
	return object{"code": code, "expires_at": until, "device_url": s.st.Settings[defaultsKey].DeviceURL}, nil
}

func (s *Service) redeemRelay(w http.ResponseWriter, r *http.Request) error {
	if err := s.limit("relay:"+s.ipOf(r), 20); err != nil {
		return err
	}
	var input struct {
		Code string `json:"code"`
	}
	if err := parse(w, r, &input, true); err != nil {
		return err
	}
	if !lowerHex(input.Code, 64) {
		return forbidden
	}
	profile, err := s.consumeRelayTicket(digest(input.Code))
	if err != nil {
		return err
	}
	return write(w, http.StatusOK, profile)
}

// Reissuance, settings changes and concurrent claim attempts all take the
// service lock. Once a response can contain a credential, the code is gone.
func (s *Service) consumeRelayTicket(hash string) (relayProfile, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	ticket, ok := s.tickets[hash]
	if !ok || !time.Now().Before(ticket.Expires) {
		delete(s.tickets, hash)
		return relayProfile{}, forbidden
	}
	profile, err := s.relayProfile(ticket.Spec)
	if err != nil {
		return relayProfile{}, forbidden
	}
	next := s.st
	if ticket.Spec.Managed {
		next = s.st.clone()
		profile.Update = next.enrollRelay(ticket.Spec.Endpoint)
	}
	if err := s.persist(next, []event{{"relay", "relay.claim", profile.LocalRelay}}); err != nil {
		return relayProfile{}, err
	}
	delete(s.tickets, hash)
	return profile, nil
}
