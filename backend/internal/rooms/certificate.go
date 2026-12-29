package rooms

import (
	"bytes"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/hex"
	"encoding/pem"
	"errors"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"time"
)

func (s *Service) certificateAPI(mux *http.ServeMux) {
	mux.HandleFunc("GET /api/admin/tls", s.admin(s.gatewayCertificate))
	mux.HandleFunc("POST /api/admin/tls", s.admin(s.gatewayCertificate))
}

type tlsUpload struct {
	Host  string `json:"host"`
	Chain string `json:"cert_pem"`
	Key   string `json:"key_pem"`
}

func (in *tlsUpload) validate(roots *x509.CertPool) (*x509.Certificate, []byte, error) {
	if in.Host == "" || len(in.Host) > 253 || strings.ContainsAny(in.Host, " @:/?#*\\\r\n\t") {
		return nil, nil, bad("invalid_tls_host")
	}
	if len(in.Chain) > 48<<10 || len(in.Key) > 48<<10 || strings.Contains(in.Chain, "PRIVATE KEY") {
		return nil, nil, bad("invalid_tls_pair")
	}
	pair, err := tls.X509KeyPair([]byte(in.Chain), []byte(in.Key))
	key, extra := pem.Decode([]byte(in.Key))
	if err != nil || key == nil || !strings.HasSuffix(key.Type, "PRIVATE KEY") || len(bytes.TrimSpace(extra)) != 0 {
		return nil, nil, bad("invalid_tls_pair")
	}
	intermediates := x509.NewCertPool()
	var out bytes.Buffer
	var leaf *x509.Certificate
	for i, der := range pair.Certificate {
		cert, err := x509.ParseCertificate(der)
		if err != nil {
			return nil, nil, bad("invalid_tls_pair")
		}
		if i == 0 {
			leaf = cert
		} else {
			intermediates.AddCert(cert)
		}
		pem.Encode(&out, &pem.Block{Type: "CERTIFICATE", Bytes: der})
	}
	if leaf.IsCA || leaf.VerifyHostname(in.Host) != nil {
		return nil, nil, bad("invalid_tls_host")
	}
	if _, err = leaf.Verify(x509.VerifyOptions{DNSName: in.Host, Intermediates: intermediates, Roots: roots}); err != nil {
		return nil, nil, bad("untrusted_tls_chain")
	}
	pem.Encode(&out, key)
	return leaf, out.Bytes(), nil
}

// Store both halves together. The unprivileged edge process can atomically
// reload this file without giving the web panel access to systemd or /etc.
func replaceGatewayPair(path string, contents []byte) error {
	f, err := os.CreateTemp(filepath.Dir(path), ".pair-")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	if _, err = f.Write(contents); err == nil {
		err = f.Sync()
	}
	if closeErr := f.Close(); err == nil {
		err = closeErr
	}
	if err != nil {
		return err
	}
	return os.Rename(f.Name(), path)
}

func (s *Service) gatewayCertificate(w http.ResponseWriter, r *http.Request) error {
	path := filepath.Join(s.opt.Dir, "gateway.pem")
	failed := &problem{500, "tls_update_failed"}
	var leaf *x509.Certificate
	bootstrap := false
	if r.Method == http.MethodPost {
		var in tlsUpload
		if err := parse(w, r, &in, true); err != nil {
			return err
		}
		cert, data, err := in.validate(nil)
		if err != nil {
			return err
		}
		if replaceGatewayPair(path, data) != nil {
			return failed
		}
		leaf = cert
	} else {
		data, err := os.ReadFile(path)
		if errors.Is(err, os.ErrNotExist) {
			bootstrap = true
			dir := os.Getenv("CREDENTIALS_DIRECTORY")
			if !filepath.IsAbs(dir) {
				return failed
			}
			data, err = os.ReadFile(filepath.Join(dir, "bootstrap.crt"))
		}
		block, _ := pem.Decode(data)
		if err != nil || block == nil || block.Type != "CERTIFICATE" {
			return failed
		}
		leaf, err = x509.ParseCertificate(block.Bytes)
		if err != nil {
			return failed
		}
	}
	hash := sha256.Sum256(leaf.Raw)
	hosts := append([]string{}, leaf.DNSNames...)
	for _, ip := range leaf.IPAddresses {
		hosts = append(hosts, ip.String())
	}
	return write(w, 200, object{"bootstrap": bootstrap, "sha256": hex.EncodeToString(hash[:]),
		"expires_at": leaf.NotAfter.UTC().Format(time.RFC3339), "hosts": hosts})
}
