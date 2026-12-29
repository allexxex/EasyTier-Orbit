package rooms

import (
	"encoding/json"
	"strings"
	"testing"

	"golang.org/x/crypto/bcrypt"
)

func TestRegistrationPasswordLifecycle(t *testing.T) {
	f := setup(t)
	first, second := token(12), strings.Repeat("界", 24)
	const required = "registration_password_required"
	var responses strings.Builder
	check := func(want int, method, path, access string, data object) object {
		t.Helper()
		v := f.call(want, method, path, access, data)
		if err := json.NewEncoder(&responses).Encode(v); err != nil {
			t.Fatal(err)
		}
		return v
	}
	status := func(want bool) {
		t.Helper()
		if check(200, "GET", settingsPath, f.admin, nil)[required] != want ||
			check(200, "GET", "/healthz", "", nil)[required] != want {
			t.Fatal("unexpected registration policy")
		}
	}
	set := func(password string) string {
		t.Helper()
		got := check(200, "PATCH", settingsPath, f.admin, object{"registration_password": password})
		if got[required] != (password != "") {
			t.Fatal("settings patch did not return the effective registration policy")
		}
		status(password != "")
		hash := f.s.snapshot().registrationHash()
		var raw string
		if err := f.s.db.QueryRow("SELECT data FROM settings WHERE id=?", defaultsKey).Scan(&raw); err != nil {
			t.Fatal(err)
		}
		if password == "" {
			if hash != "" || strings.Contains(raw, "RegistrationHash") {
				t.Fatal("registration password not cleared")
			}
		} else if bcrypt.CompareHashAndPassword([]byte(hash), []byte(password)) != nil ||
			!strings.Contains(raw, hash) || strings.Contains(raw, password) {
			t.Fatal("expected only the registration password hash in storage")
		}
		return hash
	}
	input := object{"hostname": "test", "platform": "windows"}
	denied := func(reason string) {
		t.Helper()
		before := len(f.s.snapshot().Devices)
		response := check(403, "POST", "/api/register", "", input)
		if len(response) != 1 || response["error"] != reason || len(f.s.snapshot().Devices) != before {
			t.Fatal("unexpected registration failure response or side effect")
		}
	}
	status(false)
	prior := f.register()
	firstHash := set(first)
	denied(required)
	input["registration_password"] = ""
	denied(required)
	input["registration_password"] = second
	denied("invalid_registration_password")
	check(200, "PATCH", settingsPath, f.admin, object{"subnet_pool": "172.16.20.0/24"})
	f.s.Close()
	f.open()
	status(true)
	if f.s.snapshot().registrationHash() != firstHash {
		t.Fatal("unrelated settings edit or restart changed the password")
	}
	input["registration_password"] = first
	id := check(201, "POST", "/api/register", "", input)
	secondHash := set(second)
	denied("invalid_registration_password")
	input["registration_password"] = second + "!"
	denied("invalid_registration_password")
	input["registration_password"] = second
	check(201, "POST", "/api/register", "", input)
	for _, d := range []installation{prior, {id["device_id"].(string), id["token"].(string), strings.TrimPrefix(id["config_server"].(string), f.opt.ConfigServer+"/")}} {
		if check(200, "GET", "/api/my-rooms", d.access, nil)["device_id"] != d.id {
			t.Fatal("registration password change affected an existing device")
		}
		f.configs(d, 0)
	}
	check(400, "PATCH", settingsPath, f.admin, object{"registration_password": "", "peers": []string{}})
	status(true)
	set("")
	f.s.Close()
	f.open()
	status(false)
	f.register()
	audit := request(f.adminAPI, "GET", "/api/admin/audit", f.admin, "", nil)
	if audit.Code != 200 || !strings.Contains(audit.Body.String(), "settings.update") {
		t.Fatal("missing settings audit entry")
	}
	responses.Write(audit.Body.Bytes())
	for _, private := range []string{first, second, firstHash, secondHash, `"registration_password"`, "RegistrationHash"} {
		if strings.Contains(responses.String(), private) {
			t.Fatal("registration credentials leaked into an API response or audit entry")
		}
	}
}

func TestRegistrationPasswordValidation(t *testing.T) {
	f := setup(t)
	f.call(200, "PATCH", settingsPath, f.admin, object{"registration_password": "甲乙"})
	hash := f.s.snapshot().registrationHash()
	for _, v := range []any{nil, 7, "short", "甲", strings.Repeat("甲", 25), "   \t   ", "\u3000\u3000"} {
		got := f.call(400, "PATCH", settingsPath, f.admin, object{"registration_password": v})
		want := "invalid_json"
		if _, ok := v.(string); ok {
			want = "registration_password_length_6_to_72_bytes"
		}
		if got["error"] != want || f.s.snapshot().registrationHash() != hash {
			t.Fatal("invalid password edit must leave the previous hash untouched")
		}
	}
	input := object{"hostname": "test", "platform": "windows"}
	for range 20 {
		f.call(403, "POST", "/api/register", "", input)
	}
	f.call(429, "POST", "/api/register", "", input)
	if len(f.s.snapshot().Devices) != 0 {
		t.Fatal("rejected registration created a device")
	}
}

func TestRegistrationRechecksPolicyAtCommit(t *testing.T) {
	f := setup(t)
	// Model a PATCH between the registration handler's bcrypt check and write.
	for _, reason := range []string{"registration_password_required", "invalid_registration_password"} {
		checked := f.s.snapshot().registrationHash()
		f.call(200, "PATCH", settingsPath, f.admin, object{"registration_password": token(12)})
		err := f.s.insertDevice(device{Device: Device{ID: "stale-device"}}, checked)
		if p, ok := err.(*problem); !ok || p.code != 403 || p.msg != reason || len(f.s.snapshot().Devices) != 0 {
			t.Fatal("stale authorization committed after password change")
		}
	}
}
