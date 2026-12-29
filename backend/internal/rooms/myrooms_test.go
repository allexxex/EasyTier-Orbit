package rooms

import (
	"encoding/json"
	"strings"
	"testing"
	"time"

	"etrooms/internal/etweb"
)

func (f *fixture) mine(d installation, status string, count int) map[string]myRoom {
	f.Helper()
	w := request(f.deviceAPI, "GET", "/api/my-rooms", d.access, "", nil)
	var got struct {
		ID     string   `json:"device_id"`
		Status string   `json:"status"`
		Rooms  []myRoom `json:"rooms"`
	}
	if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &got) != nil || got.ID != d.id ||
		got.Status != status || got.Rooms == nil || len(got.Rooms) != count {
		f.Fatalf("unexpected my-rooms result, expected %s and %d room(s)", status, count)
	}
	byID := make(map[string]myRoom)
	for _, r := range got.Rooms {
		if r.DeviceID != d.id || r.RoomID == "" || byID[r.RoomID].RoomID != "" {
			f.Fatal("invalid membership returned")
		}
		byID[r.RoomID] = r
	}
	return byID
}

func TestMyRoomsOnlineMembersAndPrivacy(t *testing.T) {
	f := setup(t)
	a, b := f.register(), f.register()
	f.mine(a, "pending", 0)
	x, y, other := f.create(object{"cover": "forest"}), f.create(object{}), f.create(object{})
	f.assign(x, a, "owner")
	f.assign(x, b, "member")
	f.assign(y, a, "member")
	f.assign(other, b, "owner")
	for _, id := range []string{x, y, other} {
		f.sync(id)
	}
	st := f.s.snapshot()
	ax, ay := st.Members[key(x, a.id)], st.Members[key(y, a.id)]
	bx, bo := st.Members[key(x, b.id)], st.Members[key(other, b.id)]
	ms := 4.25
	f.fake.live[a.id] = map[string]etweb.Instance{
		ax.InstanceID: {IPv4: ax.IP, Peers: 9, LatencyMS: &ms},
		ay.InstanceID: {IPv4: ay.IP},
	}
	f.fake.live[b.id] = map[string]etweb.Instance{
		bx.InstanceID: {IPv4: bx.IP},
		bo.InstanceID: {IPv4: bo.IP},
	}
	f.s.observe(t.Context())
	rooms := f.mine(a, "approved", 2)
	r := rooms[x]
	if r.OnlineMembers != 2 || rooms[y].OnlineMembers != 1 || r.Peers != 9 ||
		r.Cover != "forest" || rooms[y].Cover != "" || r.LatencyMS == nil || *r.LatencyMS != ms ||
		r.Status != "running" || !r.Enabled || !r.RoomEnabled || r.ConfigVersion != 1 {
		t.Fatal("wrong room metadata or count")
	}

	// A request parameter cannot select a different installation. Only the
	// count may include other members, never their identity or network data.
	w := request(f.deviceAPI, "GET", "/api/my-rooms?device_id="+b.id, a.access, "", nil)
	if w.Code != 200 || !strings.Contains(w.Body.String(), a.id) {
		t.Fatal("lost the authenticated device")
	}
	for _, private := range []string{b.id, other, bx.InstanceID, bx.IP, bx.PrivateKey, st.Rooms[x].NetworkName,
		"room_code", "network_name", "services", "rules", "\"members\"", "config_server", "credential", "private_key"} {
		if strings.Contains(w.Body.String(), private) {
			t.Fatal("my-rooms exposed private fields")
		}
	}

	f.fake.live[b.id][bx.InstanceID] = etweb.Instance{IPv4: "192.0.2.7"}
	f.s.observe(t.Context())
	if f.mine(a, "approved", 2)[x].OnlineMembers != 1 {
		t.Fatal("counted a mismatching IP")
	}
	f.fake.live[b.id] = nil
	f.s.observe(t.Context())
	f.call(202, "PUT", "/api/my-rooms/"+x, a.access, object{"enabled": false})
	rooms = f.mine(a, "approved", 2)
	if rooms[x].OnlineMembers != 0 || rooms[x].Enabled || !rooms[x].RoomEnabled ||
		rooms[x].ConfigVersion != 1 || rooms[y].OnlineMembers != 1 {
		t.Fatal("disabled, unobserved, or unrelated memberships counted incorrectly")
	}
	f.s.lastPoll = time.Now().Add(-time.Minute)
	if got := f.mine(a, "approved", 2)[y]; got.Status != "unknown" || got.OnlineMembers != 0 {
		t.Fatal("stale sample counted as online")
	}
}

func TestMyRoomsConfigurationVersion(t *testing.T) {
	f := setup(t)
	a, b := f.register(), f.register()
	id := f.create(object{"type": "isolated"})
	f.assign(id, a, "owner")
	f.assign(id, b, "member")
	f.sync(id)
	before := f.configs(a, 1)
	f.call(200, "PATCH", path(id), f.admin, object{"cover": "city", "name": "weekend"})
	if got := f.mine(a, "approved", 1)[id]; got.ConfigVersion != 2 || got.Cover != "city" || got.Name != "weekend" ||
		f.configs(a, 1) != before {
		t.Fatal("display change must update the client without restarting the core")
	}
	f.call(200, "PATCH", path(id), f.admin, object{"cover": "city", "max_members": 5})
	rule := object{"source_id": b.id, "target_id": a.id, "protocol": "tcp", "port": 1234, "action": "allow"}
	f.call(200, "PATCH", path(id), f.admin, object{"rules": []object{rule}})
	if f.mine(a, "approved", 1)[id].ConfigVersion != 3 || f.mine(b, "approved", 1)[id].ConfigVersion != 2 {
		t.Fatal("only devices with a changed inbound policy should be notified")
	}
	f.assign(id, b, "owner")
	f.call(200, "PATCH", path(id), f.admin, object{"enabled": false})
	if err := f.s.Close(); err != nil {
		t.Fatal(err)
	}
	f.open()
	if got := f.mine(b, "approved", 1)[id]; got.ConfigVersion != 4 || got.RoomEnabled || !got.Enabled || got.Status != "disabled" {
		t.Fatal("lost role change or room pause on restart")
	}
	f.call(202, "DELETE", memberPath(id, a.id), f.admin, nil)
	f.mine(a, "pending", 0)
	// Reproduce the interval between the deadline and the maintenance pass.
	if err := f.s.update(func(st state) ([]event, error) {
		room := st.Rooms[id]
		past := time.Now().UTC().Add(-time.Second)
		room.Expires = &past
		st.Rooms[id] = room
		return nil, nil
	}); err != nil {
		t.Fatal(err)
	}
	f.mine(b, "pending", 0)
}
