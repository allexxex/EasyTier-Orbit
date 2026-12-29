package issuer

import (
	"slices"
	"testing"
)

func TestLocalRelayIsOnlyForTheIssuer(t *testing.T) {
	o := Options{LocalRelay: "relay.example.test:38080", LocalPort: 21010}
	source := []string{"tcp://relay.example.test:38080", "udp://relay.example.test:38080", "tcp://relay.example.test:38081", "tcp://other.example.test:38080"}
	before := slices.Clone(source)
	want := []string{"tcp://127.0.0.1:21010", "udp://127.0.0.1:21010", source[2], source[3]}
	if !slices.Equal(o.dialPeers(source), want) || !slices.Equal(source, before) || !slices.Equal((Options{}).dialPeers(source), source) {
		t.Fatal("relay remap changed the stored addresses or an unrelated endpoint")
	}
}
