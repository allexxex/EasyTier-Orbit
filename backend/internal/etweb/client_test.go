package etweb

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

const (
	testToken = "test-internal-token"
	machine   = "12345678-abcd-4000-a111-000000000001"
	room      = "abcdef01-2345-4678-9123-456789012345"
)

func localClient(t *testing.T, handler http.HandlerFunc) *Client {
	t.Helper()
	s := httptest.NewServer(handler)
	t.Cleanup(s.Close)
	c, err := New(s.URL+"/", testToken)
	if err != nil {
		t.Fatal(err)
	}
	return c
}

func TestSnapshot(t *testing.T) {
	const (
		empty       = "12345678-abcd-4000-a111-000000000002"
		failed      = "12345678-abcd-4000-a111-000000000003"
		otherRoom   = "abcdef01-2345-4678-9123-456789012346"
		stoppedRoom = "abcdef01-2345-4678-9123-456789012347"
	)
	c := localClient(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "GET" || r.Header.Get("X-Internal-Auth") != testToken {
			t.Error("unexpected method or authentication")
		}
		if r.URL.Path == "/api/internal/sessions" {
			fmt.Fprintf(w, `[
				{"machine_id":%q,"user_id":7,"token":"private"},
				{"machine_id":%q,"user_id":8},
				{"machine_id":%q,"user_id":8}
			]`, strings.ToUpper(machine), empty, failed)
			return
		}
		b, err := io.ReadAll(r.Body)
		if err != nil || string(b) != `{"inst_ids":null}` || r.Header.Get("Content-Type") != "application/json" || r.ContentLength != int64(len(b)) {
			t.Error("expected JSON body with a known length")
		}
		switch r.URL.Path {
		case "/api/internal/users/7/machines/" + machine + "/networks/info":
			fmt.Fprintf(w, `{"info":{"map":{
				%q:{"running":true,
					"my_node_info":{"virtual_ipv4":{"address":{"addr":167772418},"network_length":24}},
					"routes":[{"ipv4_addr":null},{"ipv4_addr":{"address":{"addr":167772418}}},
						{"ipv4_addr":{"address":{"addr":167772417}}},{"ipv4_addr":{"address":{"addr":167772417}}}]},
				%q:{"running":true,"my_node_info":{"virtual_ipv4":null}},
				%q:{"running":false}
			}}}`, strings.ToUpper(room), otherRoom, stoppedRoom)
		case "/api/internal/users/8/machines/" + empty + "/networks/info":
			io.WriteString(w, `{"info":{"map":{}}}`)
		case "/api/internal/users/8/machines/" + failed + "/networks/info":
			http.Error(w, "private", http.StatusNotFound)
		default:
			t.Errorf("unexpected path %s", r.URL.Path)
		}
	})
	m, err := c.Snapshot(t.Context())
	if err != nil || len(m) != 3 {
		t.Fatalf("snapshot = %v, %v", m, err)
	}
	if got := m[machine]; len(got) != 2 || got[room] != (Instance{IPv4: "10.0.1.2", Peers: 1}) || got[otherRoom] != (Instance{Peers: -1}) {
		t.Errorf("running instances = %#v", got)
	}
	if got, ok := m[failed]; !ok || got != nil {
		t.Error("a failed machine query must be unknown")
	}
	if m[empty] == nil || len(m[empty]) != 0 {
		t.Error("empty machine must be confirmed empty")
	}
}

func TestSnapshotLinkLatency(t *testing.T) {
	for _, tc := range []struct {
		name, peers string
		wantMS      float64 // Zero expects no measurement.
	}{
		{"open connections only", `[
			{"conns":[{"is_closed":true,"stats":{"latency_us":120}},
				{"is_closed":false,"stats":{"latency_us":688}}]},
			{"conns":[{"is_closed":false,"stats":{"latency_us":0}},
				{"is_closed":false,"stats":{"latency_us":629}},
				{"is_closed":false,"stats":{"latency_us":20000}}]}
		]`, 0.629},
		{"milliseconds", `[{"conns":[{"is_closed":false,"stats":{"latency_us":12345}}]}]`, 12.345},
		{"no active link", `[{"conns":[{"is_closed":true,"stats":{"latency_us":120}},
			{"stats":{"latency_us":123}}]}]`, 0},
		{"no ping yet", `[{"conns":[{"is_closed":false,"stats":{"latency_us":0}},
			{"is_closed":false,"stats":null}]}]`, 0},
		{"no peers", `[]`, 0},
		{"invalid telemetry", `[{"conns":[{"is_closed":false,"stats":{"latency_us":-1}}]}]`, 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			c := localClient(t, func(w http.ResponseWriter, r *http.Request) {
				if r.URL.Path == "/api/internal/sessions" {
					fmt.Fprintf(w, `[{"machine_id":%q,"user_id":1}]`, machine)
					return
				}
				fmt.Fprintf(w, `{"info":{"map":{%q:{"running":true,
					"routes":[{"path_latency":500,"cost":1}],"peers":%s}}}}`, room, tc.peers)
			})
			m, err := c.Snapshot(t.Context())
			got, ok := m[machine][room]
			if err != nil || !ok || got.Peers != 0 {
				t.Fatalf("unexpected instance state: %v, %v", m, err)
			}
			if tc.wantMS == 0 {
				if got.LatencyMS != nil {
					t.Fatalf("expected no measurement, got %v ms", *got.LatencyMS)
				}
			} else if got.LatencyMS == nil || *got.LatencyMS != tc.wantMS {
				t.Fatalf("expected %v ms, got %v", tc.wantMS, got.LatencyMS)
			}
		})
	}
}

func TestInvalidMachineInfoIsUnknown(t *testing.T) {
	for _, data := range []string{
		"null", `{"info":{}}`, `{"info":{"map":null}}`, `{"info":{"map":{"bad-key":{}}}}`,
		`{"info":{"map":{"` + room + `":{}}}}`, `{"info":{"map":{}}}garbage`,
	} {
		c := localClient(t, func(w http.ResponseWriter, r *http.Request) {
			if r.URL.Path == "/api/internal/sessions" {
				fmt.Fprintf(w, `[{"machine_id":%q,"user_id":1}]`, machine)
				return
			}
			io.WriteString(w, data)
		})
		m, err := c.Snapshot(t.Context())
		if got, ok := m[machine]; err != nil || !ok || got != nil {
			t.Errorf("%s gave %v, %v", data, m, err)
		}
	}
}

func TestSessionsOfflineUnknownAndCanceled(t *testing.T) {
	for _, data := range []string{"[]", "null", `[{"machine_id":"invalid","user_id":1}]`, testToken} {
		c := localClient(t, func(w http.ResponseWriter, r *http.Request) { io.WriteString(w, data) })
		m, err := c.Snapshot(t.Context())
		if data == "[]" {
			if err != nil || m == nil || len(m) != 0 {
				t.Errorf("offline snapshot = %v, %v", m, err)
			}
		} else if err == nil || m != nil || strings.Contains(err.Error(), testToken) {
			t.Error("bad sessions response was accepted or leaked")
		}
		ctx, cancel := context.WithCancel(t.Context())
		cancel()
		if _, err := c.Snapshot(ctx); !errors.Is(err, context.Canceled) {
			t.Errorf("canceled snapshot: %v", err)
		}
	}
}

func TestLocalOnlyAndNoTokenDisclosure(t *testing.T) {
	for _, base := range []string{
		"http://10.0.0.1", "http://localhost.example", "http://[::]", "http://127.0.0.1/path",
		"http://user:" + testToken + "@127.0.0.1", "file:///etc", "http://localhost?token=" + testToken,
	} {
		if _, err := New(base, testToken); err == nil || strings.Contains(err.Error(), testToken) {
			t.Error("invalid origin accepted or leaked")
		}
	}
	for _, base := range []string{"http://localhost:11211", "http://127.0.0.1:11211", "https://[::1]:11211"} {
		if _, err := New(base, testToken); err != nil {
			t.Error(err)
		}
	}
	for _, token := range []string{"", "x\r\nInjected: x"} {
		if _, err := New("http://localhost", token); err == nil {
			t.Error("accepted invalid token")
		}
	}
	c := localClient(t, func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/api/internal/sessions" {
			t.Error("redirect followed")
		}
		w.Header().Set("Location", "/redirect?token="+testToken)
		http.Error(w, testToken, http.StatusFound)
	})
	if _, err := c.Snapshot(t.Context()); err == nil || strings.Contains(err.Error(), testToken) {
		t.Error("redirect accepted or token leaked")
	}
}
