// Package policy compiles room membership into EasyTier 2.6.4 credential
// groups and per-instance ACLs. Group names are scoped by the room network.
package policy

import (
	"fmt"
	"regexp"
	"strconv"
)

type Service struct {
	Protocol string `json:"protocol"`
	Port     int    `json:"port"`
}

type Rule struct {
	SourceID string `json:"source_id"`
	TargetID string `json:"target_id"`
	Service
	Action string `json:"action"`
}

type Member struct {
	DeviceID, Role string
	Admin          bool
}

const (
	maxServices = 64
	maxRules    = 256

	// EasyTier src/proto/acl.proto. Protocol 0 is unspecified, not Any.
	tcp   = 1
	udp   = 2
	all   = 5
	allow = 1
	drop  = 2
)

// Preserve the complete device ID. Disallow delimiters in credential groups.
var validID = regexp.MustCompile(`^[A-Za-z0-9_-]{1,64}$`)

func deviceGroup(id string) string { return "d-" + id }

func validMember(m Member) bool {
	return validID.MatchString(m.DeviceID) &&
		(m.Role == "owner" || m.Role == "member" || (m.Role == "observer" && !m.Admin))
}

// Groups returns only issuer-signed identities. No group secrets are sent to
// clients. Changes to the role or admin flag require a new credential.
func Groups(m Member) []string {
	if !validMember(m) {
		return nil
	}
	groups := []string{m.Role, deviceGroup(m.DeviceID)}
	if m.Admin {
		groups = append(groups, "admin")
	}
	return groups
}

func (s Service) valid() bool {
	return (s.Protocol == "tcp" || s.Protocol == "udp") && s.Port >= 1 && s.Port <= 65535
}

// Validate checks syntax and conflicts. The room store checks that both ends
// are current members, allow rules omit observers, and admin rooms contain admins only.
func Validate(kind string, services []Service, rules []Rule) error {
	if kind != "game" && kind != "isolated" && kind != "admin" {
		return fmt.Errorf("invalid room type")
	}
	if len(services) > maxServices || len(rules) > maxRules {
		return fmt.Errorf("limit is %d services and %d exceptions per room", maxServices, maxRules)
	}
	seen := make(map[Service]bool, len(services))
	for i, s := range services {
		if !s.valid() {
			return fmt.Errorf("service %d requires tcp or udp and a port in 1..65535", i+1)
		}
		if seen[s] {
			return fmt.Errorf("duplicate service %d", i+1)
		}
		seen[s] = true
	}
	exceptions := make(map[Rule]bool, len(rules))
	for i, r := range rules {
		if !validID.MatchString(r.SourceID) || !validID.MatchString(r.TargetID) || r.SourceID == r.TargetID {
			return fmt.Errorf("exception %d requires two distinct devices", i+1)
		}
		if !r.Service.valid() || (r.Action != "allow" && r.Action != "deny") {
			return fmt.Errorf("exception %d requires tcp or udp, a port in 1..65535, and allow or deny", i+1)
		}
		r.Action = "" // Exactly one decision per directed service.
		if exceptions[r] {
			return fmt.Errorf("duplicate or conflicting exception %d", i+1)
		}
		exceptions[r] = true
	}
	return nil
}

type object = map[string]any

// ACL returns the network_config.acl value. Ingress on the destination enforces
// isolation: in 2.6.4, outbound ACL runs before the destination peer is resolved.
// Other than observers, clients need egress for replies to allowed connections.
func ACL(kind string, services []Service, rules []Rule, target Member) map[string]any {
	in := make([]object, 0)
	locked := !validMember(target) || target.Role == "observer" ||
		(kind == "admin" && !target.Admin) || Validate(kind, services, rules) != nil
	if !locked {
		in = inbound(kind, services, rules, target)
	}
	chains := []object{
		{"name": "in", "chain_type": 1, "enabled": true, "default_action": drop, "rules": in},
		{"name": "forward", "chain_type": 3, "enabled": true, "default_action": drop, "rules": []object{}},
	}
	if locked {
		chains = append(chains, object{"name": "out", "chain_type": 2, "enabled": true, "default_action": drop, "rules": []object{}})
	}
	return object{"acl_v1": object{"chains": chains}}
}

func inbound(kind string, services []Service, exceptions []Rule, target Member) []object {
	var rules []object
	// Higher numbers match first. Only matching exceptions consume priority
	// slots, so changing another target's policy does not change this ACL.
	add := func(groups []string, action int, s Service) {
		priority := 1000 - len(rules)
		r := object{
			"name": "in-" + strconv.Itoa(priority), "priority": priority, "enabled": true,
			"action": action, "source_groups": groups, "protocol": all,
		}
		if s.Port != 0 {
			r["protocol"] = tcp
			if s.Protocol == "udp" {
				r["protocol"] = udp
			}
			r["ports"] = []string{strconv.Itoa(s.Port)}
		}
		rules = append(rules, r)
	}
	for _, r := range exceptions {
		if r.TargetID != target.DeviceID {
			continue
		}
		action := drop
		if r.Action == "allow" {
			if kind == "admin" {
				continue // Never broaden the admin-only group.
			}
			action = allow
		}
		add([]string{deviceGroup(r.SourceID)}, action, r.Service)
	}
	add([]string{"admin"}, allow, Service{})
	players := []string{"owner", "member"}
	switch {
	case kind == "admin":
		// Only administrator devices can initiate connections.
	case target.Admin || (target.Role == "owner" && len(services) > 0):
		// No implicit all-ports access to an administrator's computer.
		for _, s := range services {
			add(players, allow, s)
		}
	case kind == "game" || target.Role == "owner":
		add(players, allow, Service{})
	default:
		add([]string{"owner"}, allow, Service{})
	}
	return rules
}
