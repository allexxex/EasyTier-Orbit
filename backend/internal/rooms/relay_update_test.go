package rooms

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

const heartbeatPath = "/api/relay/heartbeat"
const relayUpdatePath = "/api/admin/relay-update"

func TestRelayUpdatesOwnerEnrollmentRolloutAndPersistence(t *testing.T) {
	f := quickFixture(t)
	const a, b = "10.123.1.3:21010", "10.123.1.4:21010"
	peers := []string{"tcp://" + a, "tcp://" + b}
	f.call(200, "PATCH", settingsPath, f.admin, object{"peers": peers, "device_url": "https://devices.test:2443"})
	requestUpdate := func(action string, want int) object {
		return f.call(want, "POST", relayUpdatePath, f.admin, object{"channel": "preview", "action": action})
	}
	requestUpdate("apply", 409)
	first := f.call(200, "POST", profilePath, f.admin, object{"endpoint": a, "managed": true})["update"].(object)
	if first["origin"] != "https://devices.test:2443" {
		t.Fatal("wrong origin")
	}
	keyA := first["token"].(string)
	ticket := f.call(201, "POST", codePath, f.admin, object{"endpoint": b, "managed": true})
	claimed := f.call(200, "POST", claimPath, "", object{"code": ticket["code"]})
	keyB := claimed["update"].(object)["token"].(string)
	if !lowerHex(keyA, 64) || !lowerHex(keyB, 64) || keyA == keyB {
		t.Fatal("node credentials")
	}
	report := func(key string, gen any, result string) object {
		return f.call(200, "POST", heartbeatPath, key, object{"generation": gen, "result": result,
			"version": hubVersion, "core_version": "2.6.4"})
	}
	idle := object{"version": hubVersion, "core_version": "2.6.4", "generation": 0, "result": "idle"}
	for _, key := range []string{"", token(32), f.admin, f.s.mesh.Secret} {
		f.call(401, "POST", heartbeatPath, key, idle)
	}
	if request(f.adminAPI, "POST", heartbeatPath, keyA, "", idle).Code != 404 ||
		request(f.deviceAPI, "POST", relayUpdatePath, keyA, "", object{"action": "apply", "channel": "preview"}).Code != 404 {
		t.Fatal("port separation")
	}
	for _, key := range []string{keyA, keyB} {
		if step := report(key, 0, "idle"); step["action"] != "none" || step["enabled"] != false || step["channel"] != "stable" {
			t.Fatal("bad default policy")
		}
	}
	for _, path := range []string{"/api/admin/audit", settingsPath, "/api/admin/rooms"} {
		body := request(f.adminAPI, "GET", path, f.admin, "", nil).Body.String()
		for _, secret := range []string{keyA, keyB, digest(keyA), digest(keyB)} {
			if strings.Contains(body, secret) {
				t.Fatal("credential leaked")
			}
		}
	}
	badReport := object{"version": hubVersion, "core_version": "2.6.4", "generation": 0, "result": "idle", "endpoint": b}
	f.call(400, "POST", heartbeatPath, keyA, badReport)
	delete(badReport, "endpoint")
	badReport["core_version"] = "https://example.test"
	f.call(400, "POST", heartbeatPath, keyA, badReport)
	f.call(400, "POST", relayUpdatePath, f.admin, object{"action": "apply", "channel": "preview", "url": "https://example.test"})
	f.call(400, "POST", relayUpdatePath, f.admin, object{"action": "command", "channel": "preview"})
	f.call(401, "POST", relayUpdatePath, keyA, object{"action": "apply", "channel": "stable"})
	requestUpdate("enable", 202)
	if result := requestUpdate("apply", 202); result["queued"] != float64(2) {
		t.Fatal("nodes not targeted")
	}
	requestUpdate("check", 409)
	serveA := report(keyA, 0, "idle")
	if serveA["action"] != "apply" || serveA["channel"] != "preview" || serveA["enabled"] != true {
		t.Fatal("delivery failed")
	}
	generation := serveA["generation"]
	if report(keyA, 0, "idle")["generation"] != generation {
		t.Fatal("lost response duplicated command")
	}
	if report(keyB, 0, "idle")["action"] != "none" {
		t.Fatal("concurrent restarts")
	}
	f.s.Close()
	f.open()
	if report(keyA, generation, "updating")["action"] != "none" || report(keyB, 0, "idle")["action"] != "none" {
		t.Fatal("lease lost on hub restart")
	}
	if report(keyA, generation, "updated")["action"] != "none" {
		t.Fatal("applied twice")
	}
	if report(keyB, 0, "idle")["action"] != "apply" {
		t.Fatal("second node not scheduled")
	}
	report(keyB, generation, "up_to_date")
	status := f.call(200, "GET", settingsPath, f.admin, nil)["relay_update"].(object)
	if status["busy"] != false || status["enabled"] != true || status["channel"] != "preview" {
		t.Fatal("persisted status")
	}
	nodes := status["nodes"].([]any)
	if len(nodes) != 2 || nodes[0].(object)["result"] != "updated" || nodes[1].(object)["online"] != true {
		t.Fatal("status DTO")
	}
	requestUpdate("check", 202)
	requestUpdate("cancel", 202)
	if report(keyA, generation, "updated")["action"] != "none" {
		t.Fatal("cancel ignored")
	}
	requestUpdate("apply", 202)
	requestUpdate("disable", 202)
	if response := report(keyB, generation, "up_to_date"); response["action"] != "none" || response["enabled"] != false {
		t.Fatal("disable ignored")
	}
	// An accidental second download must not disconnect the first agent.
	replacement := f.call(200, "POST", profilePath, f.admin, object{"endpoint": a, "managed": true})["update"].(object)["token"].(string)
	report(keyA, generation, "updated")
	report(replacement, 0, "idle")
	f.call(401, "POST", heartbeatPath, keyA, idle)
	f.call(200, "PATCH", settingsPath, f.admin, object{"peers": []string{"tcp://" + b}})
	f.call(200, "PATCH", settingsPath, f.admin, object{"peers": peers})
	f.call(401, "POST", heartbeatPath, replacement, idle)
	report(keyB, generation, "up_to_date")
}

func TestRelayOwnerOnly(t *testing.T) {
	f := quickFixture(t)
	endpoint := "10.20.30.40:21010"
	f.call(200, "PATCH", settingsPath, f.admin, object{"peers": []string{"tcp://" + endpoint}, "device_url": "https://devices.test"})
	d := f.register()
	initial := f.call(200, "PATCH", "/api/admin/devices/"+d.id, f.admin, object{"admin": true})["initial_admin_password"].(string)
	login := f.call(200, "POST", loginPath, "", object{"device_id": d.id, "password": initial})["token"].(string)
	next := token(16)
	f.call(204, "POST", "/api/admin/device-password", login, object{"current_password": initial, "new_password": next})
	deviceAdmin := f.call(200, "POST", loginPath, "", object{"device_id": d.id, "password": next})["token"].(string)
	for _, path := range []string{profilePath, codePath} {
		f.call(403, "POST", path, deviceAdmin, object{"endpoint": endpoint, "managed": true})
	}
	for _, action := range []string{"enable", "disable", "cancel", "apply", "check"} {
		f.call(403, "POST", relayUpdatePath, deviceAdmin, object{"action": action, "channel": "stable"})
	}
}

func TestRelaySchedulingAndExpiredLeases(t *testing.T) {
	fleet := relayFleet{Enabled: true, Channel: "stable", Nodes: map[string]managedRelay{
		"a": {Hash: "a"}, "b": {Hash: "b"}, "c": {NextHash: "c"},
	}}
	initial := time.Date(2026, 12, 30, 4, 14, 59, 0, time.FixedZone("hub", 8*3600))
	idle := relayReport{Version: hubVersion, CoreVersion: "2.6.4", Result: "idle"}
	if fleet.receive("a", idle, initial)["action"] != "none" {
		t.Fatal("scheduled before window")
	}
	start := initial.Add(time.Second)
	a := fleet.receive("a", idle, start)
	if a["action"] != "apply" || fleet.Nodes["c"].Job.Action != "" {
		t.Fatal("daily schedule")
	}
	ack := idle
	ack.Generation = a["generation"].(int64)
	ack.Result = "updating"
	if fleet.receive("a", ack, start.Add(time.Minute))["generation"] != ack.Generation ||
		fleet.receive("b", ack, start.Add(time.Minute))["generation"] != int64(0) {
		t.Fatal("only the node holding the lease may restart")
	}
	if fleet.receive("b", idle, start.Add(14*time.Minute))["action"] != "none" {
		t.Fatal("stagger lost")
	}
	if fleet.receive("b", idle, start.Add(16*time.Minute))["action"] != "apply" {
		t.Fatal("expired lease blocked queue")
	}
	if fleet.receive("a", ack, start.Add(16*time.Minute))["generation"] != int64(0) {
		t.Fatal("expired renewal authorized")
	}
	if fleet.receive("a", idle, start.Add(17*time.Minute))["action"] != "none" {
		t.Fatal("late delivery after timeout")
	}
	if fleet.receive("a", idle, start.Add(1*time.Hour))["action"] != "none" {
		t.Fatal("second update same day")
	}
	if fleet.receive("a", idle, start.Add(24*time.Hour))["action"] != "apply" {
		t.Fatal("no next day delivery")
	}
	fleet.Enabled = false
	fleet.cancelPending(start.Add(24 * time.Hour).Unix())
	if fleet.receive("b", idle, start.Add(48*time.Hour))["action"] != "none" {
		t.Fatal("disabled scheduled task")
	}
}

func TestRelayCancelRevokesLeasesBeforeActivation(t *testing.T) {
	for _, action := range []string{"cancel", "disable", "enable"} {
		t.Run(action, func(t *testing.T) {
			f := quickFixture(t)
			const address = "10.123.1.3:21010"
			f.call(200, "PATCH", settingsPath, f.admin, object{"peers": []string{"tcp://" + address}, "device_url": "https://devices.test"})
			token := f.call(200, "POST", profilePath, f.admin, object{"endpoint": address, "managed": true})["update"].(object)["token"].(string)
			idle := object{"generation": 0, "result": "idle", "version": hubVersion, "core_version": "2.6.4"}
			report := func(body object) object { return f.call(200, "POST", heartbeatPath, token, body) }
			control := func(action, channel string) {
				f.call(202, "POST", relayUpdatePath, f.admin, object{"action": action, "channel": channel})
			}
			report(idle)
			for _, acknowledged := range []bool{false, true} {
				if action != "enable" || acknowledged {
					control("enable", "preview")
				}
				control("apply", "preview")
				lease := report(idle)
				if lease["action"] != "apply" {
					t.Fatal("lease missing")
				}
				ack := object{"generation": lease["generation"], "result": "updating", "version": hubVersion, "core_version": "2.6.4"}
				if acknowledged && report(ack)["generation"] != lease["generation"] {
					t.Fatal("lease rejected before download")
				}
				status := f.call(200, "GET", settingsPath, f.admin, nil)["relay_update"].(object)
				if status["nodes"].([]any)[0].(object)["running"] != false {
					t.Fatal("owner cannot cancel unconfirmed activation")
				}
				control(action, "stable")
				if report(idle)["action"] != "none" {
					t.Fatal("lost lease response led to redispatch after cancellation")
				}
				ack["core_available"] = "2.7.2"
				if report(ack)["generation"] != float64(0) {
					t.Fatal("cancelled job received final approval")
				}
				if f.call(200, "GET", settingsPath, f.admin, nil)["relay_update"].(object)["busy"] != false {
					t.Fatal("revoked job blocked fleet")
				}
			}
		})
	}
}

func TestRelayFinalGrantRetainsRestartSlot(t *testing.T) {
	now := time.Date(2026, 12, 30, 1, 0, 0, 0, time.UTC)
	fleet := relayFleet{Channel: "stable", Nodes: map[string]managedRelay{"a": {Hash: "a"}, "b": {Hash: "b"}}}
	idle := relayReport{Version: hubVersion, CoreVersion: "2.6.4", Result: "idle"}
	fleet.enqueue("apply", "preview", now)
	start := fleet.receive("a", idle, now)
	ack := relayReport{Generation: start["generation"].(int64), Result: "updating"}
	fleet.receive("a", ack, now)
	ack.Available = "0.11.9"
	when := now.Add(14 * time.Minute)
	if fleet.receive("a", ack, when)["generation"] != ack.Generation {
		t.Fatal("activation denied")
	}
	// A lost final response could mean the node is already restarting.
	// Its activation slot is persisted until completion or timeout.
	encoded, err := json.Marshal(fleet)
	if err != nil {
		t.Fatal(err)
	}
	var restored relayFleet
	if err := json.Unmarshal(encoded, &restored); err != nil {
		t.Fatal(err)
	}
	later := when.Add(2 * time.Minute)
	if restored.receive("b", idle, later)["action"] != "none" {
		t.Fatal("restart after slow download overlapped another node")
	}
	restored.cancelPending(later.Unix())
	if !restored.busy(later.Unix()) || restored.Nodes["b"].Job.Action != "" {
		t.Fatal("cancellation did not distinguish active and pending jobs")
	}
	if restored.receive("a", idle, later)["action"] != "none" {
		t.Fatal("active job redispatched")
	}
	ack.Result = "updated"
	restored.receive("a", ack, later)
	if restored.busy(later.Unix()) {
		t.Fatal("activation not released on completion")
	}
}

func TestHubCoreOnlyUpdateStatus(t *testing.T) {
	dir := t.TempDir()
	s := &Service{opt: Options{Dir: filepath.Join(dir, "rooms"), Quick: true}}
	file := filepath.Join(dir, "hub-update-status.json")
	row := object{"enabled": true, "version": hubVersion, "channel": "stable", "result": "up_to_date", "core_version": "2.6.4", "core_available": "2.7.2", "core_result": "available"}
	for _, next := range []string{"2.7.2", "https://example.test"} {
		row["core_available"] = next
		data, _ := json.Marshal(row)
		if err := os.WriteFile(file, data, 0600); err != nil {
			t.Fatal(err)
		}
		status := s.hubUpdate()
		if next == "2.7.2" && (status.CoreAvailable != next || status.CoreVersion != "2.6.4" || status.CoreResult != "available" || !status.Enabled) {
			t.Fatal("core metadata erased")
		}
		if next != "2.7.2" && (status.CoreAvailable != "" || status.Enabled) {
			t.Fatal("unvalidated core metadata")
		}
	}
}
