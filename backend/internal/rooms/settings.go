package rooms

import (
	"encoding/binary"
	"encoding/json"
	"errors"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"

	"etrooms/internal/issuer"
	"golang.org/x/crypto/bcrypt"
)

const (
	defaultsKey    = "new_rooms"
	reservedSubnet = "10.84.126.0/24"
)

// RelayTransport selects which configured relay URLs to freeze into a new room.
// It does not limit the protocols used by services inside the room.
type RelayTransport string

func (m RelayTransport) Valid() bool { return m == "dual" || m == "tcp" }

// Missing fields in older databases inherit the deployment default. An explicit
// null, empty string or unrecognised mode must never silently reset that policy.
func (m *RelayTransport) UnmarshalJSON(raw []byte) error {
	var value string
	if json.Unmarshal(raw, &value) != nil || !RelayTransport(value).Valid() {
		return bad("invalid_relay_transport")
	}
	*m = RelayTransport(value)
	return nil
}

// Only explicit overrides are saved. An unset peer list follows ROOMS_PEERS
// for future rooms. Each room owns an immutable copy of the effective list.
type roomDefaults struct {
	Fleet            *relayFleet `json:",omitempty"`
	DeviceURL        string      `json:",omitempty"`
	Pool             string
	Peers            []string
	Maintenance      []string       `json:",omitempty"`
	RelayTransport   RelayTransport `json:",omitempty"`
	RegistrationHash string         `json:",omitempty"`
	AdminHash        string         `json:",omitempty"`
}

func (st state) registrationHash() string {
	return st.Settings[defaultsKey].RegistrationHash
}

func (st state) subnetPool() string {
	if pool := st.Settings[defaultsKey].Pool; pool != "" {
		return pool
	}
	return "10.84.0.0/16"
}

func (s *Service) defaultPeers(st state) []string {
	if peers := st.Settings[defaultsKey].Peers; len(peers) > 0 {
		return peers
	}
	return s.opt.Peers
}

func (s *Service) relayTransport(st state) RelayTransport {
	if mode := st.Settings[defaultsKey].RelayTransport; mode != "" {
		return mode
	}
	return s.opt.RelayTransport
}

// Match transports by host AND port. Several NAT relays can share one public IP.
// Never rewrite the URLs passed to the issuer and webhook (they may carry options).
func peerAddress(u *url.URL) string {
	host := strings.ToLower(u.Hostname())
	if ip, err := netip.ParseAddr(host); err == nil {
		host = ip.String()
	}
	port, _ := strconv.Atoi(u.Port()) // issuer.ParsePeer already checked the range.
	return net.JoinHostPort(host, strconv.Itoa(port))
}

func (s *Service) newRoomPeers(st state) ([]string, error) {
	peers := s.defaultPeers(st)
	if len(peers) == 0 && s.opt.Quick {
		return nil, &problem{409, "relay_not_configured"}
	}
	dual := s.relayTransport(st) == "dual"
	held := st.Settings[defaultsKey].Maintenance
	hasTCP := make(map[string]bool)
	var selected []string
	for _, raw := range peers {
		u, err := issuer.ParsePeer(raw)
		if err != nil {
			return nil, bad("invalid_peers")
		}
		addr := peerAddress(u)
		if slices.Contains(held, addr) {
			continue
		}
		hasTCP[addr] = hasTCP[addr] || u.Scheme == "tcp"
		if dual || u.Scheme == "tcp" {
			selected = append(selected, raw)
		}
	}
	if len(hasTCP) == 0 {
		return nil, bad("relay_maintenance_exhausted")
	}
	for _, ok := range hasTCP {
		if !dual && !ok {
			return nil, bad("relay_requires_tcp")
		}
	}
	return selected, nil
}

func (s *Service) validateDefaults(st state) error {
	if device := st.Settings[defaultsKey].DeviceURL; device != "" {
		if !s.opt.Quick || !validDeviceOrigin(device) {
			return bad("invalid_device_url")
		}
	}
	if s.opt.Quick && len(s.defaultPeers(st)) == 0 {
		return nil
	}
	_, err := s.newRoomPeers(st)
	return err
}

func parsePool(raw string) (netip.Prefix, error) {
	p, err := netip.ParsePrefix(raw)
	if err == nil && p.Addr().Is4() && p.Bits() <= 24 && p == p.Masked() && raw != reservedSubnet {
		for _, block := range []string{"10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"} {
			private := netip.MustParsePrefix(block)
			if p.Bits() >= private.Bits() && private.Contains(p.Addr()) {
				return p, nil
			}
		}
	}
	return netip.Prefix{}, bad("invalid_subnet_pool")
}

func allocateSubnet(raw string, taken map[string]bool, avoid *subnetAvoidance) (string, error) {
	p, err := parsePool(raw)
	if err != nil {
		return "", err
	}
	addr := p.Addr().As4()
	base := binary.BigEndian.Uint32(addr[:])
	count := uint32(1) << (24 - p.Bits())
	// Recheck against the transactional snapshot. Never apply offsets to
	// another pool if a second administrator changed it during creation.
	if avoid != nil && avoid.pool != raw {
		return "", &problem{409, "subnet_pool_changed"}
	}
	conflict := false
	// Keep M1's first allocation at 10.84.1.0/24. Wrap around to the
	// first block last, so even a pool containing a single /24 works.
	for i := uint32(1); i <= count; i++ {
		offset := i % count
		binary.BigEndian.PutUint32(addr[:], base+offset*256)
		subnet := netip.PrefixFrom(netip.AddrFrom4(addr), 24).String()
		if subnet != reservedSubnet && !taken[subnet] {
			if avoid != nil && avoid.blocked[offset] {
				conflict = true
				continue
			}
			return subnet, nil
		}
	}
	if conflict {
		return "", &problem{409, "subnet_pool_conflict"}
	}
	return "", &problem{409, "subnet_pool_exhausted"}
}

// Before starting any workers, recheck stored peers against the current lab
// boundary. M1 rooms had no per-room peers, so freeze their startup defaults.
func (s *Service) initDefaults() error {
	if _, err := parsePool(s.st.subnetPool()); err != nil {
		return err
	}
	check := func(peers []string) error {
		for _, raw := range peers {
			u, err := issuer.ParsePeer(raw)
			if err != nil || s.opt.Lab && !net.ParseIP(u.Hostname()).IsLoopback() {
				return errors.New("invalid relay or non-loopback relay in lab mode")
			}
		}
		return nil
	}
	if err := check(s.opt.Peers); err != nil {
		return err
	}
	if err := check(s.defaultPeers(s.st)); err != nil {
		return err
	}
	if err := s.validateDefaults(s.st); err != nil {
		return err
	}
	next := s.st.clone()
	changed := false
	// Seed a brand new deployment before binding any listener. A subsequent
	// start must never override settings changed (or explicitly cleared) by an admin.
	initial, pool := s.opt.InitialRegistrationPassword, s.opt.InitialPool
	s.opt.InitialRegistrationPassword, s.opt.InitialPool = "", ""
	admin := s.opt.AdminPassword
	s.opt.AdminPassword = ""
	if _, initialized := next.Settings[defaultsKey]; s.opt.RequireInitialized && !initialized {
		return errors.New("missing initialized room settings, restore the server data")
	}
	if cfg, configured := next.Settings[defaultsKey]; configured && s.opt.Quick {
		// If setup was interrupted between committing the database and cleaning
		// the bootstrap environment, the stored password still takes priority.
		hash := []byte(cfg.AdminHash)
		cost, err := bcrypt.Cost(hash)
		if err != nil || cost != bcrypt.DefaultCost || len(hash) != 60 {
			return errors.New("missing or invalid administrator credential, restore the server data")
		}
	} else if configured && cfg.AdminHash != "" {
		return errors.New("standalone administrator credentials require quick mode")
	} else if !configured && (s.opt.Quick || pool != "" || initial != "") {
		if len(next.Rooms)+len(next.Devices)+len(next.Retired)+len(next.Revokes) != 0 {
			return errors.New("initial settings require an empty store")
		}
		if pool != "" {
			if _, err := parsePool(pool); err != nil {
				return err
			}
		}
		cfg := roomDefaults{Pool: pool}
		if s.opt.Quick {
			hash, err := bcrypt.GenerateFromPassword([]byte(admin), bcrypt.DefaultCost)
			if err != nil {
				return err
			}
			cfg.AdminHash = string(hash)
		}
		if initial != "" {
			if len(initial) < 6 || len(initial) > 72 || strings.TrimSpace(initial) == "" {
				return errors.New("invalid initial registration password")
			}
			hash, err := bcrypt.GenerateFromPassword([]byte(initial), bcrypt.DefaultCost)
			if err != nil {
				return err
			}
			cfg.RegistrationHash = string(hash)
		}
		next.Settings[defaultsKey] = cfg
		changed = true
	}
	for id, r := range next.Rooms {
		if len(r.PeerURLs) == 0 {
			if s.opt.Quick {
				return errors.New("room missing saved relay addresses")
			}
			r.PeerURLs = s.opt.Peers
			next.Rooms[id] = r
			changed = true
		} else if err := check(r.PeerURLs); err != nil {
			return err
		}
	}
	if changed {
		return s.persist(next, nil)
	}
	return nil
}

var dnsLabel = regexp.MustCompile(`^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$`)

func validHost(host string, lab bool) bool {
	if ip, err := netip.ParseAddr(host); err == nil {
		return ip.Zone() == "" && (!lab || ip.Unmap().IsLoopback())
	}
	if lab || len(host) > 253 || strings.Trim(host, "0123456789.") == "" {
		return false
	}
	for _, label := range strings.Split(host, ".") {
		if !dnsLabel.MatchString(label) {
			return false
		}
	}
	return true
}

func parsePeers(raw json.RawMessage, lab, allowEmpty bool) ([]string, error) {
	var peers []string
	if json.Unmarshal(raw, &peers) != nil || peers == nil || !allowEmpty && len(peers) == 0 || len(peers) > 16 {
		return nil, bad("invalid_peers")
	}
	seen := map[string]bool{}
	for i, peer := range peers {
		peer = strings.TrimSpace(peer)
		u, err := issuer.ParsePeer(peer)
		if err != nil || strings.ContainsAny(peer, "?#%") {
			return nil, bad("invalid_peers")
		}
		if !validHost(strings.ToLower(u.Hostname()), lab) {
			return nil, bad("invalid_peers")
		}
		peers[i] = u.Scheme + "://" + peerAddress(u)
		if seen[peers[i]] {
			return nil, bad("invalid_peers")
		}
		seen[peers[i]] = true
	}
	return peers, nil
}

// Environment URLs can contain private query parameters. Never echo them
// through the admin API, error responses, or audit log.
func endpoint(raw string) string {
	u, err := url.Parse(raw)
	if err != nil || u.Host == "" {
		return ""
	}
	return u.Scheme + "://" + u.Host
}

func (s *Service) visiblePeers(st state) []string {
	peers := slices.Clone(s.defaultPeers(st))
	if len(peers) == 0 {
		return []string{}
	}
	for i, raw := range peers {
		// Match parsePeers' spelling when a form sends back the entire list.
		// Otherwise case or port normalization can strip hidden URL parameters.
		u, err := issuer.ParsePeer(raw)
		peers[i] = ""
		if err == nil {
			peers[i] = u.Scheme + "://" + peerAddress(u)
		}
	}
	return peers
}

func (s *Service) settings(w http.ResponseWriter, req *http.Request) error {
	if req.Method == http.MethodPatch {
		var patch struct {
			DeviceURL            json.RawMessage `json:"device_url"`
			Pool                 json.RawMessage `json:"subnet_pool"`
			Peers                json.RawMessage `json:"peers"`
			Maintenance          json.RawMessage `json:"relay_maintenance"`
			MaintenanceRevision  json.RawMessage `json:"relay_maintenance_revision"`
			RelayTransport       json.RawMessage `json:"relay_transport"`
			RegistrationPassword json.RawMessage `json:"registration_password"`
		}
		if err := parse(w, req, &patch, true); err != nil {
			return err
		}
		if patch.DeviceURL == nil && patch.Pool == nil && patch.Peers == nil && patch.RelayTransport == nil && patch.RegistrationPassword == nil && patch.Maintenance == nil {
			return bad("invalid_json")
		}
		var deviceURL *string
		if patch.DeviceURL != nil {
			if !s.opt.Quick || json.Unmarshal(patch.DeviceURL, &deviceURL) != nil || deviceURL == nil ||
				*deviceURL != "" && !validDeviceOrigin(*deviceURL) {
				return bad("invalid_device_url")
			}
		}
		var expected string
		if patch.MaintenanceRevision != nil && (patch.Maintenance == nil ||
			json.Unmarshal(patch.MaintenanceRevision, &expected) != nil || expected == "") {
			return bad("invalid_relay_maintenance")
		}
		// Hash outside the service lock. Omitted means unchanged, only ""
		// disables the gate. In particular a JSON null cannot clear it.
		var hash string
		if patch.RegistrationPassword != nil {
			var password *string
			if json.Unmarshal(patch.RegistrationPassword, &password) != nil || password == nil {
				return bad("invalid_json")
			}
			if *password != "" {
				if len(*password) < 6 || len(*password) > 72 || strings.TrimSpace(*password) == "" {
					return bad("registration_password_length_6_to_72_bytes")
				}
				digest, err := bcrypt.GenerateFromPassword([]byte(*password), bcrypt.DefaultCost)
				if err != nil {
					return err
				}
				hash = string(digest)
			}
		}
		if err := s.update(func(st state) ([]event, error) {
			// Compare under the write lock, before applying any part of the patch.
			// Older clients don't attach a revision.
			if expected != "" && expected != s.maintenanceRevision(st) {
				return nil, &problem{http.StatusConflict, "relay_maintenance_conflict"}
			}
			d := st.Settings[defaultsKey]
			if deviceURL != nil {
				d.DeviceURL = strings.ToLower(*deviceURL)
			}
			if patch.RelayTransport != nil {
				if err := json.Unmarshal(patch.RelayTransport, &d.RelayTransport); err != nil {
					return nil, err
				}
			}
			if patch.RegistrationPassword != nil {
				d.RegistrationHash = hash
			}
			if patch.Pool != nil {
				var raw string
				if json.Unmarshal(patch.Pool, &raw) != nil {
					return nil, bad("invalid_subnet_pool")
				}
				p, err := parsePool(strings.TrimSpace(raw))
				if err != nil {
					return nil, err
				}
				d.Pool = p.String()
			}
			if patch.Peers != nil {
				peers, err := parsePeers(patch.Peers, s.opt.Lab, s.opt.Quick)
				if err != nil {
					return nil, err
				}
				if visible := s.visiblePeers(st); !slices.Equal(peers, visible) {
					// Removing, adding or reordering a relay must not strip
					// private options from a retained transport endpoint.
					current := s.defaultPeers(st)
					for i, peer := range peers {
						if j := slices.Index(visible, peer); j >= 0 {
							peers[i] = current[j]
						}
					}
					d.Peers = peers
				}
			}
			st.Settings[defaultsKey] = d
			if patch.Peers != nil || patch.Maintenance != nil {
				var err error
				d.Maintenance, err = relays(s.defaultPeers(st)).maintenance(patch.Maintenance, d.Maintenance)
				if err != nil {
					return nil, err
				}
				if d.Fleet != nil && patch.Peers != nil {
					current := relays(s.defaultPeers(st))
					fleet := d.fleetCopy()
					for endpoint := range fleet.Nodes {
						if current.index[endpoint] == 0 || current.protocols["tcp://"+endpoint] == "" {
							delete(fleet.Nodes, endpoint)
						}
					}
					d.Fleet = &fleet
				}
				st.Settings[defaultsKey] = d
			}
			// Check the final pair inside the same transaction, even if the patch
			// supplied just one of the two fields.
			if err := s.validateDefaults(st); err != nil {
				return nil, err
			}
			return []event{{"admin", "settings.update", "global"}}, nil
		}); err != nil {
			return err
		}
	}
	s.mu.RLock()
	st := s.st
	set := relays(s.defaultPeers(st))
	status := s.relayStatus(set, time.Now())
	s.mu.RUnlock()
	maintenance, _ := set.maintenance(nil, st.Settings[defaultsKey].Maintenance)
	deviceURL := st.Settings[defaultsKey].DeviceURL
	config := endpoint(s.opt.ConfigServer)
	if s.opt.Quick && deviceURL != "" {
		config = websocketOrigin(deviceURL)
	}
	return write(w, 200, object{
		"peers": s.visiblePeers(st), "subnet_pool": st.subnetPool(), "relay_transport": s.relayTransport(st),
		"subnet_avoidance":  true,
		"relay_maintenance": maintenance, "relay_status": status,
		"relay_maintenance_revision": s.maintenanceRevision(st),
		"lab":                        s.opt.Lab, "config_server": config,
		"quick_setup": s.opt.Quick, "device_url": deviceURL,
		"registration_password_required": st.registrationHash() != "",
		"ttl_seconds":                    int64(s.opt.TTL.Seconds()),
		"hub_update":                     s.hubUpdate(),
		"relay_update":                   s.relayUpdateStatus(st, set, time.Now()),
	})
}
