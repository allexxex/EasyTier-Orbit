package rooms

import (
	"encoding/json"
	"fmt"
	"slices"
	"strings"
	"testing"
	"time"

	"etrooms/internal/etweb"
)

func (f *fixture) roster(d installation, room string) []rosterMember {
	f.Helper()
	w := request(f.deviceAPI, "GET", "/api/my-rooms?roster=1", d.access, "", nil)
	var reply struct {
		Rooms []myRoom `json:"rooms"`
	}
	if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &reply) != nil {
		f.Fatal("failed to read roster")
	}
	for _, r := range reply.Rooms {
		if r.RoomID == room {
			return r.Members
		}
	}
	f.Fatal("missing membership")
	return nil
}

func TestRosterPrivacyAndPresence(t *testing.T) {
	f := setup(t)
	a, player, admin, observer := f.register(), f.register(), f.register(), f.register()
	f.call(200, "PATCH", "/api/admin/devices/"+admin.id, f.admin, object{"admin": true, "note": "private-note"})
	game, unrelated := f.create(object{}), f.create(object{})
	f.assign(game, a, "owner")
	f.assign(game, player, "member")
	f.assign(game, admin, "member")
	f.assign(game, observer, "observer")
	f.assign(unrelated, player, "owner")
	f.sync(game)
	st := f.s.snapshot()
	for _, dev := range []installation{a, player, admin, observer} {
		m := st.Members[key(game, dev.id)]
		f.fake.live[dev.id] = map[string]etweb.Instance{m.InstanceID: {IPv4: m.IP}}
	}
	f.s.observe(t.Context())
	for _, query := range []string{"", "?roster=0", "?roster=true", "?device_id=" + player.id} {
		w := request(f.deviceAPI, "GET", "/api/my-rooms"+query, a.access, "", nil)
		if w.Code != 200 || strings.Contains(w.Body.String(), `"members"`) {
			t.Fatal("roster must be opt-in")
		}
	}
	got := f.roster(a, game)
	if len(got) != 4 || !slices.Equal(got, f.roster(a, game)) {
		t.Fatal("expected four members with deterministic labels")
	}
	var self, masked, others int
	for i, m := range got {
		if m.Alias != fmt.Sprintf("玩家 %02d", i+1) || !m.Online {
			t.Fatal("missing alias or wrong online status")
		}
		switch {
		case m.Self && m.IP == st.Members[key(game, a.id)].IP && m.Role == "owner":
			self++
		case !m.Self && m.IP == "":
			masked++
		case !m.Self && m.IP == st.Members[key(game, player.id)].IP && m.Role == "member":
			others++
		}
	}
	if self != 1 || masked != 2 || others != 1 {
		t.Fatal("wrong roster visibility")
	}
	w := request(f.deviceAPI, "GET", "/api/my-rooms?roster=1&device_id="+player.id, a.access, "", nil)
	var body struct {
		Rooms []struct {
			Members []map[string]any `json:"members"`
		} `json:"rooms"`
	}
	if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &body) != nil || len(body.Rooms) != 1 || len(body.Rooms[0].Members) != 4 {
		t.Fatal("unauthorized room in roster")
	}
	for _, m := range body.Rooms[0].Members {
		if len(m) != 5 || m["hostname"] == nil || m["role"] == nil || m["virtual_ip"] == nil || m["online"] == nil || m["self"] == nil {
			t.Fatal("unexpected roster field")
		}
	}
	for _, private := range []string{
		"private-note", admin.id, observer.id, player.id, unrelated, st.Members[key(game, observer.id)].IP,
		st.Members[key(game, admin.id)].IP, st.Members[key(game, admin.id)].InstanceID, st.Members[key(game, player.id)].PrivateKey,
		st.Rooms[game].NetworkName, "config_server", "credential", "network_secret", "room_code", "private_key",
	} {
		if private != "" && strings.Contains(w.Body.String(), private) {
			t.Fatal("roster leaked private data")
		}
	}
	if len(f.roster(player, game)) != 4 || len(f.roster(player, unrelated)) != 1 {
		t.Fatal("members from different rooms mixed")
	}
	f.s.lastPoll = time.Now().Add(-time.Minute)
	for _, m := range f.roster(a, game) {
		if m.Online {
			t.Fatal("stale roster state")
		}
	}
	f.call(202, "PUT", "/api/my-rooms/"+game, player.access, object{"enabled": false})
	for _, m := range f.roster(a, game) {
		if !m.Self && m.IP != "" {
			t.Fatal("disabled device address was exposed")
		}
	}
	f.call(202, "DELETE", memberPath(game, player.id), f.admin, nil)
	if len(f.roster(a, game)) != 3 {
		t.Fatal("removed peer remained visible")
	}
}

func TestRosterEligibility(t *testing.T) {
	f := setup(t)
	a, b := f.register(), f.register()
	f.call(200, "PATCH", "/api/admin/devices/"+a.id, f.admin, object{"admin": true})
	game, isolated, private := f.create(object{}), f.create(object{"type": "isolated"}), f.create(object{"type": "admin"})
	for _, id := range []string{game, isolated, private} {
		f.assign(id, a, "owner")
	}
	f.assign(game, b, "observer")
	if f.roster(a, isolated) != nil || f.roster(a, private) != nil || f.roster(b, game) != nil {
		t.Fatal("roster leaked to observer or restricted room")
	}
	f.assign(game, b, "member")
	if len(f.roster(b, game)) != 2 {
		t.Fatal("member could not access roster")
	}
	f.call(202, "PUT", "/api/my-rooms/"+game, b.access, object{"enabled": false})
	if f.roster(b, game) != nil {
		t.Fatal("disabled viewer got roster")
	}
	f.call(200, "PATCH", path(game), f.admin, object{"enabled": false})
	if f.roster(a, game) != nil {
		t.Fatal("paused room disclosed roster")
	}
	f.call(200, "PATCH", "/api/admin/devices/"+b.id, f.admin, object{"blocked": true})
	f.call(403, "GET", "/api/my-rooms?roster=1", b.access, nil)
	f.call(401, "GET", "/api/my-rooms?roster=1", f.admin, nil)
	f.call(401, "GET", "/api/my-rooms?roster=1", "", nil)
}
