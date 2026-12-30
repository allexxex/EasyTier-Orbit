package rooms

import (
	"bufio"
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"
)

// Exercise the real Python installer and agent against the real device listener.
// No installation, persistent network change, external connection, or signing key.
// Set ORBIT_TEST_PYTHON to the absolute path of Python 3.11+ to run on Windows.
func TestRelayPythonAgentTLS(t *testing.T) {
	py := os.Getenv("ORBIT_TEST_PYTHON")
	if py == "" {
		if _, err := os.Stat("/usr/bin/python3"); err != nil {
			t.Skip("set ORBIT_TEST_PYTHON for the Python relay integration test")
		}
		py = "/usr/bin/python3"
	}
	if !filepath.IsAbs(py) {
		t.Fatal("ORBIT_TEST_PYTHON must be absolute")
	}
	f := quickFixture(t)
	server := httptest.NewTLSServer(f.deviceAPI)
	defer server.Close()
	sum := sha256.Sum256(server.Certificate().Raw)
	const addr = "10.23.45.6:21010"
	f.call(200, "PATCH", settingsPath, f.admin, object{"device_url": server.URL, "peers": []string{"tcp://" + addr}})
	ticket := f.call(201, "POST", codePath, f.admin, object{"endpoint": addr, "managed": true})
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	// Only the installed binaries are represented by a fixture. All profile
	// decoding, pin checks, JSON validation and bearer requests are production code.
	const client = `
import json, sys
sys.path.insert(0,".")
import relay_update as agent
import standalone as node
entry=json.loads(sys.stdin.readline())
origin,pin=entry["origin"],entry["pin"]
try:
    node.claim(origin,entry["code"],"0"*64)
except node.Problem:
    pass
else:
    raise AssertionError("accepted wrong certificate")
plan=node.claim(origin,entry["code"],pin)
assert plan.update["origin"]==origin
assert "update" not in plan.conf
binding={**plan.update,"fingerprint":pin}
agent.current_program=lambda:entry["version"]
agent.core_metadata=lambda:{"version":"2.6.4"}
idle={"generation":0,"result":"idle"}
assert agent.heartbeat(binding,idle)=={"action":"none","enabled":False,"channel":"stable","generation":0}
print("enrolled",flush=True)
assert sys.stdin.readline().strip()=="continue"
policy=agent.heartbeat(binding,idle)
assert policy["action"]=="apply" and policy["channel"]=="preview"
g=policy["generation"]
assert g>0
ack=agent.heartbeat(binding,{"generation":g,"result":"updating"})
assert ack["action"]=="none" and ack["generation"]==g
activate=agent.heartbeat(binding,{"generation":g,"result":"updating","core_available":"2.7.2"})
assert activate["action"]=="none" and activate["generation"]==g
done=agent.heartbeat(binding,{"generation":g,"result":"updated"})
assert done["action"]=="none"
print("done",flush=True)
`
	cmd := exec.CommandContext(ctx, py, "-IB", "-c", client)
	cmd.Dir = filepath.Join("..", "..", "..", "deploy")
	input, err := cmd.StdinPipe()
	if err != nil {
		t.Fatal(err)
	}
	output, err := cmd.StdoutPipe()
	if err != nil {
		t.Fatal(err)
	}
	var errors limitedErrors
	cmd.Stderr = &errors
	if err = cmd.Start(); err != nil {
		t.Fatal(err)
	}
	defer func() {
		cancel()
		input.Close()
		if cmd.ProcessState == nil {
			_ = cmd.Wait()
		}
	}()
	send := object{"origin": server.URL, "pin": hex.EncodeToString(sum[:]), "code": ticket["code"], "version": hubVersion}
	if err = json.NewEncoder(input).Encode(send); err != nil {
		t.Fatal(err)
	}
	lines := bufio.NewScanner(output)
	expect := func(text string) {
		t.Helper()
		if !lines.Scan() || lines.Text() != text {
			_ = input.Close()
			_ = cmd.Wait()
			t.Fatalf("Python contract failed before %s (%s)", text, errors.last)
		}
	}
	expect("enrolled")
	f.call(202, "POST", relayUpdatePath, f.admin, object{"action": "apply", "channel": "preview"})
	_, _ = fmt.Fprintln(input, "continue")
	expect("done")
	input.Close()
	if err = cmd.Wait(); err != nil {
		t.Fatal(err)
	}
	fleet := f.call(200, "GET", settingsPath, f.admin, nil)["relay_update"].(object)
	if fleet["busy"] != false || fleet["nodes"].([]any)[0].(object)["result"] != "updated" {
		t.Fatal("completion lost")
	}
}

// Keep credentials and potentially sensitive exception text out of test logs.
type limitedErrors struct{ last string }

func (e *limitedErrors) Write(p []byte) (int, error) {
	for _, name := range []string{"AssertionError", "Problem", "ModuleNotFoundError", "SSLError", "AttributeError", "KeyError", "ValueError"} {
		if bytes.Contains(p, []byte(name)) {
			e.last = name
		}
	}
	return len(p), nil
}
