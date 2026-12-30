package issuer

import (
	"context"
	"crypto/rand"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"
	"time"
)

const storeFile = "credentials.json"

// No user-editable TOML is read. 2.6.4 has a TOML-only flag for refusing
// data forwarding even when other peers have no route around this node.
const config = `listeners = []
[flags]
disable_relay_data = true
relay_network_whitelist = ""
relay_all_peer_rpc = false
no_tun = true
disable_upnp = true
enable_ipv6 = false
disable_p2p = true
disable_udp_hole_punching = true
disable_tcp_hole_punching = true
bind_device = false
`

type process struct {
	cmd                  *exec.Cmd
	done                 chan struct{}
	cli, dir, addr, name string
}

func privateDir(dir string) error {
	if os.MkdirAll(dir, 0700) != nil {
		return errStorage
	}
	fi, e := os.Lstat(dir)
	if e != nil || !fi.IsDir() || fi.Mode()&os.ModeSymlink != 0 {
		return errStorage
	}
	return nil
}

func privateFile(path string, initial []byte) error {
	f, e := os.OpenFile(path, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if e == nil {
		_, e = f.Write(initial)
		if f.Close() != nil || e != nil {
			return errStorage
		}
		return nil
	}
	if !os.IsExist(e) {
		return errStorage
	}
	fi, e := os.Lstat(path)
	if e != nil || !fi.Mode().IsRegular() || os.Chmod(path, 0600) != nil {
		return errStorage
	}
	return nil
}

// Avoid inheriting ET_* overrides, proxy settings or backend credentials.
// Windows and Linux state paths point to the room, not the interactive user.
func command(cmd *exec.Cmd, dir string) {
	cmd.Dir = dir
	cmd.Env = []string{"NO_PROXY=*", "LANG=C.UTF-8"}
	for _, k := range []string{"SystemRoot", "WINDIR", "SystemDrive"} {
		if v := os.Getenv(k); v != "" {
			cmd.Env = append(cmd.Env, k+"="+v)
		}
	}
	for _, k := range []string{"HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"} {
		cmd.Env = append(cmd.Env, k+"="+dir)
	}
	childOptions(cmd)
}

// The official Linux binaries append git describe and an eight-digit UTC
// commit date. The release catalog separately filters prerelease downloads.
var compatibleRuntime = regexp.MustCompile(`^2\.(?:6\.4(?:-[a-zA-Z0-9._-]+)?|7\.(?:[2-9]|[1-9][0-9]{1,2})(?:-[a-zA-Z0-9._-]+-[0-9]{8}~?)?)$`)

func runtimeVersion(output, name string) (string, error) {
	version, ok := strings.CutPrefix(strings.TrimSpace(output), name+" ")
	if !ok || !compatibleRuntime.MatchString(version) {
		return "", errors.New("issuer: incompatible EasyTier runtime")
	}
	return version, nil
}

func checkVersion(path, name, dir string) (string, error) {
	// A freshly switched release may be reading both executables from
	// cold storage while the other systemd units start. This deadline is
	// only for the two startup checks, not live RPC or credential calls.
	ctx, cancel := context.WithTimeout(context.Background(), 12*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, path, "--version")
	command(cmd, dir)
	out, err := cmd.Output()
	if errors.Is(ctx.Err(), context.DeadlineExceeded) {
		return "", errors.New("issuer: EasyTier version check timed out")
	}
	if err != nil {
		return "", errors.New("issuer: EasyTier version check failed")
	}
	return runtimeVersion(string(out), name)
}

func localAddr() (string, error) {
	l, e := net.Listen("tcp4", "127.0.0.1:0")
	if e != nil {
		return "", errRPC
	}
	addr := l.Addr().String()
	if l.Close() != nil {
		return "", errRPC
	}
	return addr, nil
}

func (m *Manager) start(n Network, dir string) (*process, error) {
	if privateDir(dir) != nil || os.Chmod(dir, 0700) != nil {
		return nil, errStorage
	}
	addr, err := localAddr()
	if err != nil {
		return nil, err
	}
	raw := make([]byte, 32)
	if _, err = rand.Read(raw); err != nil {
		return nil, errStorage
	}
	keyFile := filepath.Join(dir, "identity")
	store := filepath.Join(dir, storeFile)
	flags := filepath.Join(dir, "issuer.toml")
	if privateFile(store, []byte("{}")) != nil ||
		privateFile(keyFile, []byte(base64.StdEncoding.EncodeToString(raw))) != nil ||
		privateFile(flags, []byte(config)) != nil {
		return nil, errStorage
	}
	// Fail closed if the private state is damaged or extra listeners were added.
	key, err := os.ReadFile(keyFile)
	if err != nil {
		return nil, errStorage
	}
	if b, e := base64.StdEncoding.DecodeString(string(key)); e != nil || len(b) != 32 {
		return nil, errStorage
	}
	if data, e := os.ReadFile(flags); e != nil || string(data) != config {
		return nil, errStorage
	}
	p := &process{cli: m.opts.CLI, dir: dir, addr: addr, done: make(chan struct{})}
	if _, err = p.records(); err != nil {
		return nil, err
	}
	if _, err = rand.Read(raw); err != nil {
		return nil, errStorage
	}
	p.name = "issuer-" + hex.EncodeToString(raw[:8])
	args := []string{
		"-c", flags, "--rpc-portal", addr, "--rpc-portal-whitelist", "127.0.0.1/32",
		"--instance-name", p.name, "--hostname", p.name, "--machine-id", hex.EncodeToString(raw[8:24]),
		"--network-name", n.Name, "--secure-mode", "true", "--credential-file", store,
		"--no-tun", "--no-listener", "--disable-p2p", "--disable-upnp", "--disable-ipv6",
		"--disable-udp-hole-punching", "--disable-tcp-hole-punching", "--bind-device", "false",
		"--stun-servers", "--stun-servers-v6", "--console-log-level", "off", "--file-log-level", "off", "--peers",
	}
	p.cmd = exec.Command(m.opts.Core, append(args, m.opts.dialPeers(n.Peers)...)...)
	command(p.cmd, dir)
	p.cmd.Env = append(p.cmd.Env, "ET_NETWORK_SECRET="+n.Secret, "ET_LOCAL_PRIVATE_KEY="+string(key))
	// Leave stdout/stderr nil. Even ordinary core startup output may include keys.
	if e := p.cmd.Start(); e != nil {
		return nil, errors.New("issuer: cannot start EasyTier")
	}
	p.cmd.Env = nil
	release, err := supervise(p.cmd)
	if err != nil {
		_ = p.cmd.Process.Kill()
		_ = p.cmd.Wait()
		return nil, errors.New("issuer: cannot supervise EasyTier")
	}
	go func() { _ = p.cmd.Wait(); release(); close(p.done) }()
	return p, nil
}

func (p *process) alive() bool {
	select {
	case <-p.done:
		return false
	default:
		return true
	}
}
func (p *process) kill() {
	if p.alive() {
		_ = p.cmd.Process.Kill()
	}
	<-p.done
}

func (p *process) call(ctx context.Context, dst any, args ...string) error {
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	// Select the random local instance explicitly in case another process won
	// the race for the dynamically allocated loopback port.
	cmd := exec.CommandContext(ctx, p.cli, append([]string{"-p", p.addr, "-n", p.name, "-o", "json"}, args...)...)
	command(cmd, p.dir)
	b, e := cmd.Output()
	if ctx.Err() != nil {
		return ctx.Err()
	}
	if e != nil || !p.alive() || json.Unmarshal(b, dst) != nil {
		return errRPC
	}
	return nil
}

type peer struct {
	Hostname string `json:"hostname"`
	Cost     string `json:"cost"`
}

func (p *process) ready(ctx context.Context, needRelay bool) error {
	for {
		var peers []peer
		if err := p.call(ctx, &peers, "peer", "list"); err == nil {
			self, relay := false, false
			for _, pr := range peers {
				if pr.Cost == "Local" && pr.Hostname == p.name {
					self = true
				}
				if pr.Cost == "p2p" && strings.HasPrefix(pr.Hostname, "PublicServer_") {
					relay = true
				}
			}
			if self && (relay || !needRelay) {
				return nil
			}
		}
		select {
		case <-p.done:
			return errRPC
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(200 * time.Millisecond):
		}
	}
}
