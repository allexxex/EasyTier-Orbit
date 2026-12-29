package rooms

import (
	"encoding/json"
	"strings"
	"testing"
)

func TestDeviceAdminCredentialsAreIndependentAndFirstLoginRestricted(t *testing.T) {
	f := quickFixture(t)
	f.call(200, "PATCH", settingsPath, f.admin, object{"device_url": "https://devices.example.test"})
	a, b := f.register(), f.register()
	pathA, pathB := "/api/admin/devices/"+a.id, "/api/admin/devices/"+b.id
	initialA := f.call(200, "PATCH", pathA, f.admin, object{"admin": true})["initial_admin_password"].(string)
	initialB := f.call(200, "PATCH", pathB, f.admin, object{"admin": true})["initial_admin_password"].(string)
	if len(initialA) != 32 || len(initialB) != 32 || initialA == initialB {
		t.Fatal("initial credentials not independent")
	}
	f.call(200, "PATCH", pathA, f.admin, object{"admin": true})
	f.call(401, "POST", loginPath, "", object{"device_id": a.id, "password": initialB})
	f.call(401, "POST", loginPath, "", object{"device_id": a.id, "password": f.opt.AdminPassword})
	loginA := f.call(200, "POST", loginPath, "", object{"device_id": a.id, "password": initialA})
	loginB := f.call(200, "POST", loginPath, "", object{"device_id": b.id, "password": initialB})
	if loginA["must_change_password"] != true || loginB["must_change_password"] != true || loginA["owner"] != false {
		t.Fatal("wrong restriction")
	}
	aToken, bToken := loginA["token"].(string), loginB["token"].(string)
	f.call(403, "GET", settingsPath, aToken, nil)
	f.call(403, "PATCH", pathB, aToken, object{"admin": false})
	f.call(403, "POST", passwordPath, aToken, object{"current_password": initialA, "new_password": token(16)})
	f.call(400, "POST", "/api/admin/device-password", aToken, object{"current_password": initialA, "new_password": "short"})
	f.call(403, "POST", "/api/admin/device-password", aToken, object{"current_password": initialB, "new_password": token(16)})
	newA := token(16)
	f.call(204, "POST", "/api/admin/device-password", aToken, object{"current_password": initialA, "new_password": newA})
	f.call(401, "GET", settingsPath, aToken, nil)
	f.call(403, "GET", settingsPath, bToken, nil)
	f.call(401, "POST", loginPath, "", object{"device_id": a.id, "password": initialA})
	updated := f.call(200, "POST", loginPath, "", object{"device_id": a.id, "password": newA})
	if updated["must_change_password"] != false {
		t.Fatal("new password still restricted")
	}
	aToken = updated["token"].(string)
	f.call(200, "GET", settingsPath, aToken, nil)
	f.call(403, "PATCH", pathB, aToken, object{"reset_admin_password": true})
	newB := token(16)
	f.call(204, "POST", "/api/admin/device-password", bToken, object{"current_password": initialB, "new_password": newB})
	f.call(200, "GET", settingsPath, aToken, nil)
	f.call(200, "GET", settingsPath, f.admin, nil)
	for _, route := range []string{"/api/admin/devices", "/api/admin/audit", settingsPath} {
		response := request(f.adminAPI, "GET", route, f.admin, "", nil)
		if response.Code != 200 {
			t.Fatal("unexpected admin view response")
		}
		for _, secret := range []string{initialA, initialB, newA, newB, f.s.snapshot().Devices[a.id].AdminHash} {
			if strings.Contains(response.Body.String(), secret) {
				t.Fatal("credential leaked in view")
			}
		}
	}
	var raw string
	if err := f.s.db.QueryRow("SELECT data FROM devices WHERE id=?", a.id).Scan(&raw); err != nil {
		t.Fatal(err)
	}
	if strings.Contains(raw, newA) || strings.Contains(raw, initialA) || !strings.Contains(raw, f.s.snapshot().Devices[a.id].AdminHash) {
		t.Fatal("expected hash only")
	}
	// Persist across restart; only the named server owner may reset devices.
	f.s.Close()
	f.opt.RequireInitialized = true
	f.opt.AdminPassword = ""
	srv, err := New(f.opt, f.fake, f.fake)
	if err != nil {
		t.Fatal(err)
	}
	f.s, f.adminAPI = srv, srv.AdminAPI()
	aToken = f.call(200, "POST", loginPath, "", object{"device_id": a.id, "password": newA})["token"].(string)
	bToken = f.call(200, "POST", loginPath, "", object{"device_id": b.id, "password": newB})["token"].(string)
	f.call(200, "GET", settingsPath, aToken, nil)
	f.call(200, "GET", settingsPath, bToken, nil)
}

func TestDeviceAdminResetAndLegacyMigration(t *testing.T) {
	f := quickFixture(t)
	f.call(200, "PATCH", settingsPath, f.admin, object{"device_url": "https://devices.example.test"})
	a, b := f.register(), f.register()
	pa, pb := "/api/admin/devices/"+a.id, "/api/admin/devices/"+b.id
	// Simulate an administrator flag from 0.11.2 before independent passwords.
	if err := f.s.update(func(st state) ([]event, error) {
		d := st.Devices[a.id]
		d.Admin = true
		st.Devices[a.id] = d
		return nil, nil
	}); err != nil {
		t.Fatal(err)
	}
	f.call(401, "POST", loginPath, "", object{"device_id": a.id, "password": f.opt.AdminPassword})
	row := request(f.adminAPI, "GET", "/api/admin/devices", f.admin, "", nil)
	var devices []map[string]any
	if json.Unmarshal(row.Body.Bytes(), &devices) != nil {
		t.Fatal("invalid devices")
	}
	for _, d := range devices {
		if d["id"] == a.id && d["admin_credential_state"] != "uninitialized" {
			t.Fatal("migration state missing")
		}
	}
	initial := f.call(200, "PATCH", pa, f.admin, object{"reset_admin_password": true})["initial_admin_password"].(string)
	old := f.call(200, "POST", loginPath, "", object{"device_id": a.id, "password": initial})["token"].(string)
	next := token(16)
	f.call(204, "POST", "/api/admin/device-password", old, object{"current_password": initial, "new_password": next})
	old = f.call(200, "POST", loginPath, "", object{"device_id": a.id, "password": next})["token"].(string)
	bInitial := f.call(200, "PATCH", pb, f.admin, object{"admin": true})["initial_admin_password"].(string)
	bToken := f.call(200, "POST", loginPath, "", object{"device_id": b.id, "password": bInitial})["token"].(string)
	reset := f.call(200, "PATCH", pa, f.admin, object{"reset_admin_password": true})["initial_admin_password"].(string)
	if reset == initial || reset == bInitial {
		t.Fatal("reset reused password")
	}
	f.call(401, "GET", settingsPath, old, nil)
	f.call(403, "GET", settingsPath, bToken, nil)
	f.call(401, "POST", loginPath, "", object{"device_id": a.id, "password": next})
	current := f.call(200, "POST", loginPath, "", object{"device_id": a.id, "password": reset})["token"].(string)
	f.call(200, "PATCH", pa, f.admin, object{"admin": false})
	f.call(401, "GET", settingsPath, current, nil)
	f.call(401, "POST", loginPath, "", object{"device_id": a.id, "password": reset})
	if f.s.snapshot().Devices[a.id].AdminHash != "" {
		t.Fatal("demoted hash retained")
	}
	if request(f.deviceAPI, "POST", loginPath, "", "", object{"device_id": a.id, "password": reset}).Code != 404 {
		t.Fatal("management API exposed on device port")
	}
}
