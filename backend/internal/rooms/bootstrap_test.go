package rooms

import "testing"

func TestFirstDeploymentSettings(t *testing.T) {
	f := setup(t)
	f.s.Close()
	f.opt.RequireInitialized = true
	if s, err := New(f.opt, f.fake, f.fake); err == nil {
		s.Close()
		t.Fatal("fresh database after deployment must fail closed")
	}
	f.opt.RequireInitialized = false
	f.opt.InitialPool = "10.72.0.0/16"
	f.opt.InitialRegistrationPassword = token(14)
	f.open()
	if f.s.opt.InitialRegistrationPassword != "" || f.s.snapshot().subnetPool() != f.opt.InitialPool {
		t.Fatal("initial configuration was not consumed")
	}
	in := object{"hostname": "lab", "platform": "windows"}
	f.call(403, "POST", "/api/register", "", in)
	in["registration_password"] = f.opt.InitialRegistrationPassword
	f.call(201, "POST", "/api/register", "", in)
	f.call(200, "PATCH", "/api/admin/settings", f.admin, object{"registration_password": "", "subnet_pool": "10.73.0.0/16"})
	f.s.Close()
	f.opt.RequireInitialized = true
	f.open()
	if f.s.snapshot().registrationHash() != "" || f.s.snapshot().subnetPool() != "10.73.0.0/16" {
		t.Fatal("admin settings overwritten")
	}
	f.register()
}
