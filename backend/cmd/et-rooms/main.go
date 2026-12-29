// et-rooms listens separately for administrators, managed devices and the
// private webhook for a dedicated EasyTier Web 2.6.4 process.
package main

import (
	"context"
	"errors"
	"fmt"
	"log"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"os"
	"os/signal"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"time"

	"etrooms/internal/etweb"
	"etrooms/internal/issuer"
	"etrooms/internal/rooms"
	"etrooms/internal/webui"
)

func env(k, def string) string {
	if v := os.Getenv("ROOMS_" + k); v != "" {
		return v
	}
	return def
}
func listen(addr string) (net.Listener, error) {
	a, err := netip.ParseAddrPort(addr)
	if err != nil || !a.Addr().IsLoopback() {
		return nil, errors.New("only numeric loopback listeners are permitted")
	}
	return net.Listen("tcp", a.String())
}

type endpoint struct {
	name     string
	server   *http.Server
	listener net.Listener
}

func endpoints(api *rooms.Service, stop context.CancelFunc) []endpoint {
	serve := func(name, addr string, h http.Handler) endpoint {
		return endpoint{name: name, server: &http.Server{
			Addr: addr, Handler: h, ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 10 * time.Second,
			WriteTimeout: 15 * time.Second, IdleTimeout: 45 * time.Second, MaxHeaderBytes: 16384,
		}}
	}
	return []endpoint{
		serve("admin", env("ADDR", "127.0.0.1:17980"), webui.WithAPI(api.AdminAPI())),
		serve("device", env("DEVICE_ADDR", "127.0.0.1:17982"), api.DeviceAPI()),
		serve("webhook", env("HOOK_ADDR", "127.0.0.1:17981"), api.Hooks(stop)),
	}
}

func run() error {
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	lab, err := strconv.ParseBool(env("LAB", "true"))
	if err != nil {
		return errors.New("invalid ROOMS_LAB")
	}
	trust, err := strconv.ParseBool(env("TRUST_PROXY_IP", "false"))
	if err != nil {
		return errors.New("invalid ROOMS_TRUST_PROXY_IP")
	}
	quick, err := strconv.ParseBool(env("QUICK", "false"))
	if err != nil || quick && (lab || !trust || env("CONFIG_SERVER", "") != "" || env("PEERS", "") != "" || env("LOCAL_RELAY", "") != "") {
		return errors.New("invalid ROOMS_QUICK deployment")
	}
	initialized, err := strconv.ParseBool(env("REQUIRE_INITIALIZED", "false"))
	if err != nil {
		return errors.New("invalid ROOMS_REQUIRE_INITIALIZED")
	}
	dir, err := filepath.Abs(env("DIR", "data"))
	if err != nil {
		return err
	}
	ttl, err := time.ParseDuration(env("TTL", "24h"))
	if err != nil {
		return errors.New("invalid ROOMS_TTL")
	}
	transport, set := os.LookupEnv("ROOMS_RELAY_TRANSPORT")
	if set && !rooms.RelayTransport(transport).Valid() {
		return errors.New("invalid ROOMS_RELAY_TRANSPORT")
	}
	o := rooms.Options{
		Dir: dir, AdminPassword: env("ADMIN_PASSWORD", ""), HookKey: env("HOOK_KEY", ""),
		InitialPool: env("INITIAL_POOL", ""), InitialRegistrationPassword: env("INITIAL_REGISTRATION_PASSWORD", ""),
		RequireInitialized: initialized,
		RelayTransport:     rooms.RelayTransport(transport),
		ConfigServer:       env("CONFIG_SERVER", ""), Lab: lab, Quick: quick, TTL: ttl, TrustProxyIP: trust,
	}
	token := env("WEB_TOKEN", "")
	if raw := env("NETWORK_POOL", ""); raw != "" {
		for _, name := range strings.Split(raw, ",") {
			o.NetworkPool = append(o.NetworkPool, strings.TrimSpace(name))
		}
	}
	fromStore := quick && initialized && o.AdminPassword == ""
	if len(token) < 32 || len(o.HookKey) < 32 || !fromStore && len(o.AdminPassword) < 12 || len(o.AdminPassword) > 72 || token == o.HookKey || token == o.AdminPassword || o.HookKey == o.AdminPassword {
		return errors.New("set distinct ROOMS_WEB_TOKEN, ROOMS_HOOK_KEY (32+ bytes) and ROOMS_ADMIN_PASSWORD (12-72 bytes)")
	}
	if !quick {
		cfg, err := url.Parse(o.ConfigServer)
		if err != nil || cfg.Hostname() == "" || cfg.User != nil || cfg.RawQuery != "" || cfg.Fragment != "" || cfg.Path != "" && cfg.Path != "/" {
			return errors.New("ROOMS_CONFIG_SERVER requires a base URL without a token")
		}
		if lab {
			if ip := net.ParseIP(cfg.Hostname()); !ip.IsLoopback() || cfg.Scheme != "udp" && cfg.Scheme != "tcp" && cfg.Scheme != "ws" {
				return errors.New("lab config server must use a loopback address")
			}
		} else if cfg.Scheme != "wss" {
			return errors.New("use a wss:// config server for non-lab devices")
		}
		o.Peers = strings.Split(env("PEERS", ""), ",")
	}
	for i, p := range o.Peers {
		p = strings.TrimSpace(p)
		u, err := url.Parse(p)
		if err != nil || u.Hostname() == "" || lab && !net.ParseIP(u.Hostname()).IsLoopback() {
			return errors.New("ROOMS_PEERS required; lab peers must be loopback")
		}
		o.Peers[i] = p
	}
	client, err := etweb.New(env("WEB_URL", "http://127.0.0.1:11212"), token)
	if err != nil {
		return err
	}
	port, err := strconv.ParseUint(env("LOCAL_RELAY_PORT", "0"), 10, 16)
	if err != nil {
		return errors.New("invalid ROOMS_LOCAL_RELAY_PORT")
	}
	signer, err := issuer.New(issuer.Options{
		Core: env("CORE", "easytier-core"), CLI: env("CLI", "easytier-cli"),
		Dir: filepath.Join(dir, "issuers"), Peers: o.Peers, PerRoomOnly: quick,
		LocalRelay: env("LOCAL_RELAY", ""), LocalPort: uint16(port),
	})
	if err != nil {
		return err
	}
	defer signer.Close()
	api, err := rooms.New(o, signer, client)
	if err != nil {
		return err
	}
	defer api.Close()
	// Bind every listener before accepting requests, even in lab mode.
	ports := endpoints(api, cancel)
	for i := range ports {
		ln, err := listen(ports[i].server.Addr)
		if err != nil {
			return fmt.Errorf("%s listener: %w", ports[i].name, err)
		}
		defer ln.Close()
		ports[i].listener = ln
	}
	done := make(chan struct{})
	go func() { defer close(done); api.Run(ctx) }()
	errs := make(chan error, len(ports))
	for _, p := range ports {
		go func() { errs <- p.server.Serve(p.listener) }()
		log.Printf("et-rooms %s=%s lab=%v", p.name, p.listener.Addr(), lab)
	}
	select {
	case <-ctx.Done():
	case err = <-errs:
		cancel()
	}
	drain, finish := context.WithTimeout(context.Background(), 6*time.Second)
	defer finish()
	for _, p := range ports {
		if p.server.Shutdown(drain) != nil {
			p.server.Close()
		}
	}
	<-done
	if err != nil && !errors.Is(err, http.ErrServerClosed) {
		return fmt.Errorf("server: %w", err)
	}
	return nil
}
func main() {
	if err := run(); err != nil {
		log.Fatal(err)
	}
}
