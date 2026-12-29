package rooms

import (
	"strings"
	"testing"
	"time"

	"golang.org/x/crypto/bcrypt"
)

const (
	passwordPath = "/api/admin/password"
	loginPath    = "/api/admin/login"
)

func TestQuickPasswordPersistsAndInvalidatesOutstandingAccess(t *testing.T) {
	f := quickFixture(t)
	initial, next := f.opt.AdminPassword, strings.Repeat("界", 24)
	checked := f.s.adminHash()
	if f.s.opt.AdminPassword != "" || bcrypt.CompareHashAndPassword([]byte(checked), []byte(initial)) != nil {
		t.Fatal("admin bootstrap not consumed")
	}
	other := f.call(200, "POST", loginPath, "", object{"password": initial})["token"].(string)
	f.call(200, "PATCH", settingsPath, f.admin, object{"peers": []string{"tcp://10.1.1.1:32011"}})
	spec := relaySpec{Endpoint: "10.1.1.1:32011", ListenPort: relayPort}
	issued := f.call(201, "POST", codePath, f.admin, spec)["code"].(string)
	body := object{"current_password": initial, "new_password": next}
	f.call(401, "POST", passwordPath, "", body)
	if request(f.deviceAPI, "POST", passwordPath, f.admin, "", body).Code != 404 {
		t.Fatal("password change available to devices")
	}
	for _, invalid := range []string{"short", strings.Repeat("界", 25), initial, strings.Repeat(" ", 12)} {
		if reply := f.call(400, "POST", passwordPath, f.admin, object{"current_password": initial, "new_password": invalid}); reply["error"] != "invalid_admin_password" {
			t.Fatal("incorrect password policy response")
		}
	}
	if reply := f.call(403, "POST", passwordPath, f.admin, object{"current_password": token(16), "new_password": next}); reply["error"] != "wrong_current_password" {
		t.Fatal("incorrect current password response")
	}
	f.call(200, "GET", settingsPath, other, nil)
	f.call(204, "POST", passwordPath, f.admin, body)
	for _, stale := range []string{other, f.admin} {
		f.call(401, "GET", settingsPath, stale, nil)
	}
	f.call(403, "POST", claimPath, "", object{"code": issued})
	// Reproduce a login which finished bcrypt using the prior hash just
	// before the successful change, then tried to insert its new session.
	if f.s.commitLogin(checked, digest(token(32)), time.Now().Add(time.Hour)) {
		t.Fatal("concurrent login used stale password")
	}
	if _, err := f.s.prepareRelayLocked(spec, true, digest(other)); err != unauthorized {
		t.Fatal("stale session could issue a relay grant")
	}
	f.call(401, "POST", loginPath, "", object{"password": initial})
	auth := f.call(200, "POST", loginPath, "", object{"password": next})["token"].(string)
	updated := f.s.adminHash()
	if bcrypt.CompareHashAndPassword([]byte(updated), []byte(next)) != nil || updated == checked {
		t.Fatal("new password hash missing")
	}
	var raw string
	if err := f.s.db.QueryRow("SELECT data FROM settings WHERE id=?", defaultsKey).Scan(&raw); err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(raw, updated) || strings.Contains(raw, next) || strings.Contains(raw, initial) {
		t.Fatal("expected only the password hash in settings")
	}
	for _, path := range []string{settingsPath, "/api/admin/audit"} {
		reply := request(f.adminAPI, "GET", path, auth, "", nil).Body.String()
		if path == "/api/admin/audit" && !strings.Contains(reply, "admin.password") {
			t.Fatal("missing password audit")
		}
		for _, secret := range []string{initial, next, checked, updated} {
			if strings.Contains(reply, secret) {
				t.Fatal("private password data in response")
			}
		}
	}
	// A recovery boot may still have the initial password in the unit
	// environment. A completed install will only have the database.
	for _, finalized := range []bool{false, true} {
		f.s.Close()
		f.opt.RequireInitialized = finalized
		if finalized {
			f.opt.AdminPassword = ""
		}
		s, err := New(f.opt, f.fake, f.fake)
		if err != nil {
			t.Fatal(err)
		}
		f.s, f.adminAPI = s, s.AdminAPI()
		f.call(401, "POST", loginPath, "", object{"password": initial})
		f.call(200, "POST", loginPath, "", object{"password": next})
	}
}

func TestPasswordChangeFailureLeavesCredentialsValid(t *testing.T) {
	f := quickFixture(t)
	initial := f.opt.AdminPassword
	checked := f.s.adminHash()
	body := object{"current_password": initial, "new_password": token(16)}
	if err := f.s.db.Close(); err != nil {
		t.Fatal(err)
	}
	f.call(500, "POST", passwordPath, f.admin, body)
	if !f.s.sessionActive(digest(f.admin)) || f.s.adminHash() != checked {
		t.Fatal("failed persistence revoked valid access")
	}
	f.call(200, "POST", loginPath, "", object{"password": initial})
}

func TestQuickMissingAdminCredentialFailsClosed(t *testing.T) {
	f := quickFixture(t)
	if _, err := f.s.db.Exec("UPDATE settings SET data=json_remove(data,'$.AdminHash') WHERE id=?", defaultsKey); err != nil {
		t.Fatal(err)
	}
	f.s.Close()
	for _, finalized := range []bool{false, true} {
		f.opt.RequireInitialized = finalized
		if finalized {
			f.opt.AdminPassword = ""
		}
		s, err := New(f.opt, f.fake, f.fake)
		if err == nil {
			s.Close()
			t.Fatal("uninitialized stored password fell back to bootstrap")
		}
	}
}

func TestAdminPasswordLegacyAndRateLimit(t *testing.T) {
	old := setup(t)
	if request(old.adminAPI, "POST", passwordPath, old.admin, "", object{}).Code != 404 {
		t.Fatal("legacy installation exposed quick setup route")
	}
	f := quickFixture(t)
	for range 8 {
		f.call(400, "POST", passwordPath, f.admin, object{"new_password": "bad"})
	}
	f.call(429, "POST", passwordPath, f.admin, object{"current_password": f.opt.AdminPassword, "new_password": token(16)})
}
