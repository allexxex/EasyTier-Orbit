package policy

import (
	"encoding/json"
	"reflect"
	"slices"
	"strconv"
	"testing"
)

// Inspect the wire representation rather than assuming a Go container type.
type wireRule struct {
	Enabled                    bool
	Action, Protocol, Priority int
	Ports                      []string
	Groups                     []string `json:"source_groups"`
}

type wireChain struct {
	Enabled bool
	Kind    int `json:"chain_type"`
	Default int `json:"default_action"`
	Rules   []wireRule
}

func inspect(t *testing.T, acl map[string]any) map[int]wireChain {
	t.Helper()
	var msg struct {
		ACL struct{ Chains []wireChain } `json:"acl_v1"`
	}
	b, err := json.Marshal(acl)
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(b, &msg); err != nil {
		t.Fatal(err)
	}
	out := map[int]wireChain{}
	for _, c := range msg.ACL.Chains {
		if !c.Enabled || c.Default != 2 || c.Rules == nil || out[c.Kind].Enabled {
			t.Fatalf("invalid chain: %s", b)
		}
		prev := 65536
		for _, r := range c.Rules {
			if !r.Enabled || r.Priority >= prev || r.Priority < 1 || len(r.Groups) == 0 ||
				(r.Action != 1 && r.Action != 2) ||
				!((r.Protocol == 5 && len(r.Ports) == 0) ||
					((r.Protocol == 1 || r.Protocol == 2) && len(r.Ports) == 1)) {
				t.Fatalf("invalid rule: %s", b)
			}
			prev = r.Priority
		}
		out[c.Kind] = c
	}
	if !out[1].Enabled || !out[3].Enabled || len(out[3].Rules) != 0 {
		t.Fatalf("missing inbound ACL or open forwarding: %s", b)
	}
	return out
}

// Only models new flows. EasyTier tracks replies to outbound packets itself.
func (c wireChain) allows(m Member, proto, port int) bool {
	for _, r := range c.Rules {
		if r.Protocol != 5 && (r.Protocol != proto || !slices.Contains(r.Ports, strconv.Itoa(port))) {
			continue
		}
		for _, g := range Groups(m) {
			if slices.Contains(r.Groups, g) {
				return r.Action == 1
			}
		}
	}
	return c.Default == 1
}

func TestRoomRules(t *testing.T) {
	alice := Member{"687345a1-e789-456f-b1cc-ccef6b80cae7", "member", false}
	bob := Member{"bob", "member", false}
	owner := Member{"owner", "owner", false}
	admin := Member{"admin", "member", true}
	observer := Member{"view", "observer", false}
	bound := []Service{{"tcp", 25565}, {"udp", 19132}}
	for _, tc := range []struct {
		name, kind string
		dest       Member
		services   []Service
		want       [5]bool // player TCP, player UDP, other TCP, owner other TCP, admin other TCP
	}{
		{"game", "game", bob, bound, [5]bool{true, true, true, true, true}},
		{"isolated", "isolated", bob, bound, [5]bool{false, false, false, true, true}},
		{"host", "isolated", owner, nil, [5]bool{true, true, true, true, true}},
		{"protected host", "game", owner, bound, [5]bool{true, true, false, false, true}},
		{"protected admin", "game", admin, bound, [5]bool{true, true, false, false, true}},
		{"no public services", "game", admin, nil, [5]bool{false, false, false, false, true}},
		{"admins", "admin", admin, bound, [5]bool{false, false, false, false, true}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			c := inspect(t, ACL(tc.kind, tc.services, nil, tc.dest))
			in := c[1]
			got := [5]bool{in.allows(alice, 1, 25565), in.allows(alice, 2, 19132), in.allows(alice, 1, 19132),
				in.allows(owner, 1, 445), in.allows(admin, 1, 445)}
			if got != tc.want || in.allows(observer, 1, 25565) || c[2].Enabled {
				t.Fatalf("got %v want %v: %+v", got, tc.want, c)
			}
		})
	}
	for _, acl := range []map[string]any{
		ACL("game", bound, nil, observer), ACL("admin", nil, nil, bob), ACL("bad", nil, nil, admin),
		ACL("game", nil, nil, Member{"bob", "other", false}), ACL("game", []Service{{"tcp", 0}}, nil, bob),
	} {
		c := inspect(t, acl)
		if !c[2].Enabled || len(c[1].Rules)+len(c[2].Rules) != 0 {
			t.Fatalf("not locked: %+v", c)
		}
	}
	if Groups(Member{"bad,admin", "member", false}) != nil || Groups(Member{"id", "observer", true}) != nil {
		t.Fatal("untrusted group membership")
	}
}

func TestDirectedExceptions(t *testing.T) {
	a, b := Member{"a", "member", false}, Member{"b", "member", false}
	dest := Member{"host", "owner", true}
	services := []Service{{"tcp", 25565}}
	rules := []Rule{{"a", "host", Service{"tcp", 445}, "allow"}, {"a", "host", Service{"tcp", 25565}, "deny"}}
	acl := ACL("game", services, rules, dest)
	in := inspect(t, acl)[1]
	if !in.allows(a, 1, 445) || in.allows(a, 2, 445) || in.allows(b, 1, 445) ||
		in.allows(a, 1, 25565) || !in.allows(b, 1, 25565) {
		t.Fatalf("exceptions not applied to the intended device: %+v", in)
	}
	more := append([]Rule{{"b", "a", Service{"tcp", 80}, "deny"}}, rules...)
	if !reflect.DeepEqual(acl, ACL("game", services, more, dest)) {
		t.Fatal("unrelated target changed ACL")
	}
	if inspect(t, ACL("isolated", nil, rules, b))[1].allows(a, 1, 445) {
		t.Fatal("exception applied to wrong target")
	}
	// Explicit allow cannot expand an admin room, but a specific deny can
	// narrow access even for a device bearing the admin identity.
	admin := Member{"a", "member", true}
	in = inspect(t, ACL("admin", nil, rules, dest))[1]
	if in.allows(a, 1, 445) || in.allows(admin, 1, 25565) || !in.allows(admin, 1, 445) {
		t.Fatalf("admin-only policy not preserved: %+v", in)
	}
}

func TestValidate(t *testing.T) {
	s := Service{"tcp", 1}
	r := Rule{"a", "b", s, "allow"}
	if err := Validate("game", []Service{s, {"udp", 65535}}, []Rule{r, {"b", "a", s, "deny"}}); err != nil {
		t.Fatal(err)
	}
	for _, services := range [][]Service{{s, s}, {{"tcp", 0}}, {{"udp", 65536}}, {{"any", 80}}} {
		if Validate("game", services, nil) == nil {
			t.Fatalf("accepted %v", services)
		}
	}
	for _, rules := range [][]Rule{{r, r}, {r, {"a", "b", s, "deny"}}, {{"a", "a", s, "deny"}},
		{{"a", "b", s, "pass"}}, {{"", "b", s, "deny"}}, {{"a", "b", Service{"any", 80}, "deny"}}} {
		if Validate("admin", nil, rules) == nil {
			t.Fatalf("accepted %v", rules)
		}
	}
}

func TestRoomLimits(t *testing.T) {
	services := make([]Service, 65)
	rules := make([]Rule, 257)
	for i := range services {
		services[i] = Service{"udp", i + 1}
	}
	for i := range rules {
		rules[i] = Rule{"a", "b", Service{"tcp", i + 1}, "deny"}
	}
	if err := Validate("game", services[:64], rules[:256]); err != nil {
		t.Fatal(err)
	}
	if Validate("game", services, nil) == nil || Validate("game", nil, rules) == nil {
		t.Fatal("accepted excessive rule count")
	}
	inspect(t, ACL("game", services[:64], rules[:256], Member{"b", "owner", false}))
}
