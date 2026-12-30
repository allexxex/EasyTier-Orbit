package rooms

import (
	"net/http"
	"time"
)

// An unupgraded device never opts in. Once opted in, each newly assigned
// instance is withheld from the webhook until the device has checked its /24.
// This is independent of membership, credential rotation and the user's switch.
func (d device) allowsNetwork(m member) bool {
	return d.GuardHash == "" || m.GuardIP != "" && m.GuardIP == m.IP
}

// The optional Windows service receives only this domain-separated credential,
// never the interactive user's device bearer. It cannot join or toggle rooms,
// read the roster, access administration, or opt another device into the guard.
const guardScope = "orbit-network-guard-v1:"

type guardDecision struct {
	Instance string `json:"instance_id"`
	IP       string `json:"virtual_ip"`
	Allowed  *bool  `json:"allowed"`
}

func (s *Service) networkGuard(w http.ResponseWriter, r *http.Request) error {
	if r.Method != http.MethodGet && r.Method != http.MethodPut {
		return &problem{http.StatusMethodNotAllowed, "method_not_allowed"}
	}
	if r.URL.RawQuery != "" || r.URL.ForceQuery {
		return bad("invalid_network_guard")
	}
	raw := bearer(r)
	if len(raw) != 64 {
		return unauthorized
	}
	hash := digest(raw)
	var d device
	var desktop bool
	for _, candidate := range s.snapshot().Devices {
		desktop = matches(hash, candidate.AccessHash)
		if desktop || matches(hash, candidate.GuardHash) {
			d = candidate
			break
		}
	}
	if d.ID == "" {
		return unauthorized
	}
	if d.Blocked {
		return forbidden
	}
	if r.Method == http.MethodGet {
		st := s.snapshot()
		current := st.Devices[d.ID]
		if current.Blocked || current.ID == "" {
			return forbidden
		}
		now := time.Now()
		items := []object{}
		for _, m := range st.Members {
			if m.DeviceID == d.ID && st.eligible(m, now) {
				items = append(items, object{"instance_id": m.InstanceID, "virtual_ip": m.IP, "network_allowed": current.allowsNetwork(m)})
			}
		}
		return write(w, 200, object{"device_id": d.ID, "rooms": items})
	}
	var body struct {
		Rooms []guardDecision `json:"rooms"`
	}
	if err := parse(w, r, &body, true); err != nil {
		return err
	}
	if body.Rooms == nil || len(body.Rooms) > 1024 {
		return bad("invalid_network_guard")
	}
	if err := s.limit("guard:"+d.ID, 60); err != nil {
		return err
	}
	err := s.update(func(st state) ([]event, error) {
		current, ok := st.Devices[d.ID]
		if !ok || current.Blocked || !(desktop && matches(hash, current.AccessHash) || matches(hash, current.GuardHash)) {
			return nil, forbidden
		}
		if current.GuardHash == "" {
			current.GuardHash = digest(digest(guardScope + raw))
			current.Revision++
			st.Devices[d.ID] = current
		}
		now := time.Now()
		owned := make(map[string]string)
		for k, m := range st.Members {
			if m.DeviceID == d.ID && st.eligible(m, now) {
				owned[m.InstanceID] = k
			}
		}
		for _, decision := range body.Rooms {
			k, ok := owned[decision.Instance]
			m := st.Members[k]
			// A concurrent removal/reassignment must not authorize a different
			// instance. Reject duplicates and roll back the entire transaction.
			if !ok || decision.Allowed == nil || decision.IP != m.IP {
				return nil, conflict
			}
			delete(owned, decision.Instance)
			m.GuardIP = ""
			if *decision.Allowed {
				m.GuardIP = m.IP
			}
			st.Members[k] = m
		}
		return nil, nil
	})
	if err != nil {
		return err
	}
	return write(w, 200, object{"accepted": true})
}
