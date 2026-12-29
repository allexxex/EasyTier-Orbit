package etweb

import (
	"encoding/json"
	"strings"
	"testing"
)

func TestObservedRoutesAndDefaultConnection(t *testing.T) {
	const input = `{
		"my_node_info":{"virtual_ipv4":{"address":{"addr":167772417}}},
		"routes":[
			{"ipv4_addr":{"address":{"addr":167772418}},"peer_id":2,"next_hop_peer_id":2,"cost":1,"path_latency":7654},
			{"ipv4_addr":{"address":{"addr":167772419}},"peer_id":3,"next_hop_peer_id":5,"cost":2,
			 "next_hop_peer_id_latency_first":2,"path_latency":7654,"inst_id":"abcdef01-2345-4678-9123-456789012345"},
			{"ipv4_addr":{"address":{"addr":167772420}},"peer_id":4,"next_hop_peer_id":4,"cost":1},
			{"ipv4_addr":{"address":{"addr":167772421}},"peer_id":9,"next_hop_peer_id":2,"cost":1},
			{"ipv4_addr":{"address":{"addr":167772422}},"peer_id":9,"next_hop_peer_id":2,"cost":"bad"},
			{"ipv4_addr":{"address":{"addr":167772423}},"peer_id":2,"next_hop_peer_id":2,"cost":1},
			{"ipv4_addr":{"address":{"addr":167772423}},"peer_id":3,"next_hop_peer_id":5,"cost":2}
		],
		"peers":[
			{"peer_id":2,"conns":[{"is_closed":false,"peer_id":2,"stats":{"latency_us":3700}}]},
			{"peer_id":4,"conns":[{"is_closed":true,"stats":{"latency_us":1}},{"stats":{"latency_us":1}}]},
			{"peer_id":5,"default_conn_id":{"part1":1,"part2":2,"part3":3,"part4":4},"conns":[
				{"is_closed":false,"peer_id":5,"is_client":true,"stats":{"latency_us":1100},
				"tunnel":{"remote_addr":{"url":"tcp://127.0.0.1:20111?token=private"}}},
				{"is_closed":false,"peer_id":5,"is_client":true,"stats":{"latency_us":23750},
				"conn_id":"00000001-0000-0002-0000-000300000004",
				"tunnel":{"remote_addr":{"url":"udp://127.0.0.1:20111?token=private"}}}
			]}
		]
	}`
	var n network
	if err := json.Unmarshal([]byte(input), &n); err != nil {
		t.Fatal(err)
	}
	inst := n.instance()
	top := inst.Topology
	if inst.IPv4 != "10.0.1.1" || inst.Peers != 6 || inst.LatencyMS == nil || *inst.LatencyMS != 1.1 || top == nil {
		t.Fatal("missing running state or best measured link")
	}
	if top.Routes["10.0.1.2"].Hops != 1 || top.Routes["10.0.1.3"].Next != 5 || top.Routes["10.0.1.3"].Instance != room {
		t.Fatal("incorrect direct or default relay route")
	}
	for _, ip := range []string{"10.0.1.4", "10.0.1.5", "10.0.1.6", "10.0.1.7"} {
		if top.Routes[ip].Hops != 0 {
			t.Fatalf("inferred a route without evidence %s", ip)
		}
	}
	selected, ok := top.NextLink(5)
	if !ok || selected.Endpoint != "udp://127.0.0.1:20111" || selected.LatencyMS == nil || *selected.LatencyMS != 23.75 {
		t.Fatal("used standby, cost, path latency or non-canonical origin instead of the default")
	}
	for _, link := range top.Links[5] {
		if strings.Contains(link.Endpoint, "private") {
			t.Fatal("tunnel query retained")
		}
	}
	top.Links[5][1].Default = false
	if _, ok := top.NextLink(5); ok {
		t.Fatal("unknown default selected among multiple connections")
	}
	public, _ := json.Marshal(inst)
	if strings.Contains(string(public), "20111") || strings.Contains(string(public), "abcdef01") {
		t.Fatal("serialized internal route evidence")
	}
}

func TestNoRouteOnMismatchedPeerOrInvalidTelemetry(t *testing.T) {
	for _, p := range []string{
		`[{"peer_id":1,"conns":[{"peer_id":2,"is_closed":false,"stats":{"latency_us":1200}}]}]`,
		`[{"peer_id":1,"conns":[{"is_closed":false,"stats":{"latency_us":-9}}]}]`,
		`[{"peer_id":"bad","conns":[]}]`,
	} {
		n := network{Peers: json.RawMessage(p)}
		if info := n.instance(); info.Topology != nil || info.LatencyMS != nil {
			t.Fatal("accepted invalid telemetry")
		}
	}
	for _, raw := range []string{"http://127.0.0.1:123", "tcp://name:private@127.0.0.1:123", "tcp://example.test", "tcp://127.0.0.1:9000/path"} {
		if origin(raw) != "" {
			t.Fatal("accepted non-peer URL")
		}
	}
}
