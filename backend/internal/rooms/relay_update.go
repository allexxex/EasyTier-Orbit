package rooms

import (
	"maps"
	"net/http"
	"regexp"
	"time"
)

// Fleet state lives only in the private settings record. A profile gets one
// random enrollment credential, never the owner's session or a shared fleet key.
// A pending replacement becomes active on first use so merely downloading a
// profile does not silently cut off an already running node.
type relayEnrollment struct {
	Origin string `json:"origin"`
	Token  string `json:"token"`
}

type relayFleet struct {
	Enabled    bool
	Channel    string
	Generation int64
	LastCycle  string
	Nodes      map[string]managedRelay
}

type managedRelay struct {
	Hash, NextHash string
	NextUntil      int64
	Seen           int64
	Report         relayReport
	Job            relayJob
}

type relayJob struct {
	Generation           int64
	Action, Channel      string
	Expires, LeasedUntil int64
	Started              bool
}

type relayReport struct {
	Version       string `json:"version"`
	CoreVersion   string `json:"core_version"`
	Generation    int64  `json:"generation"`
	Result        string `json:"result"`
	Available     string `json:"available,omitempty"`
	CoreAvailable string `json:"core_available,omitempty"`
}

var coreVersion = regexp.MustCompile("^[0-9]{1,3}[.][0-9]{1,3}[.][0-9]{1,4}$")

func (r relayReport) valid() bool {
	if !updateVersion.MatchString(r.Version) || !coreVersion.MatchString(r.CoreVersion) ||
		r.Generation < 0 || r.Generation > 1<<53-1 ||
		r.Available != "" && !updateVersion.MatchString(r.Available) ||
		r.CoreAvailable != "" && !coreVersion.MatchString(r.CoreAvailable) {
		return false
	}
	switch r.Result {
	case "idle", "checking", "updating", "up_to_date", "available", "updated", "failed", "rolled_back":
		return true
	}
	return false
}

func (d roomDefaults) fleetCopy() relayFleet {
	fleet := relayFleet{Channel: "stable"}
	if d.Fleet != nil {
		fleet = *d.Fleet
		fleet.Nodes = maps.Clone(fleet.Nodes)
	}
	if fleet.Nodes == nil {
		fleet.Nodes = make(map[string]managedRelay)
	}
	return fleet
}

func (st state) enrollRelay(endpoint string) *relayEnrollment {
	d := st.Settings[defaultsKey]
	fleet := d.fleetCopy()
	credential := &relayEnrollment{Origin: d.DeviceURL, Token: token(32)}
	member := fleet.Nodes[endpoint]
	member.NextHash = digest(credential.Token)
	member.NextUntil = time.Now().Add(24 * time.Hour).Unix()
	fleet.Nodes[endpoint] = member
	d.Fleet = &fleet
	st.Settings[defaultsKey] = d
	return credential
}

func (j relayJob) live(now int64) bool {
	return j.Action != "" && now < j.Expires && (j.LeasedUntil == 0 || now < j.LeasedUntil)
}

func (f relayFleet) busy(now int64) bool {
	for _, n := range f.Nodes {
		if n.Job.live(now) {
			return true
		}
	}
	return false
}

// Schedule only nodes that were bound at the time of the owner's decision.
// Do not accidentally apply a stale, previously confirmed update to a new node.
func (f *relayFleet) enqueue(action, channel string, now time.Time) int {
	f.Generation = max(now.UnixMilli(), f.Generation+1)
	count := 0
	for endpoint, n := range f.Nodes {
		if n.Hash == "" || n.Job.live(now.Unix()) {
			continue
		}
		n.Job = relayJob{Generation: f.Generation, Action: action, Channel: channel, Expires: now.Add(24 * time.Hour).Unix()}
		f.Nodes[endpoint] = n
		count++
	}
	return count
}

func (f *relayFleet) scheduled(now time.Time) {
	// Heartbeats are the clock. No separate daemon, network listener, or
	// autonomous node timer can start an upgrade after the owner turns it off.
	day := now.Format("2006-01-02")
	if !f.Enabled || f.LastCycle >= day || now.Hour()*60+now.Minute() < 255 || f.busy(now.Unix()) {
		return
	}
	f.LastCycle = day
	f.enqueue("apply", f.Channel, now)
}

func (f *relayFleet) cancelPendingExcept(now int64, keepChannel string) {
	for address, n := range f.Nodes {
		// A leased command may be in transit, lost, or still downloading.
		// Only a persisted final grant may survive cancellation. Retaining
		// that grant also prevents concurrent restarts after a policy change.
		if n.Job.live(now) && (n.Job.Started || n.Job.Channel == keepChannel) {
			continue
		}
		if n.Job.Generation == n.Report.Generation && n.Report.Result == "updating" {
			n.Report.Result = "idle"
		}
		n.Job = relayJob{}
		f.Nodes[address] = n
	}
}

func (f *relayFleet) cancelPending(now int64) {
	f.cancelPendingExcept(now, "")
}

func (s *Service) requestRelayUpdate(w http.ResponseWriter, r *http.Request) error {
	if err := s.limit("relay-update:"+s.ipOf(r), 30); err != nil {
		return err
	}
	r.Body = http.MaxBytesReader(w, r.Body, 512)
	var cmd hubUpdateRequest
	if err := parse(w, r, &cmd, true); err != nil {
		return err
	}
	if !cmd.valid() && !(cmd.Action == "cancel" && (cmd.Channel == "stable" || cmd.Channel == "preview")) {
		return bad("invalid_relay_update_request")
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	grant, ok := s.getAdminSession(digest(bearer(r)))
	if !ok {
		return unauthorized
	}
	if grant.DeviceID != "" || grant.Restricted || !s.opt.Quick {
		return forbidden
	}
	next := s.st.clone()
	d := next.Settings[defaultsKey]
	fleet := d.fleetCopy()
	now := time.Now()
	count := 0
	switch cmd.Action {
	case "check", "apply":
		if fleet.busy(now.Unix()) {
			return &problem{409, "relay_update_busy"}
		}
		count = fleet.enqueue(cmd.Action, cmd.Channel, now)
		if count == 0 {
			return &problem{409, "relay_update_unbound"}
		}
	case "enable":
		// A manually started rollout can use a different channel even if
		// scheduling is disabled or the previous scheduled channel matches.
		fleet.cancelPendingExcept(now.Unix(), cmd.Channel)
		fleet.Enabled = true
		fleet.Channel = cmd.Channel
		// Enabling a schedule in the afternoon does not immediately restart a node.
		if now.Hour()*60+now.Minute() >= 255 {
			fleet.LastCycle = now.Format("2006-01-02")
		}
	case "disable":
		fleet.Enabled = false
		fleet.cancelPending(now.Unix())
	case "cancel":
		fleet.cancelPending(now.Unix())
	}
	d.Fleet = &fleet
	next.Settings[defaultsKey] = d
	if err := s.persist(next, []event{{"owner", "relay.update." + cmd.Action, cmd.Channel}}); err != nil {
		return err
	}
	return write(w, http.StatusAccepted, object{"accepted": true, "queued": count})
}

func (f *relayFleet) receive(endpoint string, report relayReport, now time.Time) object {
	at := now.Unix()
	member := f.Nodes[endpoint]
	member.Seen = at
	member.Report = report
	if j := member.Job; j.LeasedUntil != 0 && report.Generation == j.Generation &&
		report.Result != "checking" && report.Result != "updating" && report.Result != "idle" {
		member.Job = relayJob{}
	}
	f.Nodes[endpoint] = member
	f.scheduled(now)
	member = f.Nodes[endpoint]
	reply := object{"enabled": f.Enabled, "channel": f.Channel, "generation": report.Generation, "action": "none"}
	job := member.Job
	if report.Result == "checking" || report.Result == "updating" {
		// Agents renew authorization before touching a running service. Never
		// echo a generation supplied by an expired or replaced agent.
		if !job.live(at) || job.LeasedUntil == 0 || job.Generation != report.Generation ||
			(job.Action == "apply") != (report.Result == "updating") {
			reply["generation"] = int64(0)
			member.Report.Result = "idle"
			f.Nodes[endpoint] = member
		} else if !job.Started && (job.Action == "check" || report.Available != "" || report.CoreAvailable != "") {
			// relay_update.perform sends candidate versions only in its final
			// request, after download and health checks, just before activate().
			// The server persists this state before replying. A lost final
			// response must not free the activation slot early.
			member.Job.Started = true
			if job.Action == "apply" {
				member.Job.LeasedUntil = now.Add(15 * time.Minute).Unix()
				member.Job.Expires = max(member.Job.Expires, member.Job.LeasedUntil)
			}
			f.Nodes[endpoint] = member
		}
		return reply
	}
	if !job.live(at) || job.Started || report.Generation >= job.Generation {
		return reply
	}
	if job.Action == "apply" {
		for other, node := range f.Nodes {
			if other != endpoint && node.Job.Action == "apply" && node.Job.live(at) && node.Job.LeasedUntil != 0 {
				return reply
			}
		}
	}
	// Redispatch the same generation if the HTTP response was lost; an agent
	// persists the generation before applying. Never extend an old lease.
	if member.Job.LeasedUntil == 0 {
		member.Job.LeasedUntil = now.Add(15 * time.Minute).Unix()
		member.Job.Expires = max(member.Job.Expires, member.Job.LeasedUntil)
		f.Nodes[endpoint] = member
	}
	reply["action"], reply["generation"], reply["channel"] = job.Action, job.Generation, job.Channel
	return reply
}

func (s *Service) relayHeartbeat(w http.ResponseWriter, r *http.Request) error {
	if err := s.limit("relay-heartbeat:"+s.ipOf(r), 100); err != nil {
		return err
	}
	key := bearer(r)
	if !lowerHex(key, 64) || len(r.Header.Values("Authorization")) != 1 || r.URL.RawQuery != "" || r.URL.ForceQuery {
		return unauthorized
	}
	r.Body = http.MaxBytesReader(w, r.Body, 1024)
	var report relayReport
	if err := parse(w, r, &report, true); err != nil {
		return err
	}
	if !report.valid() {
		return bad("invalid_relay_report")
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	now := time.Now()
	next := s.st.clone()
	d := next.Settings[defaultsKey]
	fleet := d.fleetCopy()
	hash := digest(key)
	events := []event{}
	var endpoint string
	for address, n := range fleet.Nodes {
		if matches(hash, n.Hash) {
			endpoint = address
			break
		}
		if now.Unix() < n.NextUntil && matches(hash, n.NextHash) {
			if n.Job.live(now.Unix()) && n.Job.Started && n.Job.Action == "apply" {
				return &problem{409, "relay_update_busy"}
			}
			endpoint = address
			fleet.Nodes[address] = managedRelay{Hash: hash}
			events = append(events, event{"relay", "relay.enroll", address})
			break
		}
	}
	if endpoint == "" || relays(s.defaultPeers(s.st)).protocols["tcp://"+endpoint] == "" {
		return unauthorized
	}
	reply := fleet.receive(endpoint, report, now)
	d.Fleet = &fleet
	next.Settings[defaultsKey] = d
	if err := s.persist(next, events); err != nil {
		return err
	}
	return write(w, http.StatusOK, reply)
}

func (s *Service) relayUpdateStatus(st state, set relaySet, now time.Time) any {
	if !s.opt.Quick {
		return nil
	}
	fleet := st.Settings[defaultsKey].fleetCopy()
	nodes := make([]object, 0, len(set.addresses))
	for _, address := range set.addresses {
		n := fleet.Nodes[address]
		bound := n.Hash != ""
		item := object{"endpoint": address, "bound": bound, "online": bound && now.Unix()-n.Seen < 240,
			"enrolling": n.NextUntil > now.Unix(), "last_seen": n.Seen, "version": n.Report.Version,
			"core_version": n.Report.CoreVersion, "result": n.Report.Result, "available": n.Report.Available,
			"core_available": n.Report.CoreAvailable}
		if n.Job.live(now.Unix()) {
			item["pending"] = n.Job.Action
			item["running"] = n.Job.Started
			item["channel"] = n.Job.Channel
		} else if n.Job.Action != "" {
			item["expired"] = true
		}
		nodes = append(nodes, item)
	}
	return object{"enabled": fleet.Enabled, "channel": fleet.Channel, "busy": fleet.busy(now.Unix()), "nodes": nodes}
}
