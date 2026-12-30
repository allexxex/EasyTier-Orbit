package rooms

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"database/sql"
	"encoding/hex"
	"errors"
	"fmt"
	"maps"
	"math/big"
	"reflect"
	"slices"
	"strings"
	"sync"
	"time"

	"etrooms/internal/etweb"
	"etrooms/internal/issuer"
	"etrooms/internal/policy"
	"github.com/google/uuid"
	"golang.org/x/crypto/bcrypt"
)

type Signer interface {
	Ensure(context.Context, issuer.Network) error
	Issue(context.Context, issuer.Network, string, []string, time.Duration) (string, error)
	Revoke(context.Context, issuer.Network, string) error
	Stop(string)
}
type Monitor interface {
	Snapshot(context.Context) (map[string]map[string]etweb.Instance, error)
}
type Options struct {
	Dir, AdminPassword, HookKey, ConfigServer string
	InitialRegistrationPassword, InitialPool  string
	RequireInitialized                        bool
	Peers                                     []string
	RelayTransport                            RelayTransport
	NetworkPool                               []string
	Lab                                       bool
	Quick                                     bool
	TrustProxyIP                              bool
	TTL                                       time.Duration
}
type Service struct {
	opt                Options
	legacyPasswordHash string
	db                 *sql.DB
	signer             Signer
	web                Monitor
	mu                 sync.RWMutex
	st                 state
	live               map[string]map[string]etweb.Instance
	lastPoll           time.Time
	status             map[string]string
	active             map[string]bool
	wake               chan struct{}
	authMu             sync.Mutex
	sessions           map[string]adminSession
	hubUpdateCall      func(hubUpdateRequest) error
	hubUpdateAvailable func() bool
	limits             map[string]window
	mesh               relayMesh
	tickets            map[string]relayTicket // Guarded by mu, never stored on disk.
}
type problem struct {
	code int
	msg  string
}

func (e *problem) Error() string { return e.msg }
func bad(msg string) error       { return &problem{400, msg} }

var (
	missing      = &problem{404, "not_found"}
	forbidden    = &problem{403, "forbidden"}
	unauthorized = &problem{401, "unauthorized"}
	conflict     = &problem{409, "conflict"}
)

func token(n int) string     { b := make([]byte, n); rand.Read(b); return hex.EncodeToString(b) }
func digest(s string) string { v := sha256.Sum256([]byte(s)); return hex.EncodeToString(v[:]) }
func matches(a, b string) bool {
	return a != "" && subtle.ConstantTimeCompare([]byte(a), []byte(b)) == 1
}
func newCode() string {
	const chars = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
	b := make([]byte, 6)
	for i := range b {
		n, err := rand.Int(rand.Reader, big.NewInt(int64(len(chars))))
		if err != nil {
			panic(err)
		}
		b[i] = chars[n.Int64()]
	}
	return string(b)
}
func New(o Options, signer Signer, web Monitor) (*Service, error) {
	if o.RelayTransport == "" {
		o.RelayTransport = "dual"
	}
	if !o.RelayTransport.Valid() {
		return nil, bad("invalid_relay_transport")
	}
	fromStore := o.Quick && o.RequireInitialized && o.AdminPassword == ""
	if !fromStore && len(o.AdminPassword) < 12 || len(o.AdminPassword) > 72 || len(o.HookKey) < 32 || o.AdminPassword == o.HookKey || o.Dir == "" || signer == nil || web == nil {
		return nil, errors.New("invalid settings or missing secrets")
	}
	if o.Quick {
		if o.Lab || !o.TrustProxyIP || len(o.Peers) != 0 || o.ConfigServer != "" {
			return nil, errors.New("invalid standalone hub settings")
		}
	} else if len(o.Peers) == 0 || o.ConfigServer == "" {
		return nil, errors.New("missing relay or configuration server")
	}
	if o.TTL == 0 {
		o.TTL = 24 * time.Hour
	}
	if o.TTL < 5*time.Minute || o.TTL > 30*24*time.Hour {
		return nil, errors.New("credential TTL must be between 5m and 720h")
	}
	seen := map[string]bool{}
	for _, name := range o.NetworkPool {
		suffix, ok := strings.CutPrefix(name, "room-")
		if _, err := hex.DecodeString(suffix); !ok || err != nil || len(suffix) != 32 || seen[name] || name != strings.ToLower(name) {
			return nil, errors.New("ROOMS_NETWORK_POOL requires unique room- names with 32 lowercase hex digits")
		}
		seen[name] = true
	}
	var mesh relayMesh
	if o.Quick {
		var err error
		mesh, err = loadMesh(o.NetworkPool)
		if err != nil {
			return nil, err
		}
	}
	var pwd []byte
	if !o.Quick {
		var err error
		pwd, err = bcrypt.GenerateFromPassword([]byte(o.AdminPassword), bcrypt.DefaultCost)
		if err != nil {
			return nil, err
		}
		o.AdminPassword = ""
	}
	o.Peers = slices.Clone(o.Peers)
	db, st, err := openStore(o.Dir)
	if err != nil {
		return nil, err
	}
	s := &Service{opt: o, legacyPasswordHash: string(pwd), db: db, st: st, signer: signer, web: web, wake: make(chan struct{}, 1), sessions: map[string]adminSession{}, limits: map[string]window{}, status: map[string]string{}, active: map[string]bool{}}
	if o.Quick {
		s.hubUpdateCall = localHubUpdate
		s.hubUpdateAvailable = localHubUpdateAvailable
		s.mesh, s.tickets = mesh, make(map[string]relayTicket)
	}
	if err = s.initDefaults(); err != nil {
		db.Close()
		return nil, err
	}
	return s, nil
}
func (s *Service) Close() error { return s.db.Close() }
func (s *Service) signal() {
	select {
	case s.wake <- struct{}{}:
	default:
	}
}
func (s *Service) snapshot() state { s.mu.RLock(); defer s.mu.RUnlock(); return s.st }
func (s *Service) update(fn func(state) ([]event, error)) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	next := s.st.clone()
	events, err := fn(next)
	if err != nil {
		return err
	}
	next.prepare(s.st, time.Now().UTC())
	if len(events) == 0 && reflect.DeepEqual(s.st, next) {
		return nil
	}
	invalidate := s.opt.Quick && (!slices.Equal(s.defaultPeers(next), s.defaultPeers(s.st)) ||
		next.Settings[defaultsKey].DeviceURL != s.st.Settings[defaultsKey].DeviceURL)
	if err = s.persist(next, events); err != nil {
		return err
	}
	// Persist first, then invalidate the affected administrator sessions.
	// Lock order is mu -> authMu, shared with the credential-change path.
	s.authMu.Lock()
	for key, grant := range s.sessions {
		if grant.DeviceID != "" {
			d := next.Devices[grant.DeviceID]
			if !d.Admin || d.Blocked || d.AdminHash != grant.Hash || d.MustChangeAdminPassword != grant.Restricted {
				delete(s.sessions, key)
			}
		}
	}
	s.authMu.Unlock()
	if invalidate {
		clear(s.tickets)
	}
	if len(events) > 0 {
		s.signal()
	}
	return nil
}
func key(rid, did string) string { return rid + "/" + did }
func (st state) identity(m member) policy.Member {
	return policy.Member{DeviceID: m.DeviceID, Role: m.Role, Admin: st.Devices[m.DeviceID].Admin}
}
func (st state) acl(m member) map[string]any {
	r := st.Rooms[m.RoomID]
	return policy.ACL(r.Kind, r.Services, r.Rules, st.identity(m))
}
func (st state) eligible(m member, now time.Time) bool {
	r, ok := st.Rooms[m.RoomID]
	d, found := st.Devices[m.DeviceID]
	return ok && found && m.Enabled && !d.Blocked && r.active(now) && (r.Kind != "admin" || d.Admin)
}
func (st state) ready(m member, now time.Time) bool {
	return st.eligible(m, now) && !m.Stopping && m.PrivateKey != "" && m.Deadline.After(now)
}
func (st state) revoke(m member) {
	if m.CredentialID != "" {
		st.Revokes[m.CredentialID] = revocation{m.RoomID, m.DeviceID, m.IP}
	}
}

// Every authorization change and its durable revocation intent commit together.
// Stopping suppresses a config until a later REST poll observes it absent.
func (st state) prepare(old state, now time.Time) {
	changed := map[string]bool{}
	for k, prev := range old.Members {
		cur, ok := st.Members[k]
		if !ok {
			st.revoke(prev)
			// Revocation protects access but does not prove that a former client
			// has actually removed its Windows TUN. Quarantine the subnet until
			// a later, valid snapshot confirms this instance is gone.
			if prev.PrivateKey != "" || prev.CredentialID != "" || prev.Stopping {
				st.RetiredInstances[prev.InstanceID] = retiredInstance{prev.DeviceID, old.Rooms[prev.RoomID].Subnet}
			}
			changed[prev.DeviceID] = true
			continue
		}
		before, after := old.Rooms[prev.RoomID], st.Rooms[cur.RoomID]
		// Re-enabling a room or replacing an instance requires a fresh check.
		if !st.eligible(cur, now) || cur.InstanceID != prev.InstanceID || cur.IP != prev.IP {
			cur.GuardIP = ""
		}
		end := after.Expires
		shortened := end != nil && prev.Deadline.After(*end)
		identityChanged := old.identity(prev) != st.identity(cur)
		aclChanged := !reflect.DeepEqual(before.Room, after.Room) && !reflect.DeepEqual(old.acl(prev), st.acl(cur))
		rotate := shortened || !st.eligible(cur, now) || identityChanged || cur.CredentialID != prev.CredentialID
		if rotate && prev.CredentialID != "" {
			st.revoke(prev)
			cur.PrivateKey = ""
			cur.CredentialID = ""
			cur.Deadline = time.Time{}
		}
		if prev.PrivateKey != "" && !prev.Stopping && (rotate || aclChanged) {
			cur.Stopping = true
		}
		if cur != prev {
			changed[cur.DeviceID] = true
		}
		// Do not restart the core for presentation-only changes. Nor should
		// an automatic renewal look like an administrator changing the room.
		if identityChanged || aclChanged || before.Name != after.Name || before.Kind != after.Kind ||
			before.Cover != after.Cover || before.Enabled != after.Enabled || !reflect.DeepEqual(before.Expires, end) {
			cur.ConfigVersion++
		}
		st.Members[k] = cur
	}
	for k, m := range st.Members {
		if _, ok := old.Members[k]; !ok {
			m.ConfigVersion = 1
			st.Members[k] = m
			changed[m.DeviceID] = true
		}
	}
	for id := range changed {
		d := st.Devices[id]
		d.Revision++
		st.Devices[id] = d
	}
}
func (st state) drop(rid, did string) {
	delete(st.Members, key(rid, did))
	r := st.Rooms[rid]
	r.Rules = slices.DeleteFunc(slices.Clone(r.Rules), func(rule policy.Rule) bool { return rule.SourceID == did || rule.TargetID == did })
	st.Rooms[rid] = r
}
func (st state) removeRoom(id string) {
	r := st.Rooms[id]
	r.Deleting = true
	r.Enabled = false
	r.PasswordHash = ""
	r.SelfJoin = false
	r.CodeOnly = false
	r.Rules = nil
	st.Rooms[id] = r
	for k, m := range st.Members {
		if m.RoomID == id {
			delete(st.Members, k)
		}
	}
}
func (st state) findRoom(id string) (room, error) {
	r, ok := st.Rooms[id]
	if !ok || r.Deleting || r.expired(time.Now()) {
		return room{}, missing
	}
	return r, nil
}
func (st state) pending(rid string) int {
	n := 0
	for _, j := range st.Revokes {
		if j.RoomID == rid {
			n++
		}
	}
	return n
}
func (st state) roomMembers(id string) []member {
	var list []member
	for _, k := range slices.Sorted(maps.Keys(st.Members)) {
		m := st.Members[k]
		if m.RoomID == id {
			list = append(list, m)
		}
	}
	return list
}
func (st state) assign(r room, did, role, via string) error {
	d, ok := st.Devices[did]
	if !ok {
		return missing
	}
	if d.Blocked || !r.active(time.Now()) || r.Kind == "admin" && !d.Admin {
		return forbidden
	}
	if r.Kicked[did] {
		if via != "drag" {
			return forbidden
		}
		r.Kicked = maps.Clone(r.Kicked)
		delete(r.Kicked, did)
		st.Rooms[r.ID] = r
	}
	if role != "member" && role != "owner" && role != "observer" || role == "observer" && d.Admin {
		return bad("invalid_role")
	}
	k := key(r.ID, did)
	if m, found := st.Members[k]; found {
		if via == "code" {
			return nil
		}
		m.Role = role
		st.Members[k] = m
		return st.validateRules(r)
	}
	list := st.roomMembers(r.ID)
	if len(list) >= r.Max {
		return &problem{409, "room_full"}
	}
	used := map[string]bool{}
	for _, m := range list {
		used[m.IP] = true
	}
	for _, j := range st.Revokes {
		if j.RoomID == r.ID {
			used[j.IP] = true
			if j.DeviceID == did {
				return &problem{409, "revocation_pending"}
			}
		}
	}
	prefix := strings.TrimSuffix(r.Subnet, "0/24")
	for i := 1; i <= 254; i++ {
		ip := fmt.Sprintf("%s%d", prefix, i)
		if used[ip] {
			continue
		}
		st.Members[k] = member{Membership: Membership{RoomID: r.ID, DeviceID: did, Role: role, Via: via, IP: ip, InstanceID: uuid.NewString(), Enabled: true}}
		return nil
	}
	return conflict
}
func (st state) validateRules(r room) error {
	if err := policy.Validate(r.Kind, r.Services, r.Rules); err != nil {
		return bad("invalid_policy")
	}
	for _, rule := range r.Rules {
		src, ok := st.Members[key(r.ID, rule.SourceID)]
		dst, found := st.Members[key(r.ID, rule.TargetID)]
		if !ok || !found || src.DeviceID == dst.DeviceID || rule.Action == "allow" && (src.Role == "observer" || dst.Role == "observer") {
			return bad("invalid_rule_members")
		}
	}
	return nil
}
