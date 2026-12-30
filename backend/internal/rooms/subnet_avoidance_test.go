package rooms

import (
	"bytes"
	"testing"
)

func TestCreateRoomSkipsLocalNetworksForOneRequest(t *testing.T) {
	f := setup(t)
	settings := f.call(200, "GET", settingsPath, f.admin, nil)
	if settings["subnet_avoidance"] != true {
		t.Fatal("native console cannot discover avoidance support")
	}
	pool := "172.21.8.0/21"
	f.call(200, "PATCH", settingsPath, f.admin, object{"subnet_pool": pool})
	old := f.create(object{})
	d := f.register()
	f.assign(old, d, "owner")
	f.sync(old)
	before := f.configs(d, 1)
	hints := object{"pool": pool, "ranges": [][]int{{0, 0}, {2, 4}, {6, 7}}}
	next := f.create(object{"avoid_subnets": hints})
	if got := f.s.snapshot().Rooms[next].Subnet; got != "172.21.13.0/24" {
		t.Fatalf("expected offset 5 after skipping occupied ranges and old room, got %s", got)
	}
	if f.configs(d, 1) != before || f.s.snapshot().Rooms[old].Subnet != "172.21.9.0/24" {
		t.Fatal("creation changed existing membership")
	}
	if body := request(f.adminAPI, "GET", path(next), f.admin, "", nil).Body.Bytes(); bytes.Contains(body, []byte("avoid_subnets")) || bytes.Contains(body, []byte(pool)) {
		t.Fatal("room detail exposed temporary hints")
	}
	// An earlier request's exclusions are not global reservations, and
	// legacy clients can continue to omit the optional field.
	legacy := f.create(object{})
	if f.s.snapshot().Rooms[legacy].Subnet != "172.21.10.0/24" {
		t.Fatal("one client's exclusions leaked into another request")
	}
}

func TestCreateRoomAvoidanceRejectsInvalidOrStaleHints(t *testing.T) {
	f := setup(t)
	const pool = "10.84.0.0/16"
	excess := make([][]int, 513)
	for i := range excess {
		excess[i] = []int{i, i}
	}
	for _, badHint := range []any{
		nil, true, "test", object{}, object{"pool": pool}, object{"pool": pool, "ranges": nil},
		object{"pool": "192.0.2.0/24", "ranges": []any{}},
		object{"pool": "10.0.0.0/8", "ranges": excess},
		object{"pool": pool, "ranges": []any{}, "routes": []string{}},
		object{"pool": pool, "ranges": []any{nil}},
		object{"pool": pool, "ranges": []any{[]any{nil, 0}}},
		object{"pool": pool, "ranges": [][]int{{0}}},
		object{"pool": pool, "ranges": [][]int{{1, 2, 3}}},
		object{"pool": pool, "ranges": [][]int{{-1, 1}}},
		object{"pool": pool, "ranges": [][]int{{0, 256}}},
		object{"pool": pool, "ranges": [][]int{{0, 65536}}},
		object{"pool": pool, "ranges": [][]int{{5, 3}}},
		object{"pool": pool, "ranges": [][]int{{1, 3}, {3, 4}}},
		object{"pool": pool, "ranges": [][]int{{5, 6}, {1, 2}}},
	} {
		out := f.call(400, "POST", "/api/admin/rooms", f.admin, object{"name": "new", "avoid_subnets": badHint})
		if out["error"] != "invalid_subnet_avoidance" {
			t.Fatalf("unexpected validation result: %v", out)
		}
	}
	in := object{"name": "new", "avoid_subnets": object{"pool": pool, "ranges": [][]int{}}}
	f.call(401, "POST", "/api/admin/rooms", f.register().access, in)
	f.call(200, "PATCH", settingsPath, f.admin, object{"subnet_pool": "172.17.0.0/16"})
	if out := f.call(409, "POST", "/api/admin/rooms", f.admin, in); out["error"] != "subnet_pool_changed" {
		t.Fatal("accepted stale offsets")
	}
	if len(f.s.snapshot().Rooms) != 0 {
		t.Fatal("failed requests left rooms behind")
	}
	room := f.create(object{})
	f.call(400, "PATCH", path(room), f.admin, in)
	if f.s.snapshot().Rooms[room].Name != "test" {
		t.Fatal("accepted hints on an existing room")
	}
}

func TestCreateRoomDistinguishesAvoidanceFromExhaustion(t *testing.T) {
	f := setup(t)
	for _, pool := range []string{"10.0.0.0/8", "192.168.10.0/24", "10.84.126.0/23"} {
		f.call(200, "PATCH", settingsPath, f.admin, object{"subnet_pool": pool})
		p, _ := parsePool(pool)
		last := (1 << (24 - p.Bits())) - 1
		input := object{"name": "test", "avoid_subnets": object{"pool": pool, "ranges": [][]int{{0, last}}}}
		if out := f.call(409, "POST", "/api/admin/rooms", f.admin, input); out["error"] != "subnet_pool_conflict" {
			t.Fatal("local conflict reported as physical pool exhaustion")
		}
		if pool == "10.0.0.0/8" {
			continue
		}
		f.create(object{"avoid_subnets": object{"pool": pool, "ranges": [][]int{}}})
		if out := f.call(409, "POST", "/api/admin/rooms", f.admin, input); out["error"] != "subnet_pool_exhausted" {
			t.Fatal("expected exhaustion when all non-reserved subnets are in use")
		}
	}
}
