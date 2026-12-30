package rooms

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"os"
	"path/filepath"
	"reflect"
	"time"

	"etrooms/internal/issuer"
	"etrooms/internal/policy"
	_ "modernc.org/sqlite"
)

// Only the embedded DTOs are used as HTTP responses. Private fields live in the
// local, service-owned SQLite database and never in the audit table.
type Room struct {
	ID          string           `json:"id"`
	Name        string           `json:"name"`
	Cover       string           `json:"cover,omitempty"`
	Kind        string           `json:"type"`
	Code        string           `json:"room_code,omitempty"`
	SelfJoin    bool             `json:"self_join"`
	CodeOnly    bool             `json:"code_only,omitempty"`
	NetworkName string           `json:"network_name"`
	Subnet      string           `json:"subnet"`
	Max         int              `json:"max_members"`
	Expires     *time.Time       `json:"expires_at"`
	Enabled     bool             `json:"enabled"`
	Services    []policy.Service `json:"services"`
	Rules       []policy.Rule    `json:"rules"`
	Created     time.Time        `json:"created_at"`
}
type room struct {
	Room
	Secret, PasswordHash string
	PeerURLs             []string
	Deleting             bool
	// A kick is scoped to this installation and this room. An explicit
	// administrator assignment clears it. Never expose this list to peers.
	Kicked     map[string]bool
	DrainUntil time.Time
}

func (r room) network() issuer.Network {
	return issuer.Network{ID: r.ID, Name: r.NetworkName, Secret: r.Secret, Peers: r.PeerURLs}
}
func (r room) expired(now time.Time) bool { return r.Expires != nil && !now.Before(*r.Expires) }
func (r room) active(now time.Time) bool  { return r.Enabled && !r.Deleting && !r.expired(now) }

type Device struct {
	ID       string     `json:"id"`
	Hostname string     `json:"hostname"`
	Platform string     `json:"platform"`
	Note     string     `json:"note"`
	Admin    bool       `json:"admin"`
	Blocked  bool       `json:"blocked"`
	Created  time.Time  `json:"created_at"`
	LastSeen *time.Time `json:"last_seen"`
}
type device struct {
	Device
	AccessHash, WebHash     string
	GuardHash               string `json:",omitempty"`
	AdminHash               string `json:",omitempty"`
	MustChangeAdminPassword bool   `json:",omitempty"`
	Revision                uint64
}
type Membership struct {
	RoomID     string `json:"room_id"`
	DeviceID   string `json:"device_id"`
	InstanceID string `json:"instance_id"`
	IP         string `json:"virtual_ip"`
	Role       string `json:"role"`
	Via        string `json:"joined_via"`
	Enabled    bool   `json:"enabled"`
}
type member struct {
	Membership
	GuardIP                  string `json:",omitempty"`
	ConfigVersion            uint64 // Client-facing changes, independent of credential renewals.
	CredentialID, PrivateKey string
	Deadline                 time.Time
	Stopping                 bool
}
type revocation struct {
	RoomID, DeviceID, IP string
}
type retiredInstance struct {
	DeviceID, Subnet string
}

type state struct {
	Rooms            map[string]room
	Devices          map[string]device
	Members          map[string]member
	Revokes          map[string]revocation
	Retired          map[string]bool
	RetiredInstances map[string]retiredInstance
	Settings         map[string]roomDefaults
}

func (s state) clone() state {
	// Entries are immutable. Replacements allocate new slices for rules and services.
	return state{maps.Clone(s.Rooms), maps.Clone(s.Devices), maps.Clone(s.Members), maps.Clone(s.Revokes), maps.Clone(s.Retired), maps.Clone(s.RetiredInstances), maps.Clone(s.Settings)}
}

type Audit struct {
	Seq    int64  `json:"id"`
	Time   string `json:"at"`
	Actor  string `json:"actor"`
	Action string `json:"action"`
	Target string `json:"target"`
}
type event struct{ actor, action, target string }

const schema = `
CREATE TABLE IF NOT EXISTS rooms(id TEXT PRIMARY KEY, data TEXT NOT NULL CHECK(json_valid(data)));
CREATE TABLE IF NOT EXISTS devices(id TEXT PRIMARY KEY, data TEXT NOT NULL CHECK(json_valid(data)));
CREATE TABLE IF NOT EXISTS memberships(id TEXT PRIMARY KEY, data TEXT NOT NULL CHECK(json_valid(data)));
CREATE TABLE IF NOT EXISTS revocations(id TEXT PRIMARY KEY, data TEXT NOT NULL CHECK(json_valid(data)));
CREATE TABLE IF NOT EXISTS retired_networks(id TEXT PRIMARY KEY, data TEXT NOT NULL CHECK(json_valid(data)));
CREATE TABLE IF NOT EXISTS retired_instances(id TEXT PRIMARY KEY, data TEXT NOT NULL CHECK(json_valid(data)));
CREATE TABLE IF NOT EXISTS settings(id TEXT PRIMARY KEY, data TEXT NOT NULL CHECK(json_valid(data)));
CREATE TABLE IF NOT EXISTS audit_log(id INTEGER PRIMARY KEY, at TEXT NOT NULL, actor TEXT NOT NULL,action TEXT NOT NULL,target TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS network_name ON rooms(json_extract(data,'$.network_name'));
CREATE UNIQUE INDEX IF NOT EXISTS room_code ON rooms(json_extract(data,'$.room_code'));
CREATE UNIQUE INDEX IF NOT EXISTS subnet ON rooms(json_extract(data,'$.subnet'));
CREATE UNIQUE INDEX IF NOT EXISTS instance_id ON memberships(json_extract(data,'$.instance_id'));
CREATE UNIQUE INDEX IF NOT EXISTS room_ip ON memberships(json_extract(data,'$.room_id'),json_extract(data,'$.virtual_ip'));
PRAGMA user_version=3;
`

func openStore(dir string) (*sql.DB, state, error) {
	var s state
	if err := os.MkdirAll(dir, 0700); err != nil {
		return nil, s, err
	}
	path := filepath.Join(dir, "rooms.db")
	f, err := os.OpenFile(path, os.O_RDWR|os.O_CREATE, 0600)
	if err != nil {
		return nil, s, err
	}
	f.Close()
	db, err := sql.Open("sqlite", path)
	if err != nil {
		return nil, s, err
	}
	db.SetMaxOpenConns(1)
	// Single daemon owns the in-memory working set. Fail on a second writer.
	ok := false
	defer func() {
		if !ok {
			db.Close()
		}
	}()
	if _, err = db.Exec("PRAGMA locking_mode=EXCLUSIVE; PRAGMA busy_timeout=1500; PRAGMA synchronous=FULL; PRAGMA secure_delete=ON;"); err != nil {
		return nil, s, err
	}
	var version int
	if err = db.QueryRow("PRAGMA user_version").Scan(&version); err != nil {
		return nil, s, err
	}
	if version > 3 {
		return nil, s, errors.New("database from newer et-rooms version")
	}
	if _, err = db.Exec(schema); err != nil {
		return nil, s, err
	}
	if s.Rooms, err = load[room](db, "rooms"); err != nil {
		return nil, s, err
	}
	if s.Devices, err = load[device](db, "devices"); err != nil {
		return nil, s, err
	}
	if s.Members, err = load[member](db, "memberships"); err != nil {
		return nil, s, err
	}
	if s.Revokes, err = load[revocation](db, "revocations"); err != nil {
		return nil, s, err
	}
	if s.Retired, err = load[bool](db, "retired_networks"); err != nil {
		return nil, s, err
	}
	if s.RetiredInstances, err = load[retiredInstance](db, "retired_instances"); err != nil {
		return nil, s, err
	}
	if s.Settings, err = load[roomDefaults](db, "settings"); err != nil {
		return nil, s, err
	}
	ok = true
	return db, s, nil
}
func load[T any](db *sql.DB, table string) (map[string]T, error) {
	rows, err := db.Query("SELECT id,data FROM " + table)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	items := make(map[string]T)
	for rows.Next() {
		var id string
		var raw []byte
		var obj T
		if err = rows.Scan(&id, &raw); err != nil {
			return nil, err
		}
		if err = json.Unmarshal(raw, &obj); err != nil {
			return nil, fmt.Errorf("invalid record in %s", table)
		}
		items[id] = obj
	}
	return items, rows.Err()
}
func syncTable[T any](tx *sql.Tx, table string, old, next map[string]T) error {
	for id := range old {
		if _, found := next[id]; !found {
			if _, err := tx.Exec("DELETE FROM "+table+" WHERE id=?", id); err != nil {
				return err
			}
		}
	}
	for id, v := range next {
		if before, ok := old[id]; ok && reflect.DeepEqual(before, v) {
			continue
		}
		b, err := json.Marshal(v)
		if err != nil {
			return err
		}
		if _, err = tx.Exec("INSERT INTO "+table+"(id,data) VALUES(?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data", id, string(b)); err != nil {
			return err
		}
	}
	return nil
}
func (s *Service) persist(next state, events []event) error {
	tx, err := s.db.Begin()
	if err != nil {
		return err
	}
	defer tx.Rollback()
	if err = syncTable(tx, "rooms", s.st.Rooms, next.Rooms); err != nil {
		return err
	}
	if err = syncTable(tx, "devices", s.st.Devices, next.Devices); err != nil {
		return err
	}
	if err = syncTable(tx, "memberships", s.st.Members, next.Members); err != nil {
		return err
	}
	if err = syncTable(tx, "revocations", s.st.Revokes, next.Revokes); err != nil {
		return err
	}
	if err = syncTable(tx, "retired_networks", s.st.Retired, next.Retired); err != nil {
		return err
	}
	if err = syncTable(tx, "retired_instances", s.st.RetiredInstances, next.RetiredInstances); err != nil {
		return err
	}
	if err = syncTable(tx, "settings", s.st.Settings, next.Settings); err != nil {
		return err
	}
	for _, v := range events {
		if _, err = tx.Exec("INSERT INTO audit_log(at,actor,action,target) VALUES(?,?,?,?)", time.Now().UTC().Format(time.RFC3339Nano), v.actor, v.action, v.target); err != nil {
			return err
		}
	}
	if err = tx.Commit(); err != nil {
		return err
	}
	s.st = next
	return nil
}
func (s *Service) audit(ctx context.Context) ([]Audit, error) {
	rows, err := s.db.QueryContext(ctx, "SELECT id,at,actor,action,target FROM audit_log ORDER BY id DESC LIMIT 200")
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []Audit{}
	for rows.Next() {
		var a Audit
		if err = rows.Scan(&a.Seq, &a.Time, &a.Actor, &a.Action, &a.Target); err != nil {
			return nil, err
		}
		out = append(out, a)
	}
	return out, rows.Err()
}
