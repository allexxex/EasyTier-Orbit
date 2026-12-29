package etweb

import (
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"net/netip"
	"net/url"
	"strings"
)

// EasyTier 2.6.4 api.instance.Route uses hop count, not elapsed time.
// Orbit uses the default least-hop policy. Keep the actual next hop distinct
// from both the final peer and the optional latency-first route.
type route struct {
	IP       inet            `json:"ipv4_addr"`
	Peer     json.RawMessage `json:"peer_id"`
	Next     json.RawMessage `json:"next_hop_peer_id"`
	Cost     json.RawMessage `json:"cost"`
	Instance json.RawMessage `json:"inst_id"`
}

type Route struct {
	Instance         string
	Peer, Next, Hops uint32
}

type Link struct {
	Endpoint  string // Outbound TCP/UDP origin only. Never the URL query or userinfo.
	LatencyMS *float64
	Default   bool
}

type Topology struct {
	Routes map[string]Route
	Links  map[uint32][]Link
}

// A multi-connection peer can have a slow default and a faster standby.
// If a unique default cannot be identified, do not report a made-up RTT.
func (t *Topology) NextLink(id uint32) (Link, bool) {
	links := t.Links[id]
	if len(links) == 1 {
		return links[0], true
	}
	var selected Link
	for _, link := range links {
		if !link.Default {
			continue
		}
		if selected.Default {
			return Link{}, false
		}
		selected = link
	}
	return selected, selected.Default
}

// common.UUID is serialized as four big-endian u32s. PeerConnInfo.conn_id
// is the hyphenated string representation of that same UUID.
type connID struct {
	Part1 uint32 `json:"part1"`
	Part2 uint32 `json:"part2"`
	Part3 uint32 `json:"part3"`
	Part4 uint32 `json:"part4"`
}

func (d connID) matches(s string) bool {
	if d == (connID{}) || !uuid.MatchString(s) {
		return false
	}
	var b [16]byte
	for i, n := range []uint32{d.Part1, d.Part2, d.Part3, d.Part4} {
		binary.BigEndian.PutUint32(b[4*i:], n)
	}
	return strings.EqualFold(hex.EncodeToString(b[:]), strings.ReplaceAll(s, "-", ""))
}

type peerInfo struct {
	Peer    uint32 `json:"peer_id"`
	Default connID `json:"default_conn_id"`
	Conns   []struct {
		ID     string `json:"conn_id"`
		Peer   uint32 `json:"peer_id"`
		Closed *bool  `json:"is_closed"`
		Client bool   `json:"is_client"`
		Tunnel struct {
			Remote struct {
				URL string `json:"url"`
			} `json:"remote_addr"`
		} `json:"tunnel"`
		Stats struct {
			US uint64 `json:"latency_us"`
		} `json:"stats"`
	} `json:"conns"`
}

func origin(raw string) string {
	if len(raw) > 4096 {
		return ""
	}
	u, err := url.Parse(raw)
	if err != nil || (u.Scheme != "tcp" && u.Scheme != "udp") || u.User != nil ||
		u.Hostname() == "" || u.Port() == "" || (u.Path != "" && u.Path != "/") {
		return ""
	}
	return u.Scheme + "://" + u.Host
}

// Never let an unsupported optional telemetry field invalidate the machine
// inventory. In particular, do not turn unknown information into a disconnect.
func (n *network) observeLinks() (*Topology, *float64) {
	var peers []peerInfo
	if len(n.Peers) == 0 || json.Unmarshal(n.Peers, &peers) != nil {
		return nil, nil
	}
	top := &Topology{Links: make(map[uint32][]Link), Routes: make(map[string]Route)}
	var best *float64
	for _, p := range peers {
		for _, c := range p.Conns {
			if c.Closed == nil || *c.Closed || c.Peer != 0 && c.Peer != p.Peer {
				continue
			}
			var link Link
			if us := c.Stats.US; us > 0 && us <= 60000000 {
				ms := float64(us) / 1000
				link.LatencyMS = &ms
				if best == nil || ms < *best {
					best = &ms
				}
			}
			if p.Peer == 0 {
				continue
			}
			link.Default = p.Default.matches(c.ID)
			if c.Client {
				link.Endpoint = origin(c.Tunnel.Remote.URL)
			}
			top.Links[p.Peer] = append(top.Links[p.Peer], link)
		}
	}
	if len(top.Links) == 0 {
		return nil, best
	}
	for _, r := range n.Routes {
		ip := r.IP.Address.Addr
		if ip == 0 || ip == n.Node.IP.Address.Addr {
			continue
		}
		var bytes [4]byte
		binary.BigEndian.PutUint32(bytes[:], ip)
		addr := netip.AddrFrom4(bytes).String()
		_, duplicate := top.Routes[addr]
		// Ambiguous/reused virtual addresses do not identify a unique target.
		top.Routes[addr] = Route{}
		var v Route
		if duplicate || json.Unmarshal(r.Peer, &v.Peer) != nil || json.Unmarshal(r.Next, &v.Next) != nil ||
			json.Unmarshal(r.Cost, &v.Hops) != nil || v.Peer == 0 || v.Next == 0 || v.Hops == 0 ||
			(v.Peer == v.Next) != (v.Hops == 1) || len(top.Links[v.Next]) == 0 {
			continue
		}
		if len(r.Instance) > 0 && (json.Unmarshal(r.Instance, &v.Instance) != nil || v.Instance != "" && !uuid.MatchString(v.Instance)) {
			continue
		}
		top.Routes[addr] = v
	}
	return top, best
}
