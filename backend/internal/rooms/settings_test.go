package rooms

import (
	"context"
	"encoding/json"
	"reflect"
	"slices"
	"strings"
	"testing"

	"etrooms/internal/issuer"
)

const settingsPath = "/api/admin/settings"

type recordingSigner struct {
	*fakeNet
	seen map[string][]string
}

func (s *recordingSigner) Ensure(_ context.Context, n issuer.Network) error {
	s.seen[n.ID] = n.Peers
	return nil
}

func TestSettingsNewRoomsOnly(t *testing.T) {
	f := setup(t)
	d := f.register()
	before := f.call(200, "GET", settingsPath, f.admin, nil)
	if before["lab"] != true || before["config_server"] != f.opt.ConfigServer || before["ttl_seconds"] != float64(86400) ||
		before["subnet_pool"] != "10.84.0.0/16" || !reflect.DeepEqual(before["peers"], []any{f.opt.Peers[0]}) {
		t.Fatal("unexpected settings defaults")
	}
	old := f.create(object{})
	f.assign(old, d, "owner")
	f.sync(old)
	revision := f.configs(d, 1)
	grant := f.s.snapshot().Members[key(old, d.id)]
	peers := []string{"tcp://127.0.0.1:21001", "udp://[::1]:21002"}
	saved := f.call(200, "PATCH", settingsPath, f.admin, object{"peers": peers, "subnet_pool": "172.16.20.0/24"})
	if !reflect.DeepEqual(saved["peers"], []any{peers[0], peers[1]}) || saved["subnet_pool"] != "172.16.20.0/24" {
		t.Fatal("patch did not return effective settings")
	}
	f.sync(old)
	if revision != f.configs(d, 1) || grant != f.s.snapshot().Members[key(old, d.id)] {
		t.Fatal("changing defaults disturbed an existing device")
	}
	f.s.Close()
	f.opt.Peers = []string{"tcp://127.0.0.1:21003"}
	f.open()
	if !reflect.DeepEqual(saved, f.call(200, "GET", settingsPath, f.admin, nil)) || f.configs(d, 1) != revision {
		t.Fatal("settings or existing connections changed on restart")
	}
	fresh := f.create(object{})
	f.assign(fresh, d, "owner")
	signer := &recordingSigner{f.fake, map[string][]string{}}
	f.s.signer = signer
	f.sync(old)
	f.sync(fresh)
	st := f.s.snapshot()
	if st.Rooms[old].Subnet != "10.84.1.0/24" || st.Members[key(fresh, d.id)].IP != "172.16.20.1" {
		t.Fatal("unexpected subnet allocation")
	}
	if !slices.Equal(signer.seen[old], []string{"tcp://127.0.0.1:20901"}) || !slices.Equal(signer.seen[fresh], peers) {
		t.Fatal("issuer did not receive room-specific peers")
	}
	w := request(f.hook, "POST", "/validate-token", "", f.opt.HookKey, object{"machine_id": d.id, "token": d.web})
	var reply struct {
		Items []struct {
			Config struct {
				IP     string   `json:"virtual_ipv4"`
				Server string   `json:"public_server_url"`
				Peers  []string `json:"peer_urls"`
			} `json:"network_config"`
		} `json:"managed_network_configs"`
	}
	if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &reply) != nil || len(reply.Items) != 2 {
		t.Fatal("expected both room configs")
	}
	want := map[string][]string{grant.IP: signer.seen[old], "172.16.20.1": signer.seen[fresh]}
	for _, item := range reply.Items {
		cfg := item.Config
		expected := want[cfg.IP]
		if len(expected) == 0 || cfg.Server != expected[0] || !slices.Equal(cfg.Peers, expected) {
			t.Fatal("issuer and webhook peers differ")
		}
		delete(want, cfg.IP)
	}
	if e := f.call(409, "POST", "/api/admin/rooms", f.admin, object{"name": "test"}); e["error"] != "subnet_pool_exhausted" {
		t.Fatal("occupied /24 was reused")
	}
	f.call(200, "PATCH", settingsPath, f.admin, object{"subnet_pool": "172.16.20.0/23"})
	next := f.create(object{})
	if r := f.s.snapshot().Rooms[next]; r.Subnet != "172.16.21.0/24" || !slices.Equal(r.PeerURLs, peers) {
		t.Fatal("pool-only update changed the default peers or reused a subnet")
	}
}

func TestSettingsValidation(t *testing.T) {
	f := setup(t)
	d := f.register()
	f.call(401, "GET", settingsPath, "", nil)
	f.call(401, "PATCH", settingsPath, d.access, object{"subnet_pool": "192.168.0.0/16"})
	before := f.call(200, "GET", settingsPath, f.admin, nil)
	for _, invalid := range []object{{}, {"lab": false}, {"ttl_seconds": 1}, {"config_server": "tcp://127.0.0.1:9"}} {
		f.call(400, "PATCH", settingsPath, f.admin, invalid)
	}
	for _, pool := range []any{nil, 10, "", "10.1.0.1/24", "10.0.0.0/7", "127.0.0.0/8", "172.0.0.0/8", "192.168.0.0/15", "10.0.0.0/25", "fc00::/8", reservedSubnet} {
		if e := f.call(400, "PATCH", settingsPath, f.admin, object{"subnet_pool": pool}); e["error"] != "invalid_subnet_pool" {
			t.Fatal("unexpected pool validation error")
		}
	}
	for _, peers := range []any{
		nil, "", []string{}, []string{"tcp://localhost:8"}, []string{"tcp://192.0.2.1:80"},
		[]string{"http://127.0.0.1:80"}, []string{"udp://127.0.0.1:0"}, []string{"tcp://127.0.0.1:65536"},
		[]string{"tcp://127.0.0.1:9?token=hidden"}, []string{"tcp://user:pw@127.0.0.1:9"}, []string{"udp://[::1]:9#test"},
		[]string{"tcp://127.0.0.1:8", "tcp://127.0.0.1:08/"}, []string{"tcp://127.0.0.1:9", "--listen"}, make([]string, 17),
	} {
		if e := f.call(400, "PATCH", settingsPath, f.admin, object{"subnet_pool": "10.0.0.0/8", "peers": peers}); e["error"] != "invalid_peers" {
			t.Fatal("unexpected peer validation error")
		}
	}
	if !reflect.DeepEqual(before, f.call(200, "GET", settingsPath, f.admin, nil)) {
		t.Fatal("rejected patch partially changed settings")
	}
	if got, err := allocateSubnet("10.84.126.0/23", nil, nil); err != nil || got != "10.84.127.0/24" {
		t.Fatal("reserved /24 assigned")
	}
	if _, err := allocateSubnet("10.84.126.0/23", map[string]bool{"10.84.127.0/24": true}, nil); err == nil {
		t.Fatal("allocated reserved /24 when pool was exhausted")
	}
}

func TestRelayTransportSwitchAndRestore(t *testing.T) {
	f := setup(t)
	f.s.Close()
	hidden := token(16)
	f.opt.Peers = []string{
		"udp://127.0.0.1:21001?tag=" + hidden, "tcp://127.0.0.1:21001?tag=" + hidden,
		"tcp://127.0.0.1:21002", "udp://127.0.0.1:21002",
	}
	f.open()
	before := f.call(200, "GET", settingsPath, f.admin, nil)
	full := []any{"udp://127.0.0.1:21001", "tcp://127.0.0.1:21001", "tcp://127.0.0.1:21002", "udp://127.0.0.1:21002"}
	if before["relay_transport"] != "dual" || !reflect.DeepEqual(before["peers"], full) {
		t.Fatal("unexpected transport defaults or exposed URL query")
	}
	d := f.register()
	old := f.create(object{})
	f.assign(old, d, "owner")
	f.sync(old)
	rev := f.configs(d, 1)
	saved := f.call(200, "PATCH", settingsPath, f.admin, object{"relay_transport": "tcp"})
	if saved["relay_transport"] != "tcp" || !reflect.DeepEqual(saved["peers"], full) || f.configs(d, 1) != rev {
		t.Fatal("changing transport altered current rooms or hid configured UDP peers")
	}
	f.s.Close()
	f.open()
	if !reflect.DeepEqual(saved, f.call(200, "GET", settingsPath, f.admin, nil)) {
		t.Fatal("transport selection not persisted")
	}
	current := f.create(object{})
	f.assign(current, d, "owner")
	signer := &recordingSigner{f.fake, map[string][]string{}}
	f.s.signer = signer
	f.sync(current)
	tcp := []string{f.opt.Peers[1], f.opt.Peers[2]}
	if !slices.Equal(signer.seen[current], tcp) {
		t.Fatal("issuer did not receive original TCP URLs")
	}
	reply := request(f.hook, "POST", "/validate-token", "", f.opt.HookKey, object{"machine_id": d.id, "token": d.web})
	var result struct {
		Configs []struct {
			Network struct {
				Name   string   `json:"network_name"`
				Peers  []string `json:"peer_urls"`
				Public string   `json:"public_server_url"`
			} `json:"network_config"`
		} `json:"managed_network_configs"`
	}
	if reply.Code != 200 || json.Unmarshal(reply.Body.Bytes(), &result) != nil || len(result.Configs) != 2 {
		t.Fatal("expected two managed networks")
	}
	st := f.s.snapshot()
	want := map[string][]string{st.Rooms[old].NetworkName: f.opt.Peers, st.Rooms[current].NetworkName: tcp}
	for _, c := range result.Configs {
		list := want[c.Network.Name]
		if len(list) == 0 || !slices.Equal(c.Network.Peers, list) || c.Network.Public != list[0] {
			t.Fatal("webhook changed an existing room or supplied incorrect relay URLs")
		}
		delete(want, c.Network.Name)
	}
	restored := f.call(200, "PATCH", settingsPath, f.admin, object{"relay_transport": "dual", "peers": full})
	// Two rooms now refer to each relay. Observations are not configuration.
	for _, status := range restored["relay_status"].([]any) {
		if status.(map[string]any)["rooms"] != float64(2) {
			t.Fatal("wrong reference count for existing rooms")
		}
	}
	delete(before, "relay_status")
	delete(restored, "relay_status")
	if !reflect.DeepEqual(before, restored) {
		t.Fatal("restoring dual lost original settings")
	}
	f.s.Close()
	f.opt.RelayTransport = "tcp"
	f.open()
	after := f.create(object{})
	st = f.s.snapshot()
	if !slices.Equal(st.Rooms[old].PeerURLs, f.opt.Peers) || !slices.Equal(st.Rooms[current].PeerURLs, tcp) ||
		!slices.Equal(st.Rooms[after].PeerURLs, f.opt.Peers) {
		t.Fatal("saved override, URL options or frozen room settings lost on restart")
	}
}

func TestRelayTransportAtomicValidation(t *testing.T) {
	f := setup(t)
	udp := []string{"udp://127.0.0.1:21002"}
	before := f.call(200, "PATCH", settingsPath, f.admin, object{"peers": udp})
	for _, mode := range []any{nil, false, 1, map[string]any{}, []string{"tcp"}, "", "TCP", " tcp", "udp", "auto"} {
		got := f.call(400, "PATCH", settingsPath, f.admin, object{"relay_transport": mode, "peers": f.opt.Peers})
		if got["error"] != "invalid_relay_transport" {
			t.Fatal("unexpected error for invalid relay transport")
		}
	}
	for _, patch := range []object{
		{"relay_transport": "tcp"},
		{"relay_transport": "tcp", "peers": []string{"tcp://127.0.0.1:21001", udp[0]},
			"subnet_pool": "10.58.0.0/16", "registration_password": "fixture-test"},
		{"relay_transport": "tcp", "peers": []string{"tcp://[::1]:21002", udp[0]}},
	} {
		if got := f.call(400, "PATCH", settingsPath, f.admin, patch); got["error"] != "relay_requires_tcp" {
			t.Fatal("TCP transport must cover each distinct endpoint")
		}
	}
	if !reflect.DeepEqual(before, f.call(200, "GET", settingsPath, f.admin, nil)) {
		t.Fatal("invalid update partially changed room defaults")
	}
	combined := f.call(200, "PATCH", settingsPath, f.admin, object{
		"relay_transport": "tcp", "peers": []string{udp[0], "tcp://127.0.0.1:21002"},
	})
	if got := f.call(400, "PATCH", settingsPath, f.admin, object{"peers": udp}); got["error"] != "relay_requires_tcp" {
		t.Fatal("changing peers alone bypassed the TCP requirement")
	}
	if !reflect.DeepEqual(combined, f.call(200, "GET", settingsPath, f.admin, nil)) {
		t.Fatal("rejected peer change persisted")
	}
	id := f.create(object{})
	if !slices.Equal(f.s.snapshot().Rooms[id].PeerURLs, []string{"tcp://127.0.0.1:21002"}) {
		t.Fatal("single-relay TCP selection failed")
	}
	f.call(200, "PATCH", settingsPath, f.admin, object{"relay_transport": "dual", "peers": udp})
	id = f.create(object{})
	if !slices.Equal(f.s.snapshot().Rooms[id].PeerURLs, udp) {
		t.Fatal("dual must preserve a configured UDP-only endpoint")
	}
}

func TestRelayTransportDeploymentAndLegacyStore(t *testing.T) {
	f := setup(t)
	old := f.create(object{})
	// No RelayTransport in the stored JSON. An explicit deployment default
	// applies when creating new rooms, not while migrating older rooms.
	f.call(200, "PATCH", settingsPath, f.admin, object{"subnet_pool": "10.58.0.0/16"})
	if _, err := f.s.db.Exec(`UPDATE rooms SET data=json_remove(data,'$.PeerURLs')`); err != nil {
		t.Fatal(err)
	}
	f.s.Close()
	f.opt.Lab = false
	f.opt.Peers = []string{"udp://RELAY.example.invalid:20901", "tcp://relay.example.invalid:020901?tag=" + token(16)}
	f.opt.RelayTransport = "tcp"
	f.open()
	form := f.call(200, "GET", settingsPath, f.admin, nil)
	f.call(200, "PATCH", settingsPath, f.admin, object{"peers": form["peers"], "relay_transport": "tcp"})
	id := f.create(object{})
	st := f.s.snapshot()
	if !slices.Equal(st.Rooms[old].PeerURLs, f.opt.Peers) || !slices.Equal(st.Rooms[id].PeerURLs, f.opt.Peers[1:]) {
		t.Fatal("deployment mode changed legacy room peers or failed to filter a new room")
	}
	f.s.Close()
	f.opt.Peers = f.opt.Peers[:1]
	for mode, want := range map[RelayTransport]string{"bogus": "invalid_relay_transport", "tcp": "relay_requires_tcp"} {
		f.opt.RelayTransport = mode
		if s, err := New(f.opt, f.fake, f.fake); err == nil {
			s.Close()
			t.Fatal("invalid startup transport accepted")
		} else if err.Error() != want {
			t.Fatal("unexpected startup error")
		}
	}
	for _, raw := range []string{`{"RelayTransport":null}`, `{"RelayTransport":""}`, `{"RelayTransport":"udp"}`} {
		var cfg roomDefaults
		if json.Unmarshal([]byte(raw), &cfg) == nil {
			t.Fatal("invalid stored transport inherited a default")
		}
	}
}

func TestSettingsM1MigrationAndRedaction(t *testing.T) {
	f := setup(t)
	old := f.create(object{})
	// Model a pre-M2 store without a settings table or per-room peers.
	if _, err := f.s.db.Exec(`UPDATE rooms SET data=json_remove(data,'$.PeerURLs'); DROP TABLE settings; PRAGMA user_version=1;`); err != nil {
		t.Fatal(err)
	}
	f.s.Close()
	hidden := token(16)
	f.opt.Peers = []string{"tcp://127.0.0.1:9?token=" + hidden}
	f.open()
	settings := f.call(200, "GET", settingsPath, f.admin, nil)
	if !reflect.DeepEqual(settings["peers"], []any{"tcp://127.0.0.1:9"}) {
		t.Fatal("expected sanitized defaults")
	}
	f.call(200, "PATCH", settingsPath, f.admin, object{"peers": settings["peers"], "subnet_pool": "192.168.0.0/16"})
	another := f.create(object{})
	for _, id := range []string{old, another} {
		if !slices.Equal(f.s.snapshot().Rooms[id].PeerURLs, f.opt.Peers) {
			t.Fatal("migration or editing an unrelated field lost original URL options")
		}
	}
	for _, route := range []string{settingsPath, path(old), "/api/admin/rooms", "/api/admin/audit"} {
		w := request(f.adminAPI, "GET", route, f.admin, "", nil)
		if w.Code != 200 || strings.Contains(w.Body.String(), hidden) || strings.Contains(w.Body.String(), f.opt.HookKey) {
			t.Fatal("sensitive relay settings exposed")
		}
	}
	w := request(f.adminAPI, "GET", "/api/admin/audit", f.admin, "", nil)
	if !strings.Contains(w.Body.String(), "settings.update") {
		t.Fatal("expected settings audit event")
	}
	f.s.Close()
	f.opt.Peers = []string{"udp://127.0.0.1:20901"}
	f.open()
	if !strings.Contains(f.s.snapshot().Rooms[old].PeerURLs[0], hidden) {
		t.Fatal("legacy room peers were not persisted")
	}
}

func TestSettingsLabRechecksPersistedPeers(t *testing.T) {
	for _, asRoom := range []bool{false, true} {
		f := setup(t)
		f.s.Close()
		f.opt.Lab = false
		f.open()
		// No network access: the signer and monitor are test doubles.
		f.call(200, "PATCH", settingsPath, f.admin, object{"peers": []string{"tcp://relay.example.invalid:9"}})
		if asRoom {
			f.create(object{})
			f.call(200, "PATCH", settingsPath, f.admin, object{"peers": f.opt.Peers})
		}
		f.s.Close()
		f.opt.Lab = true
		if s, err := New(f.opt, f.fake, f.fake); err == nil {
			s.Close()
			t.Fatal("lab accepted non-loopback peers from an existing database")
		}
	}
}
