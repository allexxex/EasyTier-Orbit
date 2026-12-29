//! Run with desktop/tests/ip-tls.py. Keys are short-lived test material
//! generated outside the checkout. The credential vault is in-memory.
use super::*;
use rustls::{
    pki_types::{CertificateDer, PrivatePkcs8KeyDer},
    ServerConfig,
};
use sha2::{Digest, Sha256};
use std::{env, fs, sync::Arc, time::Duration};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::TcpListener,
};
use tokio_rustls::TlsAcceptor;

fn server(cert_var: &str) -> (TlsAcceptor, String) {
    let cert = fs::read(env::var_os(cert_var).unwrap()).unwrap();
    let pin = format!("{:x}", Sha256::digest(&cert));
    let key = fs::read(env::var_os("ORBIT_TEST_KEY_DER").unwrap()).unwrap();
    let config = ServerConfig::builder_with_provider(crate::tls::provider())
        .with_safe_default_protocol_versions()
        .unwrap()
        .with_no_client_auth()
        .with_single_cert(
            vec![CertificateDer::from(cert)],
            PrivatePkcs8KeyDer::from(key).into(),
        )
        .unwrap();
    (TlsAcceptor::from(Arc::new(config)), pin)
}

async fn exchange(listener: &TcpListener, acceptor: &TlsAcceptor, responses: &[(&str, &str)]) {
    tokio::time::timeout(Duration::from_secs(5),async {
        for &(path, response) in responses {
            let (tcp, peer) = listener.accept().await.unwrap();
            assert!(peer.ip().is_loopback());
            let Ok(mut stream) = acceptor.accept(tcp).await else {
                assert_eq!(path, "rejected");
                continue;
            };
            assert_ne!(path, "rejected", "untrusted handshake completed");
            if path == "probe" {
                assert!(!matches!(stream.read(&mut [0; 1]).await, Ok(n) if n > 0), "probe sent application bytes");
                continue;
            }
            let mut body = Vec::new();
            let mut buf = [0u8; 2048];
            loop {
                let n = stream.read(&mut buf).await.unwrap();
                assert!(n > 0 && body.len() < 8192);
                body.extend_from_slice(&buf[..n]);
                if let Some(start) = body.windows(4).position(|v| v == b"\r\n\r\n") {
                    let head = std::str::from_utf8(&body[..start]).unwrap();
                    assert!(head.starts_with(path));
                    if path == "POST /api/admin/logout" {
                        assert!(head.contains(&format!("authorization: Bearer {}", "f".repeat(64))));
                    }
                    let len = head.lines().find_map(|s| s.strip_prefix("content-length: "))
                        .unwrap_or("0").parse::<usize>().unwrap();
                    if body.len() >= start + 4 + len { break; }
                }
            }
            let reply = format!("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: {}\r\n\r\n{}", response.len(), response);
            stream.write_all(reply.as_bytes()).await.unwrap();
            let _ = stream.shutdown().await;
        }
    }).await.expect("expected loopback requests");
}

#[tokio::test]
#[ignore = "run desktop/tests/ip-tls.py for ephemeral DER fixtures"]
async fn ip_certificate_live_no_auth_until_trusted_and_no_bearer_after_rotation() {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let base = format!("https://{}", listener.local_addr().unwrap());
    let (first, pin) = server("ORBIT_TEST_CERT_DER");
    let (changed, other) = server("ORBIT_TEST_OTHER_DER");
    let (expired, expired_pin) = server("ORBIT_TEST_EXPIRED_DER");
    let service = Service::default();
    let login = || {
        service.admin(
            base.clone(),
            "login".into(),
            "POST".into(),
            json!({"password":"dummy"}),
        )
    };
    let rejected = [("rejected", "")];
    let probe = [("probe", "")];

    let (result, ()) = tokio::join!(login(), exchange(&listener, &first, &rejected));
    assert_eq!(result.unwrap_err(), "certificate_untrusted");
    let (result, ()) = tokio::join!(
        service.certificate(&base, "probe", ""),
        exchange(&listener, &first, &probe)
    );
    assert_eq!(result.unwrap(), status(&base, &pin, false));
    let (result, ()) = tokio::join!(
        service.certificate(&base, "trust", &pin),
        exchange(&listener, &changed, &probe)
    );
    assert_eq!(result.unwrap_err(), "certificate_changed");
    assert_eq!(
        service.certificate(&base, "status", "").await.unwrap(),
        status(&base, "", false)
    );

    let (result, ()) = tokio::join!(
        service.certificate(&base, "trust", &pin),
        exchange(&listener, &first, &probe)
    );
    assert_eq!(result.unwrap(), status(&base, &pin, true));
    let token = json!({"token": "f".repeat(64)}).to_string();
    let responses = [
        ("GET /healthz", r#"{"status":"ok","service":"admin"}"#),
        ("POST /api/admin/login", &token),
    ];
    let (result, ()) = tokio::join!(login(), exchange(&listener, &first, &responses));
    assert_eq!(result.unwrap()["status"], 200);
    let list = || service.admin(base.clone(), "devices".into(), "GET".into(), Value::Null);
    let (result, ()) = tokio::join!(list(), exchange(&listener, &changed, &rejected));
    assert_eq!(result.unwrap_err(), "certificate_changed");
    assert_eq!(
        service
            .certificate(&base, "trust", &other)
            .await
            .unwrap_err(),
        "certificate_changed"
    );
    // Retiring a session still checks the OLD pin, even after forgetting.
    let (result, ()) = tokio::join!(
        service.certificate(&base, "forget", &pin),
        exchange(&listener, &changed, &rejected)
    );
    assert_eq!(result.unwrap(), status(&base, "", false));
    assert_eq!(list().await.unwrap()["status"], 401);

    let (result, ()) = tokio::join!(
        service.certificate(&base, "probe", ""),
        exchange(&listener, &expired, &rejected)
    );
    assert_eq!(result.unwrap_err(), "certificate_expired");
    let expired_config = service.connection(&base, Some(expired_pin)).unwrap();
    let (result, ()) = tokio::join!(
        expired_config.health("device"),
        exchange(&listener, &expired, &rejected)
    );
    assert_eq!(result.unwrap_err(), "certificate_expired");

    let (result, ()) = tokio::join!(
        service.certificate(&base, "trust", &other),
        exchange(&listener, &changed, &probe)
    );
    assert_eq!(result.unwrap(), status(&base, &other, true));
    let device = [(
        "GET /healthz",
        r#"{"registration_password_required":true,"status":"ok","service":"device"}"#,
    )];
    let (result, ()) = tokio::join!(
        service.check_device(&base),
        exchange(&listener, &changed, &device)
    );
    result.unwrap();
    let (result, ()) = tokio::join!(
        service.check_device(&base),
        exchange(&listener, &first, &rejected)
    );
    assert_eq!(result.unwrap_err(), "certificate_changed");
    let (result, ()) = tokio::join!(login(), exchange(&listener, &changed, &responses));
    assert_eq!(result.unwrap()["status"], 200);
    // Forget completes locally even while the server is not answering.
    let retire = tokio::time::timeout(
        Duration::from_secs(1),
        service.certificate(&base, "forget", &other),
    )
    .await
    .unwrap()
    .unwrap();
    assert_eq!(retire, status(&base, "", false));
    assert_eq!(list().await.unwrap()["status"], 401);
    exchange(&listener, &changed, &[("POST /api/admin/logout", "{}")]).await;
}
