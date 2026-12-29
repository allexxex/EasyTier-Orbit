package rooms

import (
	"strings"
	"testing"
)

func TestOptionalRoomPasswordModes(t *testing.T) {
	f := setup(t)
	first, second := f.register(), f.register()
	id := f.create(object{})
	code := f.s.snapshot().Rooms[id].Code
	join := object{"room_code": strings.ToLower(code)}
	f.call(403, "POST", "/api/join", first.access, join)
	f.call(401, "POST", "/api/join", "", join)
	// The registration policy is independent of the room policy.
	f.call(200, "PATCH", "/api/admin/settings", f.admin, object{"registration_password": "test-registration"})
	f.call(403, "POST", "/api/register", "", object{"hostname": "test", "platform": "windows"})
	f.call(400, "PATCH", path(id), f.admin, object{"code_only": true, "password": "test-password"})
	f.call(400, "PATCH", path(id), f.admin, object{"code_only": true, "password": ""})
	f.call(400, "PATCH", path(id), f.admin, object{"password": "short"})
	f.call(403, "POST", "/api/join", first.access, join)
	result := f.call(200, "PATCH", path(id), f.admin, object{"code_only": true})
	if result["code_only"] != true || result["self_join"] != true {
		t.Fatal("code-only mode missing from admin response")
	}
	f.call(200, "PATCH", path(id), f.admin, object{"name": "renamed"})
	if err := f.s.Close(); err != nil {
		t.Fatal(err)
	}
	f.open()
	r := f.s.snapshot().Rooms[id]
	if r.Code != code || !r.CodeOnly || !r.SelfJoin || r.PasswordHash != "" {
		t.Fatal("code-only mode did not survive restart")
	}
	f.call(403, "POST", "/api/join", first.access, object{"room_code": code, "password": f.opt.AdminPassword})
	f.call(202, "POST", "/api/join", first.access, join)
	f.sync(id)
	before := f.configs(first, 1)
	f.call(200, "PATCH", path(id), f.admin, object{"password": "test-password"})
	f.call(403, "POST", "/api/join", second.access, join)
	f.call(403, "POST", "/api/join", second.access, object{"room_code": code, "password": "wrong-password"})
	f.call(202, "POST", "/api/join", second.access, object{"room_code": code, "password": "test-password"})
	f.call(200, "PATCH", path(id), f.admin, object{"code_only": true})
	if f.s.snapshot().Rooms[id].PasswordHash != "" {
		t.Fatal("old password hash retained")
	}
	f.call(200, "PATCH", path(id), f.admin, object{"password": ""})
	f.call(403, "POST", "/api/join", second.access, join)
	if r := f.s.snapshot().Rooms[id]; r.SelfJoin || r.CodeOnly {
		t.Fatal("legacy disable left code-only enabled")
	}
	if before != f.configs(first, 1) {
		t.Fatal("changing room access policy rotated an existing grant")
	}
}

func TestCodeOnlyRoomAccessBoundaries(t *testing.T) {
	f := setup(t)
	a, b := f.register(), f.register()
	f.call(400, "POST", "/api/admin/rooms", f.admin, object{"name": "admin", "type": "admin", "code_only": true})
	admin := f.create(object{"type": "admin"})
	f.call(400, "PATCH", path(admin), f.admin, object{"code_only": true})
	id := f.create(object{"type": "isolated", "code_only": true, "max_members": 1})
	join := object{"room_code": f.s.snapshot().Rooms[id].Code, "password": ""}
	f.call(200, "PATCH", path(id), f.admin, object{"enabled": false})
	f.call(403, "POST", "/api/join", a.access, join)
	f.call(200, "PATCH", path(id), f.admin, object{"enabled": true})
	f.call(202, "POST", "/api/join", a.access, join)
	f.call(409, "POST", "/api/join", b.access, join)
	f.call(202, "DELETE", memberPath(id, a.id), f.admin, nil)
	f.call(403, "POST", "/api/join", a.access, join)
	f.call(200, "PATCH", "/api/admin/devices/"+b.id, f.admin, object{"blocked": true})
	f.call(403, "POST", "/api/join", b.access, join)
	f.call(200, "PATCH", path(id), f.admin, object{"code_only": false})
	if r := f.s.snapshot().Rooms[id]; r.SelfJoin || r.CodeOnly {
		t.Fatal("code-only disable failed")
	}
}
