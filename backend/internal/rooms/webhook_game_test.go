package rooms

import (
	"bytes"
	"context"
	"encoding/json"
	"slices"
	"testing"
	"time"

	"etrooms/internal/issuer"
)

type webhookGroupSigner struct {
	*fakeNet
	groups map[string][]string
}

func (s *webhookGroupSigner) Issue(ctx context.Context, network issuer.Network, id string, groups []string, ttl time.Duration) (string, error) {
	s.groups[id] = slices.Clone(groups)
	return s.fakeNet.Issue(ctx, network, id, groups, ttl)
}

func TestWebhookGamePortsKeepACLAndKernelDefaults(t *testing.T) {
	f := setup(t)
	signer := &webhookGroupSigner{f.fake, make(map[string][]string)}
	f.s.signer = signer
	owner, player, admin := f.register(), f.register(), f.register()
	f.call(200, "PATCH", "/api/admin/devices/"+admin.id, f.admin, object{"admin": true})
	game := f.create(object{"type": "game", "services": []object{{"protocol": "tcp", "port": 31261}, {"protocol": "udp", "port": 31261}, {"protocol": "tcp", "port": 31263}}})
	isolated := f.create(object{"type": "isolated"})
	private := f.create(object{"type": "admin"})
	for _, id := range []string{game, isolated} {
		f.assign(id, owner, "owner")
		f.assign(id, player, "member")
		f.sync(id)
	}
	f.assign(private, admin, "owner")
	f.sync(private)

	st := f.s.snapshot()
	for _, tc := range []struct {
		device installation
		role   string
		rooms  []string
	}{
		{owner, "owner", []string{game, isolated}},
		{player, "member", []string{game, isolated}},
		{admin, "owner", []string{private}},
	} {
		d := tc.device
		revision := f.configs(d, len(tc.rooms))
		w := request(f.hook, "POST", "/validate-token", "", f.opt.HookKey, object{"machine_id": d.id, "token": d.web, "version": "2.6.4"})
		var reply struct {
			Revision string `json:"config_revision"`
			Items    []struct {
				Network struct {
					Name        string          `json:"network_name"`
					MultiThread json.RawMessage `json:"multi_thread"`
					ACL         json.RawMessage `json:"acl"`
					Secure      struct {
						Enabled bool   `json:"enabled"`
						Key     string `json:"local_private_key"`
					} `json:"secure_mode"`
				} `json:"network_config"`
			} `json:"managed_network_configs"`
		}
		if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &reply) != nil || reply.Revision != revision || len(reply.Items) != len(tc.rooms) {
			t.Fatal("unexpected or unstable managed network response")
		}
		want := make(map[string]string)
		for _, id := range tc.rooms {
			want[st.Rooms[id].NetworkName] = id
		}
		for _, item := range reply.Items {
			cfg := item.Network
			id, ok := want[cfg.Name]
			if !ok {
				t.Fatal("duplicate or unrelated managed network")
			}
			delete(want, cfg.Name)
			if cfg.MultiThread != nil {
				t.Fatalf("%s room must keep the kernel threading default", st.Rooms[id].Kind)
			}
			if id == game && tc.role == "owner" {
				checkGameServiceScope(t, cfg.ACL)
			} else if bytes.Contains(cfg.ACL, []byte(`"31263"`)) {
				t.Fatal("adapter port leaked to an unrelated policy")
			}
			m := st.Members[key(id, d.id)]
			groups := []string{tc.role, "d-" + d.id}
			if id == private {
				groups = append(groups, "admin")
			}
			if !slices.Equal(signer.groups[m.CredentialID], groups) || !cfg.Secure.Enabled || cfg.Secure.Key == "" || cfg.Secure.Key != m.PrivateKey {
				t.Fatal("room credential or signed groups changed")
			}
			acl, err := json.Marshal(st.acl(m))
			if err != nil || !bytes.Equal(cfg.ACL, acl) {
				t.Fatal("room ACL did not match the membership")
			}
		}
	}
}

func checkGameServiceScope(t *testing.T, raw json.RawMessage) {
	t.Helper()
	var decoded struct {
		ACL struct {
			Chains []struct {
				Name    string `json:"name"`
				Enabled bool   `json:"enabled"`
				Default int    `json:"default_action"`
				Rules   []struct {
					Action   int      `json:"action"`
					Groups   []string `json:"source_groups"`
					Protocol int      `json:"protocol"`
					Ports    []string `json:"ports"`
				} `json:"rules"`
			} `json:"chains"`
		} `json:"acl_v1"`
	}
	if json.Unmarshal(raw, &decoded) != nil {
		t.Fatal("invalid ACL")
	}
	for _, chain := range decoded.ACL.Chains {
		if chain.Name != "in" {
			continue
		}
		if !chain.Enabled || chain.Default != 2 {
			t.Fatal("expected inbound default deny")
		}
		type service struct {
			port     string
			protocol int
		}
		const tcp, udp = 1, 2
		want := map[service]bool{{"31261", tcp}: true, {"31261", udp}: true, {"31263", tcp}: true}
		for _, rule := range chain.Rules {
			if slices.Equal(rule.Groups, []string{"admin"}) {
				continue
			}
			if rule.Action != 1 || !slices.Equal(rule.Groups, []string{"owner", "member"}) || len(rule.Ports) != 1 {
				t.Fatal("unexpected service grant")
			}
			key := service{rule.Ports[0], rule.Protocol}
			if !want[key] {
				t.Fatal("unexpected protocol, duplicate or wrong port")
			}
			delete(want, key)
		}
		if len(want) != 0 {
			t.Fatal("missing game service")
		}
		return
	}
	t.Fatal("missing inbound chain")
}
