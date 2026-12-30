package rooms

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"etrooms/internal/etweb"
	"etrooms/internal/issuer"
)

type fakeNet struct {
	live                  map[string]map[string]etweb.Instance
	failRevoke, failIssue bool
	duringIssue           func()
	revoked               []string
}

func (f *fakeNet) Snapshot(context.Context) (map[string]map[string]etweb.Instance, error) {
	return f.live, nil
}
func (f *fakeNet) Ensure(context.Context, issuer.Network) error { return nil }
func (f *fakeNet) Stop(string)                                  {}
func (f *fakeNet) Revoke(_ context.Context, _ issuer.Network, id string) error {
	if f.failRevoke {
		return errors.New("offline")
	}
	f.revoked = append(f.revoked, id)
	return nil
}
func (f *fakeNet) Issue(_ context.Context, _ issuer.Network, id string, _ []string, _ time.Duration) (string, error) {
	if f.duringIssue != nil {
		f.duringIssue()
	}
	if f.failIssue {
		return "", errors.New("offline")
	}
	return "test-credential-" + id, nil
}

type fixture struct {
	*testing.T
	s                         *Service
	fake                      *fakeNet
	adminAPI, deviceAPI, hook http.Handler
	admin                     string
	opt                       Options
}

func setup(t *testing.T) *fixture {
	t.Helper()
	f := &fixture{T: t, fake: &fakeNet{live: map[string]map[string]etweb.Instance{}},
		opt: Options{Dir: t.TempDir(), AdminPassword: token(16), HookKey: token(24), Peers: []string{"tcp://127.0.0.1:20901"}, ConfigServer: "udp://127.0.0.1:20902", Lab: true}}
	f.open()
	t.Cleanup(func() { f.s.Close() })
	return f
}
func (f *fixture) open() {
	f.Helper()
	s, err := New(f.opt, f.fake, f.fake)
	if err != nil {
		f.Fatal(err)
	}
	f.s = s
	f.adminAPI = s.AdminAPI()
	f.deviceAPI = s.DeviceAPI()
	f.hook = s.Hooks(nil)
	f.admin = f.call(200, "POST", "/api/admin/login", "", object{"password": f.opt.AdminPassword})["token"].(string)
}
func request(h http.Handler, method, path, access, hook string, data any) *httptest.ResponseRecorder {
	b, _ := json.Marshal(data)
	req := httptest.NewRequest(method, path, bytes.NewReader(b))
	if access != "" {
		req.Header.Set("Authorization", "Bearer "+access)
	}
	if hook != "" {
		req.Header.Set("X-Internal-Auth", hook)
	}
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)
	return w
}
func (f *fixture) apiFor(path string) http.Handler {
	if strings.HasPrefix(path, "/api/admin/") {
		return f.adminAPI
	}
	return f.deviceAPI
}
func (f *fixture) call(want int, method, path, access string, data any) object {
	f.Helper()
	w := request(f.apiFor(path), method, path, access, "", data)
	if w.Code != want {
		f.Fatalf("%s %s got %d, expected %d", method, path, w.Code, want)
	}
	var v object
	if w.Body.Len() != 0 && json.Unmarshal(w.Body.Bytes(), &v) != nil {
		f.Fatal("invalid JSON object")
	}
	return v
}

type installation struct{ id, access, web string }

func (f *fixture) register() installation {
	d := f.call(201, "POST", "/api/register", "", object{"hostname": "test", "platform": "windows"})
	return installation{d["device_id"].(string), d["token"].(string), strings.TrimPrefix(d["config_server"].(string), f.opt.ConfigServer+"/")}
}
func (f *fixture) create(input object) string {
	input["name"] = "test"
	return f.call(201, "POST", "/api/admin/rooms", f.admin, input)["id"].(string)
}
func path(id string) string            { return "/api/admin/rooms/" + id }
func memberPath(id, did string) string { return path(id) + "/members/" + did }
func (f *fixture) assign(rid string, d installation, role string) {
	f.Helper()
	f.call(202, "PUT", memberPath(rid, d.id), f.admin, object{"role": role})
}
func (f *fixture) sync(id string) {
	f.Helper()
	if err := f.s.reconcile(f.Context(), id); err != nil {
		f.Fatal(err)
	}
}
func (f *fixture) configs(d installation, n int) string {
	f.Helper()
	w := request(f.hook, "POST", "/validate-token", "", f.opt.HookKey, object{"machine_id": d.id, "token": d.web, "version": "2.6.4"})
	var reply struct {
		Valid    bool     `json:"valid"`
		Items    []object `json:"managed_network_configs"`
		Revision string   `json:"config_revision"`
	}
	if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &reply) != nil || reply.Valid != (n >= 0) || reply.Items == nil || len(reply.Items) != max(0, n) {
		f.Fatalf("unexpected webhook result, expected %d configs, got %d", n, len(reply.Items))
	}
	if strings.Contains(w.Body.String(), "network_secret") || reply.Revision == "" {
		f.Fatal("invalid output or room secret exposed")
	}
	return reply.Revision
}
func TestAuthSeparation(t *testing.T) {
	f := setup(t)
	a, b := f.register(), f.register()
	f.call(401, "GET", "/api/admin/rooms", a.access, nil)
	f.call(401, "GET", "/api/my-rooms?device_id="+a.id, "", nil)
	f.call(401, "GET", "/api/my-rooms", f.admin, nil)
	f.call(400, "POST", "/api/register", "", object{"hostname": "wrong", "platform": "win", "admin": true})
	f.call(400, "POST", "/api/join", a.access, object{"device_id": b.id})
	if w := request(f.hook, "POST", "/validate-token", "", "", object{}); w.Code != 403 {
		t.Fatal("no hook authentication")
	}
	for _, api := range []http.Handler{f.adminAPI, f.deviceAPI} {
		if w := request(api, "POST", "/validate-token", "", f.opt.HookKey, object{}); w.Code != 404 {
			t.Fatal("hook on public port")
		}
	}
	f.configs(a, 0)
	b.web = a.web
	f.configs(b, -1)
	rid := f.create(object{"type": "admin"})
	if f.s.snapshot().Rooms[rid].Code != "" {
		t.Fatal("admin room code set")
	}
	f.call(403, "PUT", memberPath(rid, a.id), f.admin, object{})
	f.call(400, "PATCH", path(rid), f.admin, object{"password": "strong-test"})
	f.call(200, "PATCH", "/api/admin/devices/"+a.id, f.admin, object{"admin": true, "note": "desktop"})
	f.assign(rid, a, "owner")
	f.sync(rid)
	f.configs(a, 1)
	f.call(200, "PATCH", "/api/admin/devices/"+a.id, f.admin, object{"blocked": true})
	f.call(403, "GET", "/api/my-rooms", a.access, nil)
	f.configs(a, 0)
	f.sync(rid)
	if len(f.fake.revoked) != 1 {
		t.Fatal("blocked device grant was not revoked")
	}
	f.call(204, "POST", "/api/admin/logout", f.admin, nil)
	f.call(401, "GET", "/api/admin/rooms", f.admin, nil)
	for i := 0; i < 7; i++ {
		f.call(401, "POST", "/api/admin/login", "", object{"password": strings.Repeat("x", 73)})
	}
	f.call(429, "POST", "/api/admin/login", "", object{"password": f.opt.AdminPassword})
}
func TestPasswordChangeKickAndAudit(t *testing.T) {
	f := setup(t)
	a, b := f.register(), f.register()
	password := token(10)
	id := f.create(object{"password": password})
	r := f.s.snapshot().Rooms[id]
	join := object{"room_code": r.Code, "password": password}
	f.call(202, "POST", "/api/join", a.access, join)
	f.sync(id)
	revision := f.configs(a, 1)
	before := f.s.snapshot().Members[key(id, a.id)]
	f.call(200, "PATCH", path(id), f.admin, object{"password": "changed-password"})
	f.call(403, "POST", "/api/join", b.access, join)
	if revision != f.configs(a, 1) {
		t.Fatal("password edit disturbed existing grant")
	}
	for _, endpoint := range []string{"/api/admin/rooms", "/api/admin/devices", path(id), "/api/admin/audit", "/api/my-rooms"} {
		access := f.admin
		if endpoint == "/api/my-rooms" {
			access = a.access
		}
		w := request(f.apiFor(endpoint), "GET", endpoint, access, "", nil)
		if w.Code != 200 {
			t.Fatalf("failed: %s", endpoint)
		}
		for _, s := range []string{password, r.Secret, r.PasswordHash, a.access, a.web, before.PrivateKey, f.opt.AdminPassword, "changed-password"} {
			if strings.Contains(w.Body.String(), s) {
				t.Fatalf("secret leaked via %s", endpoint)
			}
		}
	}
	f.call(202, "DELETE", memberPath(id, a.id), f.admin, nil)
	f.sync(id)
	join["password"] = "changed-password"
	f.call(403, "POST", "/api/join", a.access, join)
	f.assign(id, a, "member")
	f.sync(id)
	if before.CredentialID == f.s.snapshot().Members[key(id, a.id)].CredentialID {
		t.Fatal("old credential reused")
	}
	f.call(200, "PATCH", path(id), f.admin, object{"password": ""})
	f.call(403, "POST", "/api/join", b.access, join)
}
func TestCapacityAndConcurrentAssignments(t *testing.T) {
	f := setup(t)
	id := f.create(object{"max_members": 4})
	var wg sync.WaitGroup
	codes := make(chan int, 14)
	for i := 0; i < 14; i++ {
		d := f.register()
		wg.Go(func() {
			codes <- request(f.adminAPI, "PUT", memberPath(id, d.id), f.admin, "", object{"role": "member"}).Code
		})
	}
	wg.Wait()
	close(codes)
	accepted := 0
	for c := range codes {
		if c == 202 {
			accepted++
		} else if c != 409 {
			t.Fatalf("unexpected code %d", c)
		}
	}
	seen := map[string]bool{}
	for _, m := range f.s.snapshot().roomMembers(id) {
		if seen[m.IP] {
			t.Fatal("duplicate IP")
		}
		seen[m.IP] = true
	}
	if accepted != 4 || len(seen) != 4 {
		t.Fatal("capacity exceeded")
	}
	f.call(400, "PATCH", path(id), f.admin, object{"max_members": 2})
}
func TestRevokeRetrySurvivesRestart(t *testing.T) {
	f := setup(t)
	a := f.register()
	x, y := f.create(object{}), f.create(object{})
	for _, id := range []string{x, y} {
		f.assign(id, a, "member")
		f.sync(id)
	}
	f.configs(a, 2)
	old := f.s.snapshot().Members[key(y, a.id)]
	f.call(202, "DELETE", memberPath(x, a.id), f.admin, nil)
	f.fake.failRevoke = true
	if f.s.reconcile(t.Context(), x) == nil {
		t.Fatal("reported success without issuer")
	}
	f.configs(a, 1)
	if err := f.s.Close(); err != nil {
		t.Fatal(err)
	}
	f.open()
	st := f.s.snapshot()
	if st.pending(x) != 1 || st.Members[key(y, a.id)] != old {
		t.Fatal("lost pending revoke or unaffected grant on restart")
	}
	f.configs(a, 1)
	f.fake.failRevoke = false
	f.sync(x)
	if len(f.fake.revoked) != 1 || f.s.snapshot().pending(x) != 0 {
		t.Fatal("failed to resume revoke")
	}
	f.call(200, "GET", "/api/my-rooms", a.access, nil)
}
func TestKickRacingWithIssue(t *testing.T) {
	f := setup(t)
	d := f.register()
	id := f.create(object{})
	f.assign(id, d, "member")
	f.fake.duringIssue = func() { f.call(202, "DELETE", memberPath(id, d.id), f.admin, nil) }
	f.sync(id)
	f.configs(d, 0)
	if f.s.snapshot().pending(id) != 1 {
		t.Fatal("untracked credential")
	}
	f.sync(id)
	if len(f.fake.revoked) != 1 {
		t.Fatal("missed late issuance")
	}
}
func TestACLAndRoleChangesWaitForConfirmedStop(t *testing.T) {
	f := setup(t)
	id := f.create(object{"type": "isolated"})
	a, b := f.register(), f.register()
	f.assign(id, a, "owner")
	f.assign(id, b, "member")
	f.sync(id)
	orig := f.s.snapshot().Members[key(id, a.id)]
	rule := object{"source_id": b.id, "target_id": a.id, "protocol": "tcp", "port": 445, "action": "allow"}
	f.call(200, "PATCH", path(id), f.admin, object{"rules": []object{rule}})
	f.configs(a, 0)
	f.configs(b, 1)
	f.call(400, "PUT", memberPath(id, b.id), f.admin, object{"role": "observer"})
	f.fake.live[a.id] = nil
	f.s.observe(t.Context())
	f.configs(a, 0)
	f.fake.live[a.id] = map[string]etweb.Instance{orig.InstanceID: {IPv4: orig.IP}}
	f.s.observe(t.Context())
	f.configs(a, 0)
	f.fake.live[a.id] = map[string]etweb.Instance{}
	f.s.observe(t.Context())
	f.configs(a, 1)
	if orig.CredentialID != f.s.snapshot().Members[key(id, a.id)].CredentialID {
		t.Fatal("ACL edit should preserve credentials")
	}
	f.assign(id, a, "member")
	f.sync(id)
	f.configs(a, 0)
	f.s.observe(t.Context())
	f.sync(id)
	f.configs(a, 1)
	next := f.s.snapshot().Members[key(id, a.id)]
	if !slices.Contains(f.fake.revoked, orig.CredentialID) || orig.CredentialID == next.CredentialID || orig.IP != next.IP {
		t.Fatal("role change failed to rotate credential or changed IP")
	}
}
func TestShortenRoomAndExpire(t *testing.T) {
	f := setup(t)
	a := f.register()
	id := f.create(object{})
	f.assign(id, a, "member")
	f.sync(id)
	f.configs(a, 1)
	limit := time.Now().UTC().Add(5 * time.Minute)
	f.call(200, "PATCH", path(id), f.admin, object{"expires_at": limit})
	f.configs(a, 0)
	f.fake.live[a.id] = map[string]etweb.Instance{}
	f.s.observe(t.Context())
	f.sync(id)
	m := f.s.snapshot().Members[key(id, a.id)]
	if !m.Deadline.Equal(limit) || len(f.fake.revoked) != 1 {
		t.Fatal("credential outlives shortened deadline")
	}
	f.configs(a, 1)
	if err := f.s.expire(limit); err != nil {
		t.Fatal(err)
	}
	f.configs(a, 0)
	f.sync(id)
	if len(f.fake.revoked) != 2 || !f.s.snapshot().Rooms[id].Deleting || f.s.status[id] != "draining" {
		t.Fatal("expected cleanup with drain period")
	}
}
func TestRetryAndRenewal(t *testing.T) {
	f := setup(t)
	d := f.register()
	id := f.create(object{})
	f.assign(id, d, "member")
	f.fake.failIssue = true
	if f.s.reconcile(t.Context(), id) == nil {
		t.Fatal("issue succeeded unexpectedly")
	}
	k := key(id, d.id)
	ticket := f.s.snapshot().Members[k]
	f.configs(d, 0)
	f.fake.failIssue = false
	f.sync(id)
	f.configs(d, 1)
	if ticket.CredentialID == "" || ticket.CredentialID != f.s.snapshot().Members[k].CredentialID {
		t.Fatal("retry used a new ID")
	}
	if err := f.s.expire(ticket.Deadline.Add(-time.Minute)); err != nil {
		t.Fatal(err)
	}
	f.fake.live[d.id] = map[string]etweb.Instance{}
	f.s.observe(t.Context())
	f.sync(id)
	f.configs(d, 1)
	if f.s.snapshot().Members[k].CredentialID == ticket.CredentialID || len(f.fake.revoked) != 1 {
		t.Fatal("renewal failed")
	}
	if f.mine(d, "approved", 1)[id].ConfigVersion != 1 {
		t.Fatal("automatic renewal incorrectly signaled an administrator change")
	}
}
func TestReservedSubnet(t *testing.T) {
	st := state{Rooms: map[string]room{}}
	for i := 1; i <= 126; i++ {
		room, err := st.newRoom(nil)
		if err != nil {
			t.Fatal(err)
		}
		if room.Subnet == "10.84.126.0/24" {
			t.Fatal("reserved subnet was assigned")
		}
		st.Rooms[fmt.Sprint(i)] = room
	}
}
func TestTrustedProxy(t *testing.T) {
	f := setup(t)
	r := httptest.NewRequest("POST", "/", nil)
	r.RemoteAddr = "127.0.0.1:5000"
	r.Header.Set("X-Real-IP", "192.0.2.1")
	if f.s.ipOf(r) != "127.0.0.1" {
		t.Fatal("trust should default off")
	}
	f.s.opt.TrustProxyIP = true
	if f.s.ipOf(r) != "192.0.2.1" {
		t.Fatal("did not read proxy address")
	}
	r.Header.Add("X-Real-IP", "192.0.2.2")
	if f.s.ipOf(r) != "127.0.0.1" {
		t.Fatal("trusted duplicate address")
	}
}
func TestDeleteAndRollback(t *testing.T) {
	f := setup(t)
	d := f.register()
	id := f.create(object{"type": "isolated", "services": []object{{"port": 25565, "protocol": "tcp"}}})
	f.assign(id, d, "owner")
	f.sync(id)
	f.call(400, "PATCH", path(id), f.admin, object{"rules": []object{{"source_id": "absent", "target_id": d.id, "protocol": "tcp", "port": 123, "action": "allow"}}})
	f.configs(d, 1)
	f.call(202, "DELETE", path(id), f.admin, nil)
	f.configs(d, 0)
	f.sync(id)
	if f.s.status[id] != "draining" {
		t.Fatal("missing drain")
	}
	if err := f.s.update(func(st state) ([]event, error) {
		r := st.Rooms[id]
		r.DrainUntil = time.Now().Add(-time.Second)
		st.Rooms[id] = r
		return nil, nil
	}); err != nil {
		t.Fatal(err)
	}
	f.sync(id)
	f.call(404, "GET", path(id), f.admin, nil)
	if len(f.call(200, "GET", "/api/admin/relay-networks", f.admin, nil)["networks"].([]any)) != 0 {
		t.Fatal("retained deleted network")
	}
}
func TestPreapprovedNetworkPool(t *testing.T) {
	f := setup(t)
	f.s.opt.NetworkPool = []string{"room-" + token(16)}
	first := f.create(object{})
	if f.s.snapshot().Rooms[first].NetworkName != f.s.opt.NetworkPool[0] {
		t.Fatal("room did not reserve name")
	}
	f.call(409, "POST", "/api/admin/rooms", f.admin, object{"name": "extra"})
	f.call(202, "DELETE", path(first), f.admin, nil)
	f.sync(first)
	f.opt.NetworkPool = f.s.opt.NetworkPool
	if err := f.s.Close(); err != nil {
		t.Fatal(err)
	}
	f.open()
	f.call(409, "POST", "/api/admin/rooms", f.admin, object{"name": "cannot reuse"})
	f.s.opt.NetworkPool = append(f.s.opt.NetworkPool, "room-"+token(16))
	other := f.create(object{})
	if f.s.snapshot().Rooms[other].NetworkName != f.s.opt.NetworkPool[1] {
		t.Fatal("retired network name reused")
	}
}

func TestRetiredInstanceQuarantinesSubnet(t *testing.T) {
	f := setup(t)
	d := f.register()
	first := f.create(object{})
	f.assign(first, d, "owner")
	f.sync(first)
	original := f.s.snapshot().Rooms[first]
	old := f.s.snapshot().Members[key(first, d.id)]
	f.fake.live[d.id] = map[string]etweb.Instance{old.InstanceID: {IPv4: old.IP}}
	f.s.observe(t.Context())
	f.call(202, "DELETE", path(first), f.admin, nil)
	f.configs(d, 0)
	f.sync(first)
	if err := f.s.update(func(st state) ([]event, error) {
		r := st.Rooms[first]
		r.DrainUntil = time.Now().Add(-time.Second)
		st.Rooms[first] = r
		return nil, nil
	}); err != nil {
		t.Fatal(err)
	}
	f.sync(first)
	if err := f.s.Close(); err != nil {
		t.Fatal(err)
	}
	f.open()
	// An old client still has the adapter; the quarantine survives a reboot.
	f.s.observe(t.Context())
	second := f.create(object{})
	if r := f.s.snapshot().Rooms[second]; r.Subnet == original.Subnet {
		t.Fatal("reused live retired subnet")
	}
	f.fake.live[d.id] = nil
	f.s.observe(t.Context())
	if _, ok := f.s.snapshot().RetiredInstances[old.InstanceID]; !ok {
		t.Fatal("absent snapshot released quarantine")
	}
	f.fake.live[d.id] = map[string]etweb.Instance{}
	f.s.observe(t.Context())
	if _, ok := f.s.snapshot().RetiredInstances[old.InstanceID]; ok {
		t.Fatal("confirmed stop did not release quarantine")
	}
	third := f.create(object{})
	if r := f.s.snapshot().Rooms[third]; r.Subnet != original.Subnet {
		t.Fatal("safe subnet not reusable")
	}
}

func TestUnassignedAddressIsNotRunning(t *testing.T) {
	f := setup(t)
	d := f.register()
	id := f.create(object{})
	f.assign(id, d, "owner")
	f.sync(id)
	m := f.s.snapshot().Members[key(id, d.id)]
	f.fake.live[d.id] = map[string]etweb.Instance{m.InstanceID: {IPv4: ""}}
	f.s.observe(t.Context())
	if got := f.mine(d, "approved", 1)[id]; got.Status != "ip_unassigned" || got.OnlineMembers != 0 {
		t.Fatal("empty address treated as connected")
	}
	f.fake.live[d.id][m.InstanceID] = etweb.Instance{IPv4: "10.126.126.1"}
	f.s.observe(t.Context())
	if got := f.mine(d, "approved", 1)[id]; got.Status != "ip_mismatch" || got.OnlineMembers != 0 {
		t.Fatal("mismatch not detected")
	}
	f.fake.live[d.id][m.InstanceID] = etweb.Instance{IPv4: m.IP}
	f.s.observe(t.Context())
	if got := f.mine(d, "approved", 1)[id]; got.Status != "running" || got.OnlineMembers != 1 {
		t.Fatal("exact IP not accepted")
	}
}
