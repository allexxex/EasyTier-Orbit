package rooms

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"slices"
	"strings"
	"time"

	"etrooms/internal/etweb"
	"etrooms/internal/issuer"
)

// Only public relay policy contributes to the revision. Device observations,
// room counts, unrelated settings and private URL options must not change it.
func (s *Service) maintenanceRevision(st state) string {
	held := st.Settings[defaultsKey].Maintenance
	if len(held) == 0 {
		held = nil // Empty lists are omitted from the store on restart.
	}
	body, _ := json.Marshal([]any{s.visiblePeers(st), s.relayTransport(st), held})
	digest := sha256.Sum256(body)
	return hex.EncodeToString(digest[:])
}

// TCP and UDP mapped to the same host and port belong to one relay. Server
// queries may contain credentials, and must never enter the public DTOs.
type relaySet struct {
	addresses []string
	index     map[string]int
	protocols map[string]string
}

func relays(peers []string) relaySet {
	out := relaySet{index: map[string]int{}, protocols: map[string]string{}}
	for _, raw := range peers {
		u, err := issuer.ParsePeer(raw)
		if err != nil {
			continue
		}
		addr := peerAddress(u)
		if out.index[addr] == 0 {
			out.addresses = append(out.addresses, addr)
			out.index[addr] = len(out.addresses)
		}
		out.protocols[u.Scheme+"://"+addr] = addr
	}
	return out
}

func (set relaySet) match(link etweb.Link) string {
	if link.Endpoint == "" {
		return ""
	}
	u, err := issuer.ParsePeer(link.Endpoint)
	if err != nil {
		return ""
	}
	return set.protocols[u.Scheme+"://"+peerAddress(u)]
}

// 2.6.4 can list a foreign-network peer's connections without reporting
// its default connection. We can still name the relay if every candidate
// maps to the same configured host and port. Its RTT remains unknown.
func (set relaySet) commonIndex(links []etweb.Link) int {
	var index int
	for _, link := range links {
		n := set.index[set.match(link)]
		if n == 0 || index != 0 && n != index {
			return 0
		}
		index = n
	}
	return index
}

func (set relaySet) maintenance(raw json.RawMessage, previous []string) ([]string, error) {
	chosen := slices.Clone(previous)
	if raw != nil && (json.Unmarshal(raw, &chosen) != nil || chosen == nil || len(chosen) > len(set.addresses)) {
		return nil, bad("invalid_relay_maintenance")
	}
	selected := make(map[string]bool)
	for _, addr := range chosen {
		if raw != nil && (selected[addr] || set.index[addr] == 0) {
			return nil, bad("invalid_relay_maintenance")
		}
		selected[addr] = true
	}
	// Canonical order, independent of the order received. A client editing
	// peers alone cannot inadvertently resume maintenance on retained nodes.
	out := []string{}
	for _, addr := range set.addresses {
		if selected[addr] {
			out = append(out, addr)
		}
	}
	if len(out) != 0 && len(out) == len(set.addresses) {
		return nil, bad("relay_maintenance_exhausted")
	}
	return out, nil
}

type relayStatus struct {
	Address     string   `json:"address"`
	State       string   `json:"state"`
	LatencyMS   *float64 `json:"latency_ms"`
	Connections int      `json:"connections"`
	Rooms       int      `json:"rooms"`
	Maintenance bool     `json:"maintenance"`
	sum         float64
	samples     int
}

// Called with s.mu.RLock held. Count only recent, valid, running membership
// snapshots. This is passive evidence, never a reachability probe or an
// estimate of bandwidth. No reports means unknown, not offline.
func (s *Service) relayStatus(set relaySet, now time.Time) []relayStatus {
	out := make([]relayStatus, len(set.addresses))
	for i, addr := range set.addresses {
		out[i] = relayStatus{Address: addr, State: "unknown",
			Maintenance: slices.Contains(s.st.Settings[defaultsKey].Maintenance, addr)}
	}
	configured := make(map[string]relaySet, len(s.st.Rooms))
	for id, r := range s.st.Rooms {
		group := relays(r.PeerURLs)
		configured[id] = group
		for _, addr := range group.addresses {
			if i := set.index[addr]; i > 0 {
				out[i-1].Rooms++
			}
		}
	}
	for _, m := range s.st.Members {
		if s.memberView(m, now).Status != "running" {
			continue
		}
		top := s.live[m.DeviceID][m.InstanceID].Topology
		if top == nil {
			continue
		}
		for _, links := range top.Links {
			for _, link := range links {
				// Match the immutable room configuration, not a coincidental
				// endpoint in another room or a subsequently edited default.
				addr := configured[m.RoomID].match(link)
				i := set.index[addr]
				if i == 0 {
					continue
				}
				item := &out[i-1]
				item.State = "observed"
				item.Connections++
				if link.LatencyMS != nil {
					item.sum += *link.LatencyMS
					item.samples++
				}
			}
		}
	}
	for i, v := range out {
		if v.samples > 0 {
			avg := v.sum / float64(v.samples)
			out[i].LatencyMS = &avg
		}
	}
	return out
}

// The caller has already passed the room's roster policy. Join the route
// only to an eligible, visible peer. Never forward any tunnel, peer or
// instance identifier. A number names a relay within this room only.
func (s *Service) annotate(entry *rosterMember, caller myRoom, target member) {
	if caller.Status != "running" || !entry.Online || entry.Self || entry.IP == "" {
		return
	}
	top := s.live[caller.DeviceID][caller.InstanceID].Topology
	if top == nil {
		return
	}
	path := top.Routes[entry.IP]
	if path.Hops == 0 || path.Instance != "" && !strings.EqualFold(path.Instance, target.InstanceID) {
		return
	}
	if path.Hops == 1 {
		entry.Connection = "direct"
	} else {
		entry.Connection = "relay"
	}
	links := top.Links[path.Next]
	if link, ok := top.NextLink(path.Next); ok {
		entry.LinkLatencyMS = link.LatencyMS
		links = []etweb.Link{link}
	}
	if entry.Connection == "relay" {
		entry.RelayIndex = relays(s.st.Rooms[caller.RoomID].PeerURLs).commonIndex(links)
	}
}
