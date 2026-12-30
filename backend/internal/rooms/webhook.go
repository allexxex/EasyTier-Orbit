package rooms

import (
	"encoding/json"
	"fmt"
	"maps"
	"net/http"
	"slices"
	"strings"
	"time"
)

// This listener is distinct from the client/admin API. Do not proxy it.
func (s *Service) Hooks(stop func()) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("POST /validate-token", respond(s.validate))
	for _, p := range []string{"node-connected", "node-disconnected"} {
		mux.HandleFunc("POST /webhook/"+p, func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(204) })
	}
	if s.opt.Lab && stop != nil {
		mux.HandleFunc("POST /lab/stop", func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(204); stop() })
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if !matches(r.Header.Get("X-Internal-Auth"), s.opt.HookKey) {
			write(w, 403, object{"error": "forbidden"})
			return
		}
		mux.ServeHTTP(w, r)
	})
}

func (s *Service) validate(w http.ResponseWriter, req *http.Request) error {
	var in struct {
		ID    string `json:"machine_id"`
		Token string `json:"token"`
	}
	if err := parse(w, req, &in, false); err != nil {
		return err
	}
	now := time.Now().UTC()
	d, ok := s.snapshot().Devices[in.ID]
	if !ok || !matches(d.WebHash, digest(in.Token)) {
		return write(w, 200, object{"valid": false, "managed_network_configs": []object{}, "config_revision": "denied"})
	}
	if d.LastSeen == nil || now.Sub(*d.LastSeen) > 20*time.Second {
		if err := s.update(func(st state) ([]event, error) {
			v := st.Devices[in.ID]
			v.LastSeen = &now
			st.Devices[in.ID] = v
			return nil, nil
		}); err != nil {
			return err
		}
	}
	st := s.snapshot()
	d = st.Devices[in.ID]
	configs := []object{}
	for _, k := range slices.Sorted(maps.Keys(st.Members)) {
		m := st.Members[k]
		if m.DeviceID != d.ID || !st.ready(m, now) || !d.allowsNetwork(m) {
			continue
		}
		r := st.Rooms[m.RoomID]
		cfg := object{
			"instance_id": m.InstanceID, "hostname": d.Hostname, "network_name": r.NetworkName,
			"dhcp": false, "virtual_ipv4": m.IP, "network_length": 24, "networking_method": 1,
			"dev_name":          "orb-" + digest(m.InstanceID)[:11],
			"public_server_url": r.PeerURLs[0], "peer_urls": r.PeerURLs, "listener_urls": []string{},
			"secure_mode": object{"enabled": true, "local_private_key": m.PrivateKey},
			"acl":         st.acl(m), "disable_upnp": true, "disable_ipv6": true, "enable_magic_dns": false,
			"enable_udp_broadcast_relay": false, "disable_relay_data": true,
			"enable_relay_network_whitelist": true, "relay_network_whitelist": []string{},
			"no_tun": s.opt.Lab, "bind_device": false, "disable_p2p": s.opt.Lab,
			"disable_tcp_hole_punching": s.opt.Lab, "disable_udp_hole_punching": s.opt.Lab,
		}
		configs = append(configs, object{"instance_id": m.InstanceID, "network_config": cfg})
	}
	// A blocked, authenticated installation receives an empty desired set so
	// easytier-web can remove old Webhook instances instead of retaining them.
	raw, err := json.Marshal(configs)
	if err != nil {
		return err
	}
	rev := fmt.Sprintf("%d-%s", d.Revision, digest(string(raw))[:24])
	return write(w, 200, object{"valid": true, "binding_version": 1, "config_revision": rev, "managed_network_configs": configs})
}

type roomView struct {
	Room
	Members  []memberView `json:"members"`
	Issuer   string       `json:"issuer"`
	Pending  int          `json:"pending_revocations"`
	Deleting bool         `json:"deleting"`
}
type memberView struct {
	Membership
	Status    string   `json:"status"`
	Peers     int      `json:"peers"`
	LatencyMS *float64 `json:"latency_ms"`
}
type deviceView struct {
	Device
	Status               string `json:"status"`
	Online               bool   `json:"online"`
	AdminCredentialState string `json:"admin_credential_state,omitempty"`
}
type myRoom struct {
	memberView
	NetworkAllowed bool           `json:"network_allowed"`
	Name           string         `json:"name"`
	Kind           string         `json:"type"`
	Cover          string         `json:"cover"`
	Expires        *time.Time     `json:"expires_at"`
	RoomEnabled    bool           `json:"room_enabled"`
	OnlineMembers  int            `json:"online_members"`
	ConfigVersion  uint64         `json:"config_version"`
	Members        []rosterMember `json:"members,omitempty"`
}

// Explicit projection: never embed the administrator's memberView, device
// identifiers or real hostnames in the device-facing roster.
type rosterMember struct {
	Alias         string   `json:"hostname"`
	Role          string   `json:"role"`
	IP            string   `json:"virtual_ip"`
	Online        bool     `json:"online"`
	Self          bool     `json:"self"`
	Connection    string   `json:"connection,omitempty"`
	RelayIndex    int      `json:"relay_index,omitempty"`
	LinkLatencyMS *float64 `json:"link_latency_ms,omitempty"`
	order         string   // random per-membership UUID, never sent
}

func (s *Service) rosterEntry(m member, caller string, online bool) rosterMember {
	entry := rosterMember{
		Role: m.Role, Online: online, Self: m.DeviceID == caller, order: m.InstanceID,
	}
	if entry.Self || (m.Enabled && m.Role != "observer" && !s.st.Devices[m.DeviceID].Admin) {
		entry.IP = m.IP
	}
	return entry
}

func labelRoster(list []rosterMember) {
	// The sequence is independent of device identity and IP assignment.
	// Do not use a device's real name, admin note or IP suffix as its label.
	slices.SortFunc(list, func(a, b rosterMember) int { return strings.Compare(a.order, b.order) })
	for i := range list {
		list[i].Alias = fmt.Sprintf("玩家 %02d", i+1)
		list[i].order = ""
	}
}

func (s *Service) deviceView(d device) deviceView {
	status := "pending"
	for _, m := range s.st.Members {
		if m.DeviceID == d.ID {
			status = "approved"
			break
		}
	}
	if d.Blocked {
		status = "blocked"
	}
	_, online := s.live[d.ID]
	credential := ""
	if d.Admin {
		credential = "ready"
		if d.AdminHash == "" {
			credential = "uninitialized"
		} else if d.MustChangeAdminPassword {
			credential = "initial"
		}
	}
	return deviceView{Device: d.Device, Status: status, Online: online && time.Since(s.lastPoll) < 10*time.Second, AdminCredentialState: credential}
}
func (s *Service) memberView(m member, now time.Time) memberView {
	v := memberView{Membership: m.Membership, Status: "waiting", Peers: -1}
	running, online := s.live[m.DeviceID]
	info, found := running[m.InstanceID]
	switch {
	case !s.st.eligible(m, now):
		v.Status = "disabled"
	case m.Stopping:
		v.Status = "stopping"
	case !s.st.Devices[m.DeviceID].allowsNetwork(m):
		v.Status = "network_pending"
	case !s.st.ready(m, now):
		v.Status = "issuing"
	case now.Sub(s.lastPoll) > 10*time.Second:
		v.Status = "unknown"
	case !online:
		v.Status = "offline"
	case running == nil:
		v.Status = "unknown"
	case found && info.IPv4 == m.IP:
		v.Status = "running"
		v.Peers = info.Peers
		v.LatencyMS = info.LatencyMS
	case found && info.IPv4 == "":
		v.Status = "ip_unassigned"
	case found:
		v.Status = "ip_mismatch"
	}
	return v
}
func (s *Service) view(r room) roomView {
	out := roomView{r.Room, []memberView{}, s.status[r.ID], s.st.pending(r.ID), r.Deleting}
	if out.Issuer == "" {
		out.Issuer = "starting"
	}
	now := time.Now()
	for _, m := range s.st.roomMembers(r.ID) {
		out.Members = append(out.Members, s.memberView(m, now))
	}
	return out
}
func (s *Service) devices(w http.ResponseWriter, r *http.Request) error {
	s.mu.RLock()
	list := []deviceView{}
	for _, id := range slices.Sorted(maps.Keys(s.st.Devices)) {
		list = append(list, s.deviceView(s.st.Devices[id]))
	}
	s.mu.RUnlock()
	return write(w, 200, list)
}
func (s *Service) rooms(w http.ResponseWriter, r *http.Request) error {
	s.mu.RLock()
	list := []roomView{}
	for _, id := range slices.Sorted(maps.Keys(s.st.Rooms)) {
		list = append(list, s.view(s.st.Rooms[id]))
	}
	s.mu.RUnlock()
	return write(w, 200, list)
}
func (s *Service) detail(w http.ResponseWriter, r *http.Request) error {
	s.mu.RLock()
	room, ok := s.st.Rooms[r.PathValue("rid")]
	v := s.view(room)
	s.mu.RUnlock()
	if !ok {
		return missing
	}
	return write(w, 200, v)
}
func (s *Service) myRooms(w http.ResponseWriter, r *http.Request) error {
	d, err := s.authenticate(r)
	if err != nil {
		return err
	}
	roster := r.URL.Query().Get("roster") == "1"
	s.mu.RLock()
	d = s.st.Devices[d.ID]
	if d.Blocked {
		s.mu.RUnlock()
		return forbidden
	}
	now := time.Now()
	owned := map[string]myRoom{}
	for _, m := range s.st.Members {
		if m.DeviceID != d.ID {
			continue
		}
		room := s.st.Rooms[m.RoomID]
		if room.expired(now) {
			continue
		}
		view := myRoom{
			NetworkAllowed: d.allowsNetwork(m),
			memberView:     s.memberView(m, now), Name: room.Name, Kind: room.Kind,
			Cover: room.Cover, Expires: room.Expires, RoomEnabled: room.Enabled,
			ConfigVersion: m.ConfigVersion,
		}
		if roster && room.Kind == "game" && (m.Role == "owner" || m.Role == "member") && s.st.eligible(m, now) {
			view.Members = []rosterMember{}
		}
		owned[m.RoomID] = view
	}
	// Count only confirmed running instances in the caller's rooms. Peers
	// may include relays and omit isolated members, so they are not a count.
	for _, m := range s.st.Members {
		room, ok := owned[m.RoomID]
		if !ok {
			continue
		}
		online := s.memberView(m, now).Status == "running"
		if online {
			room.OnlineMembers++
		}
		if room.Members != nil {
			entry := s.rosterEntry(m, d.ID, online)
			s.annotate(&entry, room, m)
			room.Members = append(room.Members, entry)
		}
		owned[m.RoomID] = room
	}
	s.mu.RUnlock()
	out := make([]myRoom, 0, len(owned))
	for _, id := range slices.Sorted(maps.Keys(owned)) {
		labelRoster(owned[id].Members)
		out = append(out, owned[id])
	}
	// The expiry worker may not yet have removed a just-expired membership.
	// The client state must reflect the same instant as the visible list.
	status := "pending"
	if len(out) != 0 {
		status = "approved"
	}
	return write(w, 200, object{"device_id": d.ID, "status": status, "rooms": out, "network_guard": d.GuardHash != ""})
}
