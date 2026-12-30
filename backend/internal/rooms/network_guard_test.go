package rooms

import (
	"encoding/json"
	"reflect"
	"strings"
	"testing"

	"etrooms/internal/etweb"
)

const guardPath = "/api/network-guard"

func guardChoice(m member, allowed bool) object {
	return object{"instance_id": m.InstanceID, "virtual_ip": m.IP, "allowed": allowed}
}

func (f *fixture) guard(token string, decisions ...object) {
	f.Helper()
	if decisions == nil {
		decisions = []object{}
	}
	if got := f.call(200, "PUT", guardPath, token, object{"rooms": decisions}); len(got) != 1 || got["accepted"] != true {
		f.Fatal("unexpected network guard acknowledgement")
	}
}

// Inspect the webhook payload itself, not just the projected room status.
func (f *fixture) guardedConfigs(d installation, expected ...member) string {
	f.Helper()
	w := request(f.hook, "POST", "/validate-token", "", f.opt.HookKey, object{"machine_id": d.id, "token": d.web})
	var got struct {
		Valid    bool   `json:"valid"`
		Revision string `json:"config_revision"`
		Items    []struct {
			ID     string `json:"instance_id"`
			Config object `json:"network_config"`
		} `json:"managed_network_configs"`
	}
	if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &got) != nil || !got.Valid ||
		got.Revision == "" || got.Items == nil || len(got.Items) != len(expected) {
		f.Fatalf("wanted %d eligible configurations, got %d", len(expected), len(got.Items))
	}
	want := make(map[string]member)
	for _, m := range expected {
		want[m.InstanceID] = m
	}
	for _, item := range got.Items {
		m, ok := want[item.ID]
		cfg := item.Config
		if !ok || cfg["instance_id"] != m.InstanceID || cfg["virtual_ipv4"] != m.IP ||
			cfg["dev_name"] != "orb-"+digest(m.InstanceID)[:11] || cfg["dhcp"] != false || cfg["network_length"] != float64(24) {
			f.Fatal("unexpected instance or incorrect static address in managed configuration")
		}
		delete(want, item.ID)
	}
	return got.Revision
}

func TestNetworkGuardIsolatedPauseAndRecovery(t *testing.T) {
	f := setup(t)
	d, legacy := f.register(), f.register()
	x, y := f.create(object{}), f.create(object{})
	f.assign(x, d, "owner")
	f.assign(x, legacy, "member")
	f.assign(y, d, "owner")
	f.sync(x)
	f.sync(y)
	st := f.s.snapshot()
	a, b := st.Members[key(x, d.id)], st.Members[key(y, d.id)]
	peer := st.Members[key(x, legacy.id)]
	f.fake.live[d.id] = map[string]etweb.Instance{a.InstanceID: {IPv4: a.IP}, b.InstanceID: {IPv4: b.IP}}
	f.s.observe(t.Context())
	initial := f.guardedConfigs(d, a, b)
	legacyRevision := f.guardedConfigs(legacy, peer)
	if f.call(200, "GET", "/api/my-rooms", d.access, nil)["network_guard"] != false {
		t.Fatal("legacy device unexpectedly opted in")
	}
	// The first write opts in and must withhold any unexamined instance.
	f.guard(d.access, guardChoice(b, true))
	onlyB := f.guardedConfigs(d, b)
	rooms := f.mine(d, "approved", 2)
	if initial == onlyB || rooms[x].Status != "network_pending" || rooms[x].OnlineMembers != 0 ||
		rooms[x].NetworkAllowed || !rooms[x].Enabled || rooms[y].Status != "running" || !rooms[y].NetworkAllowed {
		t.Fatal("old core report masked a withheld configuration, or unaffected room paused")
	}
	if f.call(200, "GET", "/api/my-rooms", d.access, nil)["network_guard"] != true {
		t.Fatal("device did not observe guard activation")
	}
	service := digest("orbit-network-guard-v1:" + d.access)
	f.guard(service, guardChoice(a, false))
	if f.guardedConfigs(d, b) != onlyB {
		t.Fatal("idempotent guard refresh disturbed the other room")
	}
	if err := f.s.Close(); err != nil {
		t.Fatal(err)
	}
	f.open()
	if f.guardedConfigs(d, b) != onlyB || f.guardedConfigs(legacy, peer) != legacyRevision {
		t.Fatal("server restart changed guard decisions or legacy device configuration")
	}
	// Enumeration failed. An explicit denial must drop even a previously
	// approved instance, without editing membership or rotating credentials.
	f.guard(service, guardChoice(a, false), guardChoice(b, false))
	if f.guardedConfigs(d) == onlyB {
		t.Fatal("failed inspection did not invalidate webhook revision")
	}
	f.guard(service, guardChoice(b, true))
	f.guardedConfigs(d, b)
	f.guard(d.access, guardChoice(a, true))
	f.guardedConfigs(d, a, b)
	for _, original := range []member{a, b} {
		current := f.s.snapshot().Members[key(original.RoomID, d.id)]
		if current.GuardIP != original.IP {
			t.Fatal("approval not bound to current address")
		}
		current.GuardIP = ""
		if current != original {
			t.Fatal("guarding rewrote the room configuration, credentials or user switch")
		}
	}
	if len(f.fake.revoked) != 0 || f.guardedConfigs(legacy, peer) != legacyRevision {
		t.Fatal("local guard affected other members or revoked credentials")
	}
}

func TestNetworkGuardRequiresFreshCheckAfterToggleOrReassignment(t *testing.T) {
	f := setup(t)
	d := f.register()
	f.guard(d.access)
	rid := f.create(object{"code_only": true})
	r := f.s.snapshot().Rooms[rid]
	f.call(202, "POST", "/api/join", d.access, object{"room_code": r.Code})
	f.sync(rid)
	m := f.s.snapshot().Members[key(rid, d.id)]
	f.guardedConfigs(d)
	f.guard(d.access, guardChoice(m, true))
	f.guardedConfigs(d, m)
	service := digest("orbit-network-guard-v1:" + d.access)
	for _, byOwner := range []bool{false, true} {
		toggle := func(on bool) {
			if byOwner {
				f.call(200, "PATCH", path(rid), f.admin, object{"enabled": on})
			} else {
				f.call(202, "PUT", "/api/my-rooms/"+rid, d.access, object{"enabled": on})
			}
		}
		toggle(false)
		f.guardedConfigs(d)
		if got := f.call(200, "GET", guardPath, service, nil); !reflect.DeepEqual(got["rooms"], []any{}) {
			t.Fatal("disabled room remained in the service decision set")
		}
		f.call(409, "PUT", guardPath, service, object{"rooms": []object{guardChoice(m, true)}})
		f.fake.live[d.id] = map[string]etweb.Instance{}
		f.s.observe(t.Context())
		f.sync(rid)
		toggle(true)
		f.sync(rid)
		f.guardedConfigs(d)
		if f.mine(d, "approved", 1)[rid].Status != "network_pending" {
			t.Fatal("re-enabled instance inherited an old approval")
		}
		f.guard(service, guardChoice(m, true))
		f.guardedConfigs(d, m)
	}
	f.call(202, "DELETE", memberPath(rid, d.id), f.admin, nil)
	f.sync(rid)
	f.assign(rid, d, "member")
	f.sync(rid)
	next := f.s.snapshot().Members[key(rid, d.id)]
	if next.InstanceID == m.InstanceID || next.IP != m.IP {
		t.Fatal("fixture did not replace the instance while reusing the address")
	}
	f.call(409, "PUT", guardPath, service, object{"rooms": []object{guardChoice(m, true)}})
	f.guardedConfigs(d)
	f.guard(service, guardChoice(next, true))
	f.guardedConfigs(d, next)

	// A future allocator could readdress a member in place. The old
	// approval must not follow even the same instance onto another IP.
	if err := f.s.update(func(st state) ([]event, error) {
		k := key(rid, d.id)
		m := st.Members[k]
		m.IP = strings.TrimSuffix(r.Subnet, "0/24") + "42"
		st.Members[k] = m
		return nil, nil
	}); err != nil {
		t.Fatal(err)
	}
	changed := f.s.snapshot().Members[key(rid, d.id)]
	if changed.GuardIP != "" || changed.InstanceID != next.InstanceID {
		t.Fatal("readdressed instance retained its approval")
	}
	f.guardedConfigs(d)
	f.call(409, "PUT", guardPath, service, object{"rooms": []object{guardChoice(next, true)}})
	f.guard(service, guardChoice(changed, true))
	f.guardedConfigs(d, changed)
}

func TestNetworkGuardCredentialAndPayloadBoundaries(t *testing.T) {
	f := setup(t)
	d, other := f.register(), f.register()
	rid := f.create(object{})
	f.assign(rid, d, "owner")
	f.assign(rid, other, "member")
	f.sync(rid)
	before := f.s.snapshot()
	m, foreign := before.Members[key(rid, d.id)], before.Members[key(rid, other.id)]
	service := digest("orbit-network-guard-v1:" + d.access)
	empty := object{"rooms": []object{}}
	for _, method := range []string{"GET", "PUT"} {
		for _, invalid := range []string{"", f.admin, d.web, service, digest(d.access)} {
			f.call(401, method, guardPath, invalid, empty)
		}
		if request(f.adminAPI, method, guardPath, d.access, "", empty).Code != 404 {
			t.Fatal("device guard exposed on administration endpoint")
		}
		f.call(400, method, guardPath+"?device_id="+other.id, d.access, empty)
	}
	// Go's GET route also matches HEAD. A body must never turn HEAD into PUT.
	if got := request(f.deviceAPI, "HEAD", guardPath, d.access, "", empty); got.Code != 405 {
		t.Fatal("HEAD was not rejected")
	}
	for _, invalid := range []object{
		{}, {"rooms": nil}, {"rooms": make([]object, 1025)},
		{"rooms": []object{}, "device_id": other.id},
		{"rooms": []object{{"allowed": true, "ip": m.IP}}},
		{"rooms": []object{{"allowed": "true"}}},
	} {
		f.call(400, "PUT", guardPath, d.access, invalid)
	}
	for _, invalid := range []object{
		guardChoice(foreign, true),
		{"instance_id": m.InstanceID, "virtual_ip": m.IP},
		{"instance_id": m.InstanceID, "virtual_ip": foreign.IP, "allowed": true},
	} {
		f.call(409, "PUT", guardPath, d.access, object{"rooms": []object{invalid}})
	}
	f.call(409, "PUT", guardPath, d.access, object{"rooms": []object{guardChoice(m, true), guardChoice(m, false)}})
	if f.s.snapshot().Devices[d.id].GuardHash != "" || f.s.snapshot().Members[key(rid, d.id)] != m {
		t.Fatal("rejected request partially activated the guard")
	}
	f.guard(d.access, guardChoice(m, true))
	if f.s.snapshot().Devices[d.id].GuardHash != digest(service) {
		t.Fatal("service credential was not stored as a scoped hash")
	}
	got := f.call(200, "GET", guardPath, service, nil)
	want := object{"device_id": d.id, "rooms": []any{map[string]any{
		"instance_id": m.InstanceID, "virtual_ip": m.IP, "network_allowed": true,
	}}}
	if !reflect.DeepEqual(got, want) {
		t.Fatal("scoped credential saw data beyond its own network check")
	}
	f.call(401, "GET", "/api/my-rooms?roster=1", service, nil)
	f.call(401, "GET", "/api/admin/rooms", service, nil)
	f.call(401, "PUT", "/api/my-rooms/"+rid, service, object{"enabled": false})
	f.call(401, "POST", "/api/join", service, object{})
	f.call(409, "PUT", guardPath, service, object{"rooms": []object{guardChoice(m, false), guardChoice(foreign, true)}})
	f.guardedConfigs(d, m)
	f.guardedConfigs(other, foreign)
	for _, endpoint := range []string{"/api/my-rooms?roster=1", "/api/admin/devices", path(rid), "/api/admin/audit"} {
		token := f.admin
		if endpoint == "/api/my-rooms?roster=1" {
			token = d.access
		}
		w := request(f.apiFor(endpoint), "GET", endpoint, token, "", nil)
		if w.Code != 200 || strings.Contains(w.Body.String(), service) || strings.Contains(w.Body.String(), digest(service)) {
			t.Fatal("service authorization leaked into an unrelated view")
		}
	}
	f.call(200, "PATCH", "/api/admin/devices/"+d.id, f.admin, object{"blocked": true})
	for _, credential := range []string{service, d.access} {
		f.call(403, "GET", guardPath, credential, nil)
		f.call(403, "PUT", guardPath, credential, empty)
	}
	f.guardedConfigs(d)
}
