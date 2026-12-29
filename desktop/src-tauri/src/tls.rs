//! Only numeric HTTPS origins can opt into leaf pinning. The discovery
//! handshake sends no HTTP bytes. All authenticated connections check the
//! selected policy during the handshake itself, including WSS reconnects.
use rustls::{
    client::{
        danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier},
        Resumption, WebPkiServerVerifier,
    },
    crypto::ring,
    pki_types::{CertificateDer, ServerName, UnixTime},
    CertificateError, ClientConfig, DigitallySignedStruct, Error, RootCertStore, SignatureScheme,
};
use sha2::{Digest, Sha256};
use std::{
    net::SocketAddr,
    sync::{Arc, OnceLock},
    time::Duration,
};
use tokio::net::TcpStream;
use tokio_rustls::TlsConnector;
use windows_sys::Win32::Security::Cryptography::{
    CertCreateCertificateContext, CertFreeCertificateContext, CertVerifyTimeValidity,
    X509_ASN_ENCODING,
};

type Result<T> = std::result::Result<T, String>;

pub fn address(base: &str) -> Option<SocketAddr> {
    let url = reqwest::Url::parse(base).ok()?;
    if url.scheme() != "https" {
        return None;
    }
    let ip = url.host_str()?.trim_matches(['[', ']']).parse().ok()?;
    Some(SocketAddr::new(ip, url.port_or_known_default()?))
}

pub fn valid_pin(pin: &str) -> bool {
    pin.len() == 64
        && pin
            .bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
}

// Trusting a specific DER certificate replaces only CA and hostname checks.
// Use Windows' X.509 parser for the validity interval, without importing the
// certificate, building a chain or allowing OS trust-store/network updates.
fn valid_time(der: &[u8]) -> std::result::Result<(), CertificateError> {
    let n = u32::try_from(der.len()).map_err(|_| CertificateError::BadEncoding)?;
    // SAFETY: der is valid for n bytes. The returned context owns its copy
    // and its certificate info stays alive through the time check.
    unsafe {
        let context = CertCreateCertificateContext(X509_ASN_ENCODING, der.as_ptr(), n);
        if context.is_null() {
            return Err(CertificateError::BadEncoding);
        }
        let validity = CertVerifyTimeValidity(std::ptr::null(), (*context).pCertInfo);
        CertFreeCertificateContext(context);
        match validity {
            0 => Ok(()),
            n if n < 0 => Err(CertificateError::NotValidYet),
            _ => Err(CertificateError::Expired),
        }
    }
}

#[derive(Debug)]
enum Policy {
    Public,
    Exact(String),
    Discovery(OnceLock<(String, bool)>),
}

#[derive(Debug)]
pub struct Verifier {
    policy: Policy,
    pki: Arc<WebPkiServerVerifier>,
    error: OnceLock<&'static str>,
}

impl Verifier {
    pub fn error(&self) -> String {
        self.error.get().copied().unwrap_or("offline").into()
    }

    fn deny(&self, reason: &'static str, error: Error) -> Error {
        let _ = self.error.set(reason);
        error
    }
}

impl ServerCertVerifier for Verifier {
    fn verify_server_cert(
        &self,
        cert: &CertificateDer<'_>,
        intermediates: &[CertificateDer<'_>],
        name: &ServerName<'_>,
        ocsp: &[u8],
        now: UnixTime,
    ) -> std::result::Result<ServerCertVerified, Error> {
        if !matches!(name, ServerName::IpAddress(_)) {
            return Err(Error::UnsupportedNameType);
        }
        let digest = format!("{:x}", Sha256::digest(cert.as_ref()));
        if matches!(&self.policy, Policy::Exact(expected) if *expected != digest) {
            return Err(self.deny(
                "certificate_changed",
                Error::InvalidCertificate(CertificateError::ApplicationVerificationFailure),
            ));
        }
        valid_time(cert.as_ref()).map_err(|why| {
            let msg = if matches!(why, CertificateError::BadEncoding) {
                "invalid_response"
            } else {
                "certificate_expired"
            };
            self.deny(msg, Error::InvalidCertificate(why))
        })?;
        if !matches!(self.policy, Policy::Exact(_)) {
            let result = self
                .pki
                .verify_server_cert(cert, intermediates, name, ocsp, now);
            match &self.policy {
                Policy::Discovery(info) => {
                    let _ = info.set((digest, result.is_ok()));
                }
                _ => return result.map_err(|err| self.deny("certificate_untrusted", err)),
            }
        }
        Ok(ServerCertVerified::assertion())
    }

    fn verify_tls12_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        signed: &DigitallySignedStruct,
    ) -> std::result::Result<HandshakeSignatureValid, Error> {
        self.pki.verify_tls12_signature(message, cert, signed)
    }

    fn verify_tls13_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        signed: &DigitallySignedStruct,
    ) -> std::result::Result<HandshakeSignatureValid, Error> {
        self.pki.verify_tls13_signature(message, cert, signed)
    }

    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.pki.supported_verify_schemes()
    }
}

// Match reqwest's existing ring provider. rustls 0.23.48 deprecated this
// constructor because ring does not offer post-quantum key exchange.
#[allow(deprecated)]
pub(crate) fn provider() -> Arc<rustls::crypto::CryptoProvider> {
    Arc::new(ring::default_provider())
}

fn config(policy: Policy) -> Result<(ClientConfig, Arc<Verifier>)> {
    let provider = provider();
    let roots = RootCertStore::from_iter(webpki_roots::TLS_SERVER_ROOTS.iter().cloned());
    let pki = WebPkiServerVerifier::builder_with_provider(Arc::new(roots), provider.clone())
        .build()
        .map_err(|_| "offline")?;
    let verifier = Arc::new(Verifier {
        policy,
        pki,
        error: OnceLock::new(),
    });
    let mut config = ClientConfig::builder_with_provider(provider)
        .with_safe_default_protocol_versions()
        .map_err(|_| "offline")?
        .dangerous()
        .with_custom_certificate_verifier(verifier.clone())
        .with_no_client_auth();
    // A resumed session can omit the server's current certificate.
    config.resumption = Resumption::disabled();
    Ok((config, verifier))
}

pub fn ip_config(pin: Option<&str>) -> Result<(ClientConfig, Arc<Verifier>)> {
    match pin {
        Some(pin) if valid_pin(pin) => config(Policy::Exact(pin.to_owned())),
        Some(_) => Err("certificate_storage".into()),
        None => config(Policy::Public),
    }
}

pub fn pinned_config(fingerprint: &str) -> Result<ClientConfig> {
    ip_config(Some(fingerprint)).map(|(cfg, _)| cfg)
}

pub async fn discover(address: SocketAddr) -> Result<(String, bool)> {
    let (cfg, verifier) = config(Policy::Discovery(OnceLock::new()))?;
    let connector = TlsConnector::from(Arc::new(cfg));
    tokio::time::timeout(Duration::from_secs(5), async {
        let stream = TcpStream::connect(address).await.map_err(|_| "offline")?;
        let _tls = connector
            .connect(ServerName::from(address.ip()), stream)
            .await
            .map_err(|_| verifier.error())?;
        let Policy::Discovery(info) = &verifier.policy else {
            unreachable!()
        };
        info.get()
            .cloned()
            .ok_or_else(|| "invalid_response".to_string())
    })
    .await
    .map_err(|_| "offline")?
}
