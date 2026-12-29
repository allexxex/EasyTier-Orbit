package rooms

import "testing"

func TestHubUpdateRestrictedToOwnerAndStrictActions(t *testing.T) {
	f := quickFixture(t)
	f.call(200, "PATCH", settingsPath, f.admin, object{"device_url": "https://devices.example.test"})
	d := f.register()
	initial := f.call(200, "PATCH", "/api/admin/devices/"+d.id, f.admin, object{"admin": true})["initial_admin_password"].(string)
	login := f.call(200, "POST", loginPath, "", object{"device_id": d.id, "password": initial})["token"].(string)
	next := token(16)
	f.call(204, "POST", "/api/admin/device-password", login, object{"current_password": initial, "new_password": next})
	deviceAdmin := f.call(200, "POST", loginPath, "", object{"device_id": d.id, "password": next})["token"].(string)
	const route = "/api/admin/hub-update"
	valid := object{"action": "check", "channel": "stable"}
	n := 0
	f.s.hubUpdateAvailable = func() bool { return true }
	f.s.hubUpdateCall = func(input hubUpdateRequest) error {
		if !input.valid() {
			t.Fatal("invalid input crossed privilege boundary")
		}
		n++
		return nil
	}
	f.call(401, "POST", route, "", valid)
	f.call(403, "POST", route, deviceAdmin, valid)
	if request(f.deviceAPI, "POST", route, f.admin, "", valid).Code != 404 {
		t.Fatal("device route exposed")
	}
	for _, body := range []object{
		{"action": "shell", "channel": "stable"},
		{"action": "check", "channel": "https://untrusted.invalid"},
		{"action": "apply", "channel": "preview", "url": "https://untrusted.invalid"},
		{"action": "apply", "channel": "preview", "command": "anything"},
	} {
		f.call(400, "POST", route, f.admin, body)
	}
	if n != 0 {
		t.Fatal("unauthorized request sent")
	}
	for _, action := range []string{"check", "apply", "enable", "disable"} {
		f.call(202, "POST", route, f.admin, object{"action": action, "channel": "preview"})
	}
	if n != 4 {
		t.Fatal("expected four fixed actions")
	}
}

func TestHubUpdateUnavailableFailsClosed(t *testing.T) {
	f := quickFixture(t)
	f.s.hubUpdateCall = nil
	f.s.hubUpdateAvailable = nil
	f.call(503, "POST", "/api/admin/hub-update", f.admin, object{"action": "check", "channel": "stable"})
}
