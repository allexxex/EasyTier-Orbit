package rooms

import (
	"encoding/json"
	"reflect"
	"slices"
	"strings"
	"testing"
	"time"

	"etrooms/internal/etweb"
)

func TestRelayMaintenanceOnlyChangesNewRooms(t *testing.T) {
	f := setup(t)
	f.s.Close()
	const one = "127.0.0.1:21001"
	const two = "127.0.0.1:21002"
	const hidden = "?tag=private-option"
	f.opt.Peers = []string{"udp://" + one + hidden, "tcp://" + one + hidden, "tcp://" + two + hidden}
	f.open()
	d := f.register()
	old := f.create(object{})
	f.assign(old, d, "owner")
	f.sync(old)
	before := f.configs(d, 1)
	original := f.s.snapshot().Members[key(old, d.id)]
	patch := func(status int, value any) object {
		return f.call(status, "PATCH", settingsPath, f.admin, object{"relay_maintenance": value})
	}
	ok := patch(200, []string{one})
	if !reflect.DeepEqual(ok["relay_maintenance"], []any{one}) {
		t.Fatal("maintenance not reflected")
	}
	for _, bad := range []any{nil, false, "", []string{one, one}, []string{"wrong"}, []string{"tcp://" + one}} {
		if patch(400, bad)["error"] != "invalid_relay_maintenance" {
			t.Fatal("invalid maintenance list accepted")
		}
	}
	if patch(400, []string{one, two})["error"] != "relay_maintenance_exhausted" {
		t.Fatal("all relays could be disabled")
	}
	f.call(400, "PATCH", settingsPath, f.admin, object{"peers": []string{"tcp://" + one}, "subnet_pool": "172.18.0.0/16"})
	if !reflect.DeepEqual(ok, f.call(200, "GET", settingsPath, f.admin, nil)) {
		t.Fatal("failed patch changed policy")
	}
	if f.configs(d, 1) != before || f.s.snapshot().Members[key(old, d.id)] != original {
		t.Fatal("maintenance changed a live grant")
	}
	after := f.create(object{})
	if got := f.s.snapshot().Rooms[after].PeerURLs; !slices.Equal(got, f.opt.Peers[2:]) {
		t.Fatal("new room did not retain exact active URLs")
	}
	f.s.Close()
	f.open()
	held := f.create(object{})
	if got := f.s.snapshot().Rooms[held].PeerURLs; !slices.Equal(got, f.opt.Peers[2:]) {
		t.Fatal("maintenance lost on restart")
	}
	patch(200, []string{})
	resumed := f.create(object{})
	for _, id := range []string{old, resumed} {
		if !slices.Equal(f.s.snapshot().Rooms[id].PeerURLs, f.opt.Peers) {
			t.Fatal("configuration options lost or old room changed")
		}
	}
	patch(200, []string{one})
	f.call(200, "PATCH", settingsPath, f.admin, object{"peers": []string{"tcp://" + two}})
	if len(f.s.snapshot().Settings[defaultsKey].Maintenance) != 0 {
		t.Fatal("removed endpoint left stale maintenance behind")
	}
	if next := f.create(object{}); !slices.Equal(f.s.snapshot().Rooms[next].PeerURLs, f.opt.Peers[2:]) {
		t.Fatal("removing an endpoint lost options from the remaining relay")
	}
	if resp := request(f.adminAPI, "GET", settingsPath, f.admin, "", nil); strings.Contains(resp.Body.String(), hidden) {
		t.Fatal("relay status leaked private options")
	}
}

func TestRelayMaintenanceRejectsConcurrentReplacements(t *testing.T) {
	f := setup(t)
	const first, second = "127.0.0.1:21001", "127.0.0.1:21002"
	peers := []string{"tcp://" + first, "tcp://" + second, "tcp://127.0.0.1:21003"}
	read := func() object { return f.call(200, "GET", settingsPath, f.admin, nil) }
	patch := func(status int, body object) object {
		return f.call(status, "PATCH", settingsPath, f.admin, body)
	}
	const revision = "relay_maintenance_revision"
	start := patch(200, object{"peers": peers})
	token, ok := start[revision].(string)
	if !ok || token == "" {
		t.Fatal("maintenance revision missing")
	}
	// Neither a changing reference count nor an unrelated setting invalidates an edit.
	f.create(object{})
	patch(200, object{"subnet_pool": "172.18.0.0/16"})
	a := patch(200, object{"relay_maintenance": []string{first}, revision: token})
	if a[revision] == token {
		t.Fatal("policy change did not invalidate old revision")
	}
	// Admin B submits the list built from the same initial read as admin A.
	conflict := patch(409, object{"relay_maintenance": []string{second}, revision: token,
		"subnet_pool": "172.20.0.0/16", "peers": peers[1:]})
	if conflict["error"] != "relay_maintenance_conflict" || !reflect.DeepEqual(a, read()) {
		t.Fatal("stale edit overwrote another admin's maintenance or applied part of its patch")
	}
	for _, invalid := range []any{"", nil, false, []string{token}} {
		patch(400, object{"relay_maintenance": []string{}, revision: invalid})
	}
	if !reflect.DeepEqual(a, read()) {
		t.Fatal("invalid revision bypassed conflict check")
	}
	f.s.Close()
	f.open()
	b := patch(200, object{"relay_maintenance": []string{first, second}, revision: a[revision]})
	patch(200, object{"relay_transport": "tcp"})
	patch(409, object{"relay_maintenance": []string{}, revision: b[revision]})
	before := read()
	patch(200, object{"peers": append(peers, "tcp://127.0.0.1:21004")})
	patch(409, object{"relay_maintenance": []string{}, revision: before[revision]})
	// Keep the previous unversioned API compatible.
	legacy := patch(200, object{"relay_maintenance": []string{}})
	if held := legacy["relay_maintenance"].([]any); len(held) != 0 {
		t.Fatal("legacy clients cannot clear maintenance")
	}
}

func TestConnectionEvidenceAndRelayLoadStayScoped(t *testing.T) {
	f := setup(t)
	const first = "127.0.0.1:21230"
	const second = "127.0.0.1:21231"
	f.call(200, "PATCH", settingsPath, f.admin, object{"peers": []string{"tcp://" + first, "udp://" + first, "tcp://" + second}})
	a, b, c, d := f.register(), f.register(), f.register(), f.register()
	id := f.create(object{})
	for i, actor := range []installation{a, b, c, d} {
		f.assign(id, actor, []string{"owner", "member", "member", "observer"}[i])
	}
	f.sync(id)
	st := f.s.snapshot()
	ma, mb, mc := st.Members[key(id, a.id)], st.Members[key(id, b.id)], st.Members[key(id, c.id)]
	md := st.Members[key(id, d.id)]
	for _, m := range []member{ma, mb, mc, md} {
		f.fake.live[m.DeviceID] = map[string]etweb.Instance{m.InstanceID: {IPv4: m.IP}}
	}
	direct, via, other := 3.5, 31.0, 15.0
	top := &etweb.Topology{
		Routes: map[string]etweb.Route{
			mb.IP: {Peer: 10, Next: 10, Hops: 1, Instance: mb.InstanceID},
			mc.IP: {Peer: 11, Next: 12, Hops: 2, Instance: mc.InstanceID},
			md.IP: {Peer: 13, Next: 12, Hops: 2, Instance: md.InstanceID},
		},
		Links: map[uint32][]etweb.Link{
			10: {{LatencyMS: &direct, Endpoint: "udp://192.0.2.9:50123"}},
			12: {{LatencyMS: &via, Endpoint: "tcp://" + second, Default: true}, {LatencyMS: &other, Endpoint: "tcp://" + second}},
			14: {{Endpoint: "udp://" + first}},
		},
	}
	f.fake.live[a.id][ma.InstanceID] = etweb.Instance{IPv4: ma.IP, Topology: top}
	f.s.observe(t.Context())
	for _, m := range f.roster(a, id) {
		switch m.IP {
		case mb.IP:
			if m.Connection != "direct" || m.RelayIndex != 0 || m.LinkLatencyMS == nil || *m.LinkLatencyMS != direct {
				t.Fatal("missing direct link")
			}
		case mc.IP:
			if m.Connection != "relay" || m.RelayIndex != 2 || m.LinkLatencyMS == nil || *m.LinkLatencyMS != via {
				t.Fatal("missing relay first hop")
			}
		default:
			if m.Connection != "" || m.RelayIndex != 0 || m.LinkLatencyMS != nil {
				t.Fatal("masked or local entry exposed topology")
			}
		}
	}
	body := request(f.deviceAPI, "GET", "/api/my-rooms?roster=1", a.access, "", nil).Body.String()
	for _, s := range []string{first, second, "192.0.2.", mb.InstanceID, mc.InstanceID, "peer_id", "private_key"} {
		if strings.Contains(body, s) {
			t.Fatal("roster includes internal route or network data")
		}
	}
	observations := func() []relayStatus {
		w := request(f.adminAPI, "GET", settingsPath, f.admin, "", nil)
		var v struct {
			Status []relayStatus `json:"relay_status"`
		}
		if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &v) != nil || len(v.Status) != 2 {
			t.Fatal("invalid relay observations")
		}
		return v.Status
	}
	got := observations()
	if got[0].Address != first || got[0].Rooms != 1 || got[0].Connections != 1 || got[0].LatencyMS != nil ||
		got[1].Address != second || got[1].Connections != 2 || got[1].State != "observed" || got[1].LatencyMS == nil || *got[1].LatencyMS != 23 {
		t.Fatal("wrong aggregate, port collision, or fabricated latency")
	}
	// The foreign-network map can supply no default even for a known next hop.
	top.Links[12][0].Default = false
	for _, tc := range []struct {
		endpoint string
		index    int
	}{{"tcp://" + second, 2}, {"tcp://" + first, 0}, {"", 0}} {
		top.Links[12][1].Endpoint = tc.endpoint
		for _, m := range f.roster(a, id) {
			if m.IP == mc.IP && (m.RelayIndex != tc.index || m.LinkLatencyMS != nil || m.Connection != "relay") {
				t.Fatal("ambiguous connections incorrectly attributed to a relay or RTT")
			}
		}
	}
	top.Routes[mc.IP] = etweb.Route{Peer: 11, Next: 12, Hops: 2, Instance: mb.InstanceID}
	for _, m := range f.roster(a, id) {
		if m.IP == mc.IP && m.Connection != "" {
			t.Fatal("used a stale route for a reused virtual address")
		}
	}
	f.s.lastPoll = time.Now().Add(-time.Minute)
	for _, s := range observations() {
		if s.State != "unknown" || s.Connections != 0 || s.LatencyMS != nil {
			t.Fatal("stale links treated as live")
		}
	}
	for _, m := range f.roster(a, id) {
		if m.Connection != "" || m.LinkLatencyMS != nil {
			t.Fatal("old samples reached roster")
		}
	}
}
