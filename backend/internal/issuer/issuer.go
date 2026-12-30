// Package issuer owns one EasyTier Secure Mode authority per active room.
// The CLI and the core run in separate, minimal environments. Their diagnostics
// can contain keys, so errors never include command output or environment data.
package issuer

import (
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"net"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"sync"
	"time"
)

type Options struct {
	Core, CLI, Dir string
	Peers          []string
	// The standalone hub can start before an administrator adds its first
	// relay. In this mode each room must provide its own validated snapshot.
	PerRoomOnly bool
	// Map only the co-located relay's advertised address to its local socket.
	// Device snapshots must continue to contain the advertised NAT address.
	LocalRelay string
	LocalPort  uint16
}

func (o Options) dialPeers(peers []string) []string {
	if o.LocalRelay == "" {
		return peers
	}
	out := slices.Clone(peers)
	for i, raw := range out {
		u, err := ParsePeer(raw)
		if err == nil && u.Host == o.LocalRelay && u.RawQuery == "" {
			out[i] = u.Scheme + "://127.0.0.1:" + strconv.Itoa(int(o.LocalPort))
		}
	}
	return out
}

type Network struct {
	ID, Name, Secret string
	Peers            []string // Immutable per-room snapshot. Empty uses the manager defaults.
}

var (
	errInvalid    = errors.New("issuer: invalid argument")
	errClosed     = errors.New("issuer: stopped")
	errStorage    = errors.New("issuer: private state unavailable")
	errRPC        = errors.New("issuer: EasyTier RPC unavailable")
	errCredential = errors.New("issuer: credential was not confirmed")
	uuid          = regexp.MustCompile("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
	label         = regexp.MustCompile("^[a-zA-Z0-9_][a-zA-Z0-9_.:-]{0,127}$")
)

type Manager struct {
	opts         Options
	mu           sync.Mutex
	rooms        map[string]*room
	closed       bool
	omitDefaults bool // The verified 2.7.x CLI omits protobuf default fields.
}
type room struct {
	// A channel makes the per-room lock cancellation-aware during slow starts.
	gate chan struct{}
	life context.Context
	stop context.CancelFunc
	core *process
}

// ParsePeer checks each URL before passing it as an argument to easytier-core.
func ParsePeer(raw string) (*url.URL, error) {
	u, e := url.Parse(raw)
	if e != nil || (u.Scheme != "tcp" && u.Scheme != "udp") || u.Hostname() == "" || u.User != nil || u.Fragment != "" || (u.Path != "" && u.Path != "/") {
		return nil, errInvalid
	}
	if n, e := strconv.ParseUint(u.Port(), 10, 16); e != nil || n == 0 {
		return nil, errInvalid
	}
	return u, nil
}

func validPeers(peers []string) bool {
	for _, raw := range peers {
		if _, err := ParsePeer(raw); err != nil {
			return false
		}
	}
	return len(peers) > 0
}

func New(o Options) (*Manager, error) {
	if o.LocalRelay != "" {
		host, _, err := net.SplitHostPort(o.LocalRelay)
		if err != nil || host == "" || o.LocalPort < 1024 {
			return nil, errInvalid
		}
		if _, err = ParsePeer("tcp://" + o.LocalRelay); err != nil {
			return nil, errInvalid
		}
	} else if o.LocalPort != 0 {
		return nil, errInvalid
	}
	if o.Dir == "" || (o.PerRoomOnly && (len(o.Peers) != 0 || o.LocalRelay != "")) || (!o.PerRoomOnly && !validPeers(o.Peers)) {
		return nil, errInvalid
	}
	o.Peers = slices.Clone(o.Peers)
	var err error
	if o.Dir, err = filepath.Abs(o.Dir); err != nil || privateDir(o.Dir) != nil {
		return nil, errStorage
	}
	var runtime string
	for _, spec := range []struct {
		path *string
		name string
	}{{&o.Core, "easytier-core"}, {&o.CLI, "easytier-cli"}} {
		path, e := exec.LookPath(*spec.path)
		if e != nil {
			return nil, errors.New("issuer: executable unavailable")
		}
		path, e = filepath.Abs(path)
		if e != nil {
			return nil, errInvalid
		}
		*spec.path = path
		version, e := checkVersion(path, spec.name, o.Dir)
		if e != nil {
			return nil, e
		}
		if runtime != "" && runtime != version {
			return nil, errors.New("issuer: core and CLI versions differ")
		}
		runtime = version
	}
	return &Manager{opts: o, rooms: make(map[string]*room), omitDefaults: strings.HasPrefix(runtime, "2.7.")}, nil
}

// Stop waits for the current operation to cancel before allowing the same
// network to start again. Other rooms have independent command queues.
func (m *Manager) Stop(id string) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if r := m.rooms[id]; r != nil {
		r.stop()
		r.gate <- struct{}{}
		r.shutdown()
		delete(m.rooms, id)
		<-r.gate
	}
}
func (m *Manager) Close() {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.closed = true
	for _, r := range m.rooms {
		r.stop()
	}
	for id, r := range m.rooms {
		r.gate <- struct{}{}
		r.shutdown()
		delete(m.rooms, id)
		<-r.gate
	}
}
func (r *room) shutdown() {
	if r.core != nil {
		r.core.kill()
		r.core = nil
	}
}

func (m *Manager) with(ctx context.Context, n Network, relay bool, fn func(context.Context, *process) error) error {
	if n.ID == "" || !label.MatchString(n.Name) || n.Secret == "" || strings.ContainsRune(n.Secret, 0) {
		return errInvalid
	}
	if len(n.Peers) == 0 {
		if m.opts.PerRoomOnly {
			return errInvalid
		}
		n.Peers = m.opts.Peers
	} else if !validPeers(n.Peers) {
		return errInvalid
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	m.mu.Lock()
	if m.closed {
		m.mu.Unlock()
		return errClosed
	}
	r := m.rooms[n.ID]
	if r == nil {
		life, stop := context.WithCancel(context.Background())
		r = &room{life: life, stop: stop, gate: make(chan struct{}, 1)}
		m.rooms[n.ID] = r
	}
	m.mu.Unlock()
	ctx, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	detach := context.AfterFunc(r.life, cancel)
	defer detach()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case r.gate <- struct{}{}:
	}
	defer func() { <-r.gate }()
	if r.life.Err() != nil {
		return errClosed
	}
	if err := ctx.Err(); err != nil {
		return err
	}

	// A different identity must never inherit another room's issued credentials.
	fingerprint := sha256.Sum256([]byte(n.ID + "\x00" + n.Name + "\x00" + n.Secret))
	dir := filepath.Join(m.opts.Dir, "room-"+hex.EncodeToString(fingerprint[:16]))
	if r.core != nil && (r.core.dir != dir || !r.core.alive()) {
		r.shutdown()
	}
	if r.core == nil {
		p, err := m.start(n, dir)
		if err != nil {
			return err
		}
		r.core = p
	}
	// Poll the live RPC even on a warm operation. A running process alone
	// does not imply that a relay has accepted this particular room.
	if err := r.core.ready(ctx, relay); err != nil {
		if !r.core.alive() {
			r.shutdown()
		}
		return err
	}
	return fn(ctx, r.core)
}

func (m *Manager) Ensure(ctx context.Context, n Network) error {
	return m.with(ctx, n, true, func(context.Context, *process) error { return nil })
}

type record struct {
	Secret     string   `json:"secret"`
	Groups     []string `json:"groups"`
	Expires    int64    `json:"expiry_unix"`
	Reusable   *bool    `json:"reusable"`
	AllowRelay bool     `json:"allow_relay"`
	ProxyCIDRs []string `json:"allowed_proxy_cidrs"`
}

func (p *process) records() (map[string]record, error) {
	data, err := os.ReadFile(filepath.Join(p.dir, storeFile))
	var records map[string]record
	if err != nil || json.Unmarshal(data, &records) != nil || records == nil {
		return nil, errStorage
	}
	return records, nil
}

// Issue reuses an existing UUID only for the same privileges. In 2.6.4
// generate does not update an existing credential's expiry or groups.
func (m *Manager) Issue(ctx context.Context, n Network, id string, groups []string, ttl time.Duration) (string, error) {
	deadline := time.Now().Add(ttl)
	if !uuid.MatchString(id) || ttl < time.Second {
		return "", errInvalid
	}
	for _, g := range groups {
		if !label.MatchString(g) {
			return "", errInvalid
		}
	}
	groups = slices.Clone(groups)
	slices.Sort(groups)
	groups = slices.Compact(groups)
	var secret string
	err := m.with(ctx, n, true, func(ctx context.Context, p *process) error {
		// Time in the queue or waiting for a relay must not extend room expiry.
		seconds := int64(time.Until(deadline) / time.Second)
		if seconds < 1 {
			return errCredential
		}
		args := []string{"credential", "generate", "--credential-id", id, "--ttl", strconv.FormatInt(seconds, 10), "--reusable", "false"}
		if len(groups) != 0 {
			args = append(args, "--groups", strings.Join(groups, ","))
		}
		var answer struct {
			ID     string `json:"credential_id"`
			Secret string `json:"credential_secret"`
		}
		if err := p.call(ctx, &answer, args...); err != nil {
			return err
		}
		b, err := base64.StdEncoding.DecodeString(answer.Secret)
		if err != nil || len(b) != 32 || answer.ID != id {
			return errCredential
		}
		// Upstream can return success when its write failed. Verify the saved
		// record before returning a secret that must survive a process restart.
		records, err := p.records()
		if err != nil {
			return err
		}
		rec, ok := records[id]
		now := time.Now().Unix()
		if !ok || rec.Secret != answer.Secret || rec.Reusable == nil || *rec.Reusable || rec.AllowRelay ||
			len(rec.ProxyCIDRs) != 0 || !slices.Equal(groups, rec.Groups) || rec.Expires <= now || rec.Expires > now+seconds+1 {
			return errCredential
		}
		secret = answer.Secret
		return nil
	})
	return secret, err
}

// Empty 2.7.x objects encode a false revoke result or an empty list. Neither
// is sufficient on its own: Revoke also verifies the persisted records.
func (m *Manager) credentialReply(fields map[string]json.RawMessage, key string, dst any) error {
	if fields == nil {
		return errCredential
	}
	if len(fields) == 0 && m.omitDefaults {
		return nil
	}
	value, ok := fields[key]
	if !ok || len(fields) != 1 || string(value) == "null" || json.Unmarshal(value, dst) != nil {
		return errCredential
	}
	return nil
}

// Revoke confirms local removal even if the shared relay is offline.
// Propagation and removal from remote peer tables are asynchronous.
func (m *Manager) Revoke(ctx context.Context, n Network, id string) error {
	if !uuid.MatchString(id) {
		return errInvalid
	}
	return m.with(ctx, n, false, func(ctx context.Context, p *process) error {
		var reply map[string]json.RawMessage
		if err := p.call(ctx, &reply, "credential", "revoke", id); err != nil {
			return err
		}
		// A second revoke returns success=false. Check the postconditions instead.
		var success bool
		if err := m.credentialReply(reply, "success", &success); err != nil {
			return err
		}
		var list map[string]json.RawMessage
		if err := p.call(ctx, &list, "credential", "list"); err != nil {
			return err
		}
		var items []struct {
			ID string `json:"credential_id"`
		}
		if err := m.credentialReply(list, "credentials", &items); err != nil {
			return err
		}
		for _, item := range items {
			if !uuid.MatchString(item.ID) || strings.EqualFold(item.ID, id) {
				return errCredential
			}
		}
		records, err := p.records()
		if err != nil {
			return err
		}
		if _, ok := records[id]; ok {
			return errStorage
		}
		return nil
	})
}
