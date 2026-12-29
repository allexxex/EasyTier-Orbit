package rooms

import (
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"strconv"
	"strings"
)

// A public origin can include a translated NAT port. Reject credentials,
// paths and ambiguous authorities before appending a private device token.
func validDeviceOrigin(raw string) bool {
	if !strings.HasPrefix(raw, "https://") || len(raw) > 280 ||
		strings.ContainsAny(raw[8:], "/?#@%\\") {
		return false
	}
	u, err := url.Parse(raw)
	if err != nil || u.Host != raw[8:] || u.User != nil || strings.HasSuffix(u.Host, ":") {
		return false
	}
	if port := u.Port(); port != "" {
		if n, err := strconv.ParseUint(port, 10, 16); err != nil || n == 0 || port[0] == '0' {
			return false
		}
	}
	host := u.Hostname()
	if ip, err := netip.ParseAddr(host); err == nil {
		return ip.Zone() == "" && !ip.Unmap().IsUnspecified() && !ip.Unmap().IsMulticast() &&
			ip.Is6() == strings.HasPrefix(u.Host, "[")
	}
	return !strings.ContainsAny(u.Host, "[]") && validHost(strings.ToLower(host), false)
}

func websocketOrigin(raw string) string {
	return "wss://" + strings.ToLower(strings.TrimPrefix(raw, "https://"))
}

func (s *Service) registrationConfig(r *http.Request) (string, error) {
	if !s.opt.Quick {
		return s.opt.ConfigServer, nil
	}
	if device := s.snapshot().Settings[defaultsKey].DeviceURL; device != "" {
		return websocketOrigin(device), nil
	}
	// Only orbit-edge, forwarding over the loopback listener, constructs
	// this header. Never use X-Forwarded-Host, the admin address or a
	// previously registered device's host to pick a configuration server.
	ip, _, _ := net.SplitHostPort(r.RemoteAddr)
	values := r.Header.Values("X-Orbit-Device-Host")
	if !s.opt.TrustProxyIP || !net.ParseIP(ip).IsLoopback() || len(values) != 1 || !validDeviceOrigin("https://"+values[0]) {
		return "", bad("invalid_device_url")
	}
	return websocketOrigin("https://" + values[0]), nil
}
