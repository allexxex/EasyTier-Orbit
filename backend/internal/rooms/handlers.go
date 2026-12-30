package rooms

import (
	"encoding/json"
	"maps"
	"net/http"
	"slices"
	"strings"
	"time"
	"unicode"

	"etrooms/internal/policy"
	"github.com/google/uuid"
	"golang.org/x/crypto/bcrypt"
)

func goodText(s string, maxLen int) bool {
	return strings.TrimSpace(s) != "" && len([]rune(s)) <= maxLen && !strings.ContainsFunc(s, unicode.IsControl)
}
func (s *Service) register(w http.ResponseWriter, r *http.Request) error {
	if err := s.limit("register:"+s.ipOf(r), 20); err != nil {
		return err
	}
	var input struct {
		Hostname string `json:"hostname"`
		Platform string `json:"platform"`
		Password string `json:"registration_password"`
	}
	if err := parse(w, r, &input, true); err != nil {
		return err
	}
	if !goodText(input.Hostname, 100) || !goodText(input.Platform, 40) {
		return bad("invalid_device")
	}
	checked := s.snapshot().registrationHash()
	if checked != "" {
		if input.Password == "" {
			return &problem{403, "registration_password_required"}
		}
		if len(input.Password) > 72 || bcrypt.CompareHashAndPassword([]byte(checked), []byte(input.Password)) != nil {
			return &problem{403, "invalid_registration_password"}
		}
	}
	config, err := s.registrationConfig(r)
	if err != nil {
		return err
	}
	access, web := token(32), token(15)
	d := device{Device: Device{ID: uuid.NewString(), Hostname: input.Hostname, Platform: input.Platform, Created: time.Now().UTC()}, AccessHash: digest(access), WebHash: digest(web), Revision: 1}
	if err := s.insertDevice(d, checked); err != nil {
		return err
	}
	return write(w, 201, object{"device_id": d.ID, "token": access, "config_server": strings.TrimRight(config, "/") + "/" + web})
}

func (s *Service) insertDevice(d device, checked string) error {
	return s.update(func(st state) ([]event, error) {
		// Do not commit authorization from before a password change.
		if current := st.registrationHash(); current != "" && current != checked {
			if checked == "" {
				return nil, &problem{403, "registration_password_required"}
			}
			return nil, &problem{403, "invalid_registration_password"}
		}
		if len(st.Devices) >= 4096 {
			return nil, &problem{409, "device_limit"}
		}
		st.Devices[d.ID] = d
		return []event{{d.ID, "device.register", d.ID}}, nil
	})
}
func (s *Service) patchDevice(w http.ResponseWriter, req *http.Request) error {
	var input struct {
		Note               *string `json:"note"`
		Admin              *bool   `json:"admin"`
		Blocked            *bool   `json:"blocked"`
		ResetAdminPassword bool    `json:"reset_admin_password"`
	}
	if err := parse(w, req, &input, true); err != nil {
		return err
	}
	id := req.PathValue("did")
	grant, ok := s.getAdminSession(digest(bearer(req)))
	if !ok || grant.Restricted {
		return unauthorized
	}
	// Only the server owner controls administrator credentials.
	if grant.DeviceID != "" && (input.Admin != nil || input.ResetAdminPassword) {
		return forbidden
	}
	var initial string
	var createdHash string
	if input.ResetAdminPassword || input.Admin != nil && *input.Admin {
		initial = token(16)
		hash, err := bcrypt.GenerateFromPassword([]byte(initial), bcrypt.DefaultCost)
		if err != nil {
			return err
		}
		createdHash = string(hash)
	}
	issued := false
	err := s.update(func(st state) ([]event, error) {
		d, ok := st.Devices[id]
		if !ok {
			return nil, missing
		}
		if input.Note != nil {
			if *input.Note != "" && !goodText(*input.Note, 100) {
				return nil, bad("invalid_note")
			}
			d.Note = *input.Note
		}
		if input.Blocked != nil {
			if grant.DeviceID != "" && d.Admin {
				return nil, forbidden
			}
			d.Blocked = *input.Blocked
		}
		if input.Admin != nil {
			d.Admin = *input.Admin
		}
		if d.Blocked {
			d.Admin = false
		}
		if input.ResetAdminPassword && !d.Admin {
			return nil, bad("admin_not_assigned")
		}
		if !d.Admin {
			d.AdminHash = ""
			d.MustChangeAdminPassword = false
		} else if createdHash != "" && (input.ResetAdminPassword || d.AdminHash == "") {
			d.AdminHash = createdHash
			d.MustChangeAdminPassword = true
			issued = true
		}
		st.Devices[id] = d
		for _, m := range st.Members {
			if m.DeviceID != id {
				continue
			}
			if d.Blocked || st.Rooms[m.RoomID].Kind == "admin" && !d.Admin {
				st.drop(m.RoomID, id)
				continue
			}
			if d.Admin && m.Role == "observer" {
				return nil, bad("admin_cannot_observe")
			}
		}
		return []event{{"admin", "device.update", id}}, nil
	})
	if err != nil {
		return err
	}
	result := s.snapshot().Devices[id]
	if issued {
		return write(w, 200, struct {
			Device
			Initial string `json:"initial_admin_password"`
		}{result.Device, initial})
	}
	return write(w, 200, result.Device)
}
func (s *Service) join(w http.ResponseWriter, req *http.Request) error {
	d, err := s.authenticate(req)
	if err != nil {
		return err
	}
	var in struct {
		Code     string `json:"room_code"`
		Password string `json:"password"`
	}
	if err = parse(w, req, &in, true); err != nil {
		return err
	}
	in.Code = strings.ToUpper(strings.TrimSpace(in.Code))
	if err = s.limit("join:"+s.ipOf(req), 20); err != nil {
		return err
	}
	if len(in.Code) != 6 || len(in.Password) > 72 {
		return forbidden
	}
	var found room
	for _, r := range s.snapshot().Rooms {
		if r.Code == in.Code {
			found = r
			break
		}
	}
	if found.ID != "" {
		if err = s.limit("room:"+found.ID, 30); err != nil {
			return err
		}
	}
	hash := []byte(found.PasswordHash)
	if len(hash) == 0 {
		hash = []byte(s.adminHash())
	}
	// Do the same password work on missing, private and code-only rooms.
	// The fallback hash is only a timing pad and must never authorize a join.
	match := bcrypt.CompareHashAndPassword(hash, []byte(in.Password)) == nil
	codeOnly := found.CodeOnly && found.PasswordHash == "" && in.Password == ""
	protected := !found.CodeOnly && found.PasswordHash != "" && match
	if !found.SelfJoin || (!codeOnly && !protected) {
		return forbidden
	}
	err = s.update(func(st state) ([]event, error) {
		r, err := st.findRoom(found.ID)
		if err != nil || r.Code != in.Code || r.CodeOnly != found.CodeOnly || r.PasswordHash != found.PasswordHash || r.Kind == "admin" || !r.SelfJoin {
			return nil, forbidden
		}
		if err = st.assign(r, d.ID, "member", "code"); err != nil {
			return nil, err
		}
		return []event{{d.ID, "member.join", r.ID}}, nil
	})
	if err != nil {
		return err
	}
	return write(w, 202, object{"room_id": found.ID, "accepted": true})
}

func (s *Service) toggle(w http.ResponseWriter, req *http.Request) error {
	d, err := s.authenticate(req)
	if err != nil {
		return err
	}
	var body struct {
		Enabled *bool `json:"enabled"`
	}
	if err = parse(w, req, &body, true); err != nil {
		return err
	}
	if body.Enabled == nil {
		return bad("enabled_required")
	}
	k := key(req.PathValue("rid"), d.ID)
	err = s.update(func(st state) ([]event, error) {
		m, ok := st.Members[k]
		if !ok {
			return nil, missing
		}
		if *body.Enabled && !st.Rooms[m.RoomID].active(time.Now()) {
			return nil, forbidden
		}
		m.Enabled = *body.Enabled
		st.Members[k] = m
		return []event{{d.ID, "member.toggle", k}}, nil
	})
	if err != nil {
		return err
	}
	return write(w, 202, object{"accepted": true})
}

type edit struct {
	Name     *string           `json:"name"`
	Cover    *string           `json:"cover"`
	Kind     *string           `json:"type"`
	Password *string           `json:"password"`
	CodeOnly *bool             `json:"code_only"`
	Max      *int              `json:"max_members"`
	Enabled  *bool             `json:"enabled"`
	Expires  json.RawMessage   `json:"expires_at"`
	Services *[]policy.Service `json:"services"`
	Rules    *[]policy.Rule    `json:"rules"`
	Avoid    json.RawMessage   `json:"avoid_subnets"`
}

func (st state) newRoom(avoid *subnetAvoidance) (room, error) {
	taken := map[string]bool{}
	for _, retired := range st.RetiredInstances {
		taken[retired.Subnet] = true
	}
	for _, r := range st.Rooms {
		taken[r.Subnet] = true
		taken[r.Code] = true
	}
	code := newCode()
	for taken[code] {
		code = newCode()
	}
	subnet, err := allocateSubnet(st.subnetPool(), taken, avoid)
	if err != nil {
		return room{}, err
	}
	return room{Room: Room{ID: uuid.NewString(), Kind: "game", Code: code, Subnet: subnet, NetworkName: "room-" + token(16), Enabled: true, Max: 254, Services: []policy.Service{}, Rules: []policy.Rule{}, Created: time.Now().UTC()}, Secret: token(32)}, nil
}
func (s *Service) editRoom(w http.ResponseWriter, req *http.Request) error {
	var in edit
	if err := parse(w, req, &in, true); err != nil {
		return err
	}
	id := req.PathValue("rid")
	create := id == ""
	var avoid *subnetAvoidance
	if in.Avoid != nil {
		if !create {
			return bad("invalid_subnet_avoidance")
		}
		var err error
		avoid, err = parseSubnetAvoidance(in.Avoid)
		if err != nil {
			return err
		}
	}
	if in.CodeOnly != nil && *in.CodeOnly && in.Password != nil {
		return bad("invalid_join_mode")
	}
	var hash string
	if in.Password != nil && *in.Password != "" {
		if len(*in.Password) < 6 || len(*in.Password) > 72 || strings.TrimSpace(*in.Password) == "" {
			return bad("password_length_6_to_72_bytes")
		}
		p, err := bcrypt.GenerateFromPassword([]byte(*in.Password), bcrypt.DefaultCost)
		if err != nil {
			return err
		}
		hash = string(p)
	}
	err := s.update(func(st state) ([]event, error) {
		var r room
		var err error
		action := "room.update"
		if create {
			r, err = st.newRoom(avoid)
			if err == nil {
				r.PeerURLs, err = s.newRoomPeers(st)
			}
			id = r.ID
			action = "room.create"
		} else {
			r, err = st.findRoom(id)
		}
		if err != nil {
			return nil, err
		}
		if create && len(s.opt.NetworkPool) > 0 {
			free := st.available(s.opt.NetworkPool)
			if len(free) == 0 {
				return nil, &problem{409, "relay_pool_exhausted"}
			}
			r.NetworkName = free[0]
		}
		if in.Name != nil {
			r.Name = strings.TrimSpace(*in.Name)
		}
		if !goodText(r.Name, 80) {
			return nil, bad("invalid_name")
		}
		if in.Cover != nil {
			switch *in.Cover {
			case "", "forest", "city", "desert", "alpine":
				r.Cover = *in.Cover
			default:
				return nil, bad("invalid_cover")
			}
		}
		if in.Kind != nil {
			if !create && r.Kind != *in.Kind && (*in.Kind == "admin" || r.Kind == "admin") {
				return nil, bad("admin_room_type_immutable")
			}
			r.Kind = *in.Kind
		}
		if in.Enabled != nil {
			r.Enabled = *in.Enabled
		}
		// Preserve the legacy contract: an empty password disables self-join.
		// Only an explicit admin choice can open a room to code-only access.
		if in.CodeOnly != nil && *in.CodeOnly {
			r.CodeOnly, r.SelfJoin, r.PasswordHash = true, true, ""
		} else if in.Password != nil {
			r.CodeOnly = false
			r.PasswordHash = hash
			r.SelfJoin = hash != ""
		} else if in.CodeOnly != nil && r.CodeOnly {
			r.CodeOnly, r.SelfJoin = false, false
		}
		if !create && (in.Password != nil || in.CodeOnly != nil) {
			action = "room.password"
		}
		if r.Kind == "admin" {
			if r.SelfJoin {
				return nil, bad("admin_self_join_forbidden")
			}
			r.Code = ""
		}
		if in.Max != nil {
			r.Max = *in.Max
		}
		if r.Max < 1 || r.Max > 254 || r.Max < len(st.roomMembers(id)) {
			return nil, bad("invalid_max_members")
		}
		if in.Expires != nil {
			r.Expires = nil
			if json.Unmarshal(in.Expires, &r.Expires) != nil || r.expired(time.Now()) {
				return nil, bad("invalid_expiration")
			}
		}
		if in.Services != nil {
			r.Services = *in.Services
		}
		if in.Rules != nil {
			r.Rules = *in.Rules
		}
		if err = st.validateRules(r); err != nil {
			return nil, err
		}
		st.Rooms[id] = r
		return []event{{"admin", action, id}}, nil
	})
	if err != nil {
		return err
	}
	status := 200
	if create {
		status = 201
	}
	return write(w, status, s.snapshot().Rooms[id].Room)
}
func (s *Service) deleteRoom(w http.ResponseWriter, r *http.Request) error {
	id := r.PathValue("rid")
	err := s.update(func(st state) ([]event, error) {
		if _, err := st.findRoom(id); err != nil {
			return nil, err
		}
		st.removeRoom(id)
		return []event{{"admin", "room.delete", id}}, nil
	})
	if err != nil {
		return err
	}
	return write(w, 202, object{"accepted": true})
}
func (s *Service) editMember(w http.ResponseWriter, r *http.Request) error {
	id, did := r.PathValue("rid"), r.PathValue("did")
	in := struct {
		Role string `json:"role"`
	}{"member"}
	if r.Method == "PUT" {
		if err := parse(w, r, &in, true); err != nil {
			return err
		}
	}
	err := s.update(func(st state) ([]event, error) {
		room, err := st.findRoom(id)
		if err != nil {
			return nil, err
		}
		k := key(id, did)
		if r.Method == "DELETE" {
			if _, ok := st.Members[k]; !ok {
				return nil, missing
			}
			room.Kicked = maps.Clone(room.Kicked)
			if room.Kicked == nil {
				room.Kicked = map[string]bool{}
			}
			room.Kicked[did] = true
			st.Rooms[id] = room
			st.drop(id, did)
			return []event{{"admin", "member.remove", k}}, nil
		}
		if err = st.assign(room, did, in.Role, "drag"); err != nil {
			return nil, err
		}
		return []event{{"admin", "member.assign." + in.Role, k}}, nil
	})
	if err != nil {
		return err
	}
	return write(w, 202, object{"accepted": true})
}

// Pre-approved names allow new rooms to start without touching either relay.
// A retired name may still have old sessions on a disconnected relay.
func (st state) available(pool []string) []string {
	used := maps.Clone(st.Retired)
	for _, r := range st.Rooms {
		used[r.NetworkName] = true
	}
	out := []string{}
	for _, name := range pool {
		if !used[name] {
			out = append(out, name)
		}
	}
	return out
}
func (s *Service) relayNames(w http.ResponseWriter, r *http.Request) error {
	st := s.snapshot()
	out := st.available(s.opt.NetworkPool)
	free := len(out)
	for _, room := range st.Rooms {
		out = append(out, room.NetworkName)
	}
	slices.Sort(out)
	return write(w, 200, object{"networks": out, "pool_enabled": len(s.opt.NetworkPool) > 0, "available": free})
}
