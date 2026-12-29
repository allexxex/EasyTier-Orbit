package rooms

import (
	"bytes"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/x509"
	"encoding/pem"
	"math/big"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"
)

func testPanelCertificate(t *testing.T) (tlsUpload, *x509.CertPool) {
	t.Helper()
	pub, priv, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	tmpl := &x509.Certificate{SerialNumber: big.NewInt(14), DNSNames: []string{"hub.example.org"},
		NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour)}
	der, err := x509.CreateCertificate(rand.Reader, tmpl, tmpl, pub, priv)
	if err != nil {
		t.Fatal(err)
	}
	key, err := x509.MarshalPKCS8PrivateKey(priv)
	if err != nil {
		t.Fatal(err)
	}
	v := tlsUpload{Host: tmpl.DNSNames[0], Chain: string(pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der})), Key: string(pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: key}))}
	trust := x509.NewCertPool()
	if !trust.AppendCertsFromPEM([]byte(v.Chain)) {
		t.Fatal("invalid test leaf")
	}
	return v, trust
}

func TestCertificateUploadValidation(t *testing.T) {
	v, trust := testPanelCertificate(t)
	if _, _, err := v.validate(x509.NewCertPool()); err == nil {
		t.Fatal("untrusted leaf accepted")
	}
	other, _ := testPanelCertificate(t)
	for _, bad := range []tlsUpload{{"", v.Chain, v.Key}, {"elsewhere.example.org", v.Chain, v.Key}, {v.Host, v.Chain, other.Key}, {v.Host, v.Key, v.Chain}, {v.Host, v.Chain, v.Key + v.Key}, {v.Host, v.Chain + strings.Repeat(" ", 49152), v.Key}} {
		if _, _, err := bad.validate(trust); err == nil {
			t.Fatal("invalid pair accepted")
		}
	}
	_, pair, err := v.validate(trust)
	if err != nil || !bytes.Contains(pair, []byte(v.Chain)) {
		t.Fatal("trusted leaf refused")
	}
	file := filepath.Join(t.TempDir(), "gateway.pem")
	if err = replaceGatewayPair(file, pair); err != nil {
		t.Fatal(err)
	}
	if info, err := os.Stat(file); err != nil || (runtime.GOOS != "windows" && info.Mode().Perm() != 0600) {
		t.Fatal("unsafe file")
	}
}

func TestCertificateMetadataRequiresAdminAndDoesNotReturnKey(t *testing.T) {
	f := quickFixture(t)
	v, _ := testPanelCertificate(t)
	const endpoint = "/api/admin/tls"
	if err := os.WriteFile(filepath.Join(os.Getenv("CREDENTIALS_DIRECTORY"), "bootstrap.crt"), []byte(v.Chain), 0600); err != nil {
		t.Fatal(err)
	}
	f.call(401, "GET", endpoint, "", nil)
	f.call(401, "POST", endpoint, "", nil)
	if got := f.call(200, "GET", endpoint, f.admin, nil); got["bootstrap"] != true || len(got) != 4 {
		t.Fatal("unexpected bootstrap metadata")
	}
	if err := replaceGatewayPair(filepath.Join(f.opt.Dir, "gateway.pem"), []byte(v.Chain+v.Key)); err != nil {
		t.Fatal(err)
	}
	if got := f.call(200, "GET", endpoint, f.admin, nil); got["bootstrap"] != false || len(got) != 4 {
		t.Fatal("unexpected override metadata")
	}
	f.call(400, "POST", endpoint, f.admin, object{"host": "hub.example.org", "key_pem": "broken", "cert_pem": v.Chain})
	raw, err := os.ReadFile(filepath.Join(f.opt.Dir, "gateway.pem"))
	if err != nil || string(raw) != v.Chain+v.Key {
		t.Fatal("bad input changed certificate")
	}
}
