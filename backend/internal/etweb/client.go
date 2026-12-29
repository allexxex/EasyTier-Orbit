// Package etweb reads the EasyTier Web 2.6.4 internal API over loopback.
package etweb

import (
	"context"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/netip"
	"net/url"
	"regexp"
	"strings"
	"sync"
	"time"
)

type Instance struct {
	IPv4      string   // Empty while the interface has no virtual address.
	Peers     int      // Distinct remote virtual IPv4 addresses, or -1 if routes are unavailable.
	LatencyMS *float64 // Lowest measured mean RTT among open links. Nil until sampled.
}

type Client struct {
	base      string
	http      *http.Client
	authorize func(*http.Request)
}

// New accepts the local web origin. Never send the internal token via a proxy,
// a DNS lookup or a redirected request, even when the target is also local.
func New(baseURL, token string) (*Client, error) {
	u, err := url.Parse(baseURL)
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.User != nil ||
		u.RawQuery != "" || u.ForceQuery || u.Fragment != "" || (u.Path != "" && u.Path != "/") {
		return nil, errors.New("etweb: expected a loopback HTTP(S) origin")
	}
	if strings.EqualFold(u.Hostname(), "localhost") {
		u.Host = "127.0.0.1" + u.Host[len("localhost"):]
	}
	ip, err := netip.ParseAddr(u.Hostname())
	if err != nil || !ip.IsLoopback() || ip.Zone() != "" {
		return nil, errors.New("etweb: only loopback addresses are allowed")
	}
	if token == "" || strings.IndexFunc(token, func(r rune) bool { return r < 33 || r > 126 }) >= 0 {
		return nil, errors.New("etweb: invalid internal token")
	}
	return &Client{
		base: u.Scheme + "://" + u.Host + "/api/internal",
		http: &http.Client{
			Transport:     &http.Transport{IdleConnTimeout: 30 * time.Second},
			Timeout:       5 * time.Second,
			CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
		},
		authorize: func(r *http.Request) { r.Header.Set("X-Internal-Auth", token) },
	}, nil
}

func (c *Client) get(ctx context.Context, path string, body io.Reader, dst any) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, c.base+path, body)
	if err != nil {
		return errors.New("etweb: invalid request")
	}
	req.Header.Set("Content-Type", "application/json")
	c.authorize(req)
	resp, err := c.http.Do(req)
	if err != nil {
		if ctx.Err() != nil {
			return ctx.Err()
		}
		return errors.New("etweb: request failed")
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("etweb: HTTP %d", resp.StatusCode)
	}
	// Session tokens and private network data can occur in the response. Never
	// include response text or decoder errors in error messages.
	const limit = 8 << 20
	data, err := io.ReadAll(io.LimitReader(resp.Body, limit+1))
	if err != nil || len(data) > limit || json.Unmarshal(data, dst) != nil {
		return errors.New("etweb: invalid response")
	}
	return nil
}

var uuid = regexp.MustCompile(`(?i)^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$`)

type session struct {
	MachineID string `json:"machine_id"`
	UserID    int32  `json:"user_id"`
}

// Snapshot returns online machines only. A failed session listing invalidates
// the entire snapshot. For an online machine nil means unknown, while an empty
// non-nil map confirms that no running instance was reported.
func (c *Client) Snapshot(ctx context.Context) (map[string]map[string]Instance, error) {
	var sessions []session
	if err := c.get(ctx, "/sessions", nil, &sessions); err != nil {
		return nil, err
	}
	if sessions == nil {
		return nil, errors.New("etweb: missing sessions")
	}
	users := make(map[string]int32, len(sessions))
	for _, s := range sessions {
		if !uuid.MatchString(s.MachineID) || s.UserID <= 0 {
			return nil, errors.New("etweb: invalid session")
		}
		id := strings.ToLower(s.MachineID)
		if prev, exists := users[id]; exists && prev != s.UserID {
			// More than one owner for this UUID: do not trust either report.
			users[id] = 0
		} else {
			users[id] = s.UserID
		}
	}

	out := make(map[string]map[string]Instance, len(users))
	var wg sync.WaitGroup
	var mu sync.Mutex
	slots := make(chan struct{}, 6)
	for id, user := range users {
		if ctx.Err() != nil {
			break
		}
		slots <- struct{}{}
		wg.Go(func() {
			defer func() { <-slots }()
			var instances map[string]Instance
			if user != 0 {
				instances = c.instances(ctx, user, id)
			}
			mu.Lock()
			out[id] = instances
			mu.Unlock()
		})
	}
	wg.Wait()
	if ctx.Err() != nil {
		return nil, ctx.Err()
	}
	return out, nil
}

type inet struct {
	Address struct {
		Addr uint32 `json:"addr"`
	} `json:"address"`
}

type network struct {
	Running *bool `json:"running"`
	Node    struct {
		IP inet `json:"virtual_ipv4"`
	} `json:"my_node_info"`
	Routes []struct {
		IP inet `json:"ipv4_addr"`
	} `json:"routes"`
	Peers json.RawMessage `json:"peers"`
}

func (c *Client) instances(ctx context.Context, user int32, id string) map[string]Instance {
	var reply struct {
		Info struct {
			Map map[string]*network `json:"map"`
		} `json:"info"`
	}
	path := fmt.Sprintf("/users/%d/machines/%s/networks/info", user, id)
	// This GET handler in 2.6.4 requires a JSON body. Null selects all instances.
	err := c.get(ctx, path, strings.NewReader(`{"inst_ids":null}`), &reply)
	if err != nil || reply.Info.Map == nil {
		return nil
	}
	result := make(map[string]Instance, len(reply.Info.Map))
	for key, n := range reply.Info.Map {
		if !uuid.MatchString(key) || n == nil || n.Running == nil {
			return nil
		}
		if *n.Running {
			result[strings.ToLower(key)] = n.instance()
		}
	}
	return result
}

func (n *network) instance() Instance {
	inst := Instance{Peers: -1, LatencyMS: lowestLatencyMS(n.Peers)}
	own := n.Node.IP.Address.Addr
	if own != 0 {
		var b [4]byte
		binary.BigEndian.PutUint32(b[:], own)
		inst.IPv4 = netip.AddrFrom4(b).String()
	}
	if n.Routes != nil {
		seen := make(map[uint32]struct{})
		for _, route := range n.Routes {
			if addr := route.IP.Address.Addr; addr != 0 && addr != own {
				seen[addr] = struct{}{}
			}
		}
		inst.Peers = len(seen)
	}
	return inst
}

// 2.6.4 reports a rolling mean of successful ping RTTs in microseconds.
// A direct link may terminate at a relay. Route costs and path_latency are
// not measurements of end-to-end RTT between room members.
func lowestLatencyMS(raw json.RawMessage) *float64 {
	var peers []struct {
		Conns []struct {
			Closed *bool `json:"is_closed"`
			Stats  struct {
				LatencyUS uint32 `json:"latency_us"`
			} `json:"stats"`
		} `json:"conns"`
	}
	// Optional telemetry must not invalidate machine or instance status.
	if len(raw) == 0 || json.Unmarshal(raw, &peers) != nil {
		return nil
	}
	var best uint32
	for _, p := range peers {
		for _, c := range p.Conns {
			us := c.Stats.LatencyUS
			if c.Closed != nil && !*c.Closed && us > 0 && (best == 0 || us < best) {
				best = us
			}
		}
	}
	if best == 0 {
		return nil
	}
	ms := float64(best) / 1000
	return &ms
}
