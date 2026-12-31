use super::*;
use crate::engine::{child_environment, job_handle, Workspace, PINNED};
use rustls::pki_types::{CertificateDer, PrivatePkcs8KeyDer};
use std::fs;
use tokio_rustls::TlsAcceptor;

const ACCOUNT: &str = "1234567890abcdef1234567890abcd";

fn digest() -> String {
    format!("{:x}", Sha256::digest(ACCOUNT))
}

fn request(local: &str) -> String {
    format!("GET /{ACCOUNT} HTTP/1.1\r\nHost: {local}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n")
}

#[test]
fn pinned_route_is_the_exact_registration_origin() {
    let pin = "f".repeat(64);
    let allowed = |base, addr| valid_pinned_config(base, &format!("wss://{addr}/{ACCOUNT}"), &pin);
    let base = "https://192.0.2.1:3344";
    assert!(allowed(base, "192.0.2.1:3344"));
    assert!(allowed("https://192.0.2.1", "192.0.2.1:443"));
    assert!(allowed("https://[::1]", "[::1]"));
    assert!(!allowed("https://example.test", "example.test"));
    for addr in [
        "192.0.2.1",
        "192.0.2.1:0",
        "192.0.2.1:123",
        "192.0.2.2:3344",
        "x@192.0.2.1:3344",
        "192.0.2.1:3344/..",
        "127.0.0.1:3344",
    ] {
        assert!(!allowed(base, addr));
    }
    for uri in [
        format!("ws://192.0.2.1:3344/{ACCOUNT}"),
        format!("wss://192.0.2.1:3344/{ACCOUNT}?q"),
        "wss://192.0.2.1:3344/admin".into(),
    ] {
        assert!(!valid_pinned_config(base, &uri, &pin));
    }
}

#[test]
fn only_the_scoped_core_upgrade_is_accepted() {
    let local = "127.0.0.1:8080";
    let remote = "192.0.2.1:9090".parse().unwrap();
    let input = request(local);
    let build = |input: &str| upgrade(input.as_bytes(), local, &digest(), remote);
    assert_eq!(build(&input), Some(request("192.0.2.1:9090")));
    for bad in [
        input.replace(local, "localhost"),
        input.replace(ACCOUNT, &"c".repeat(30)),
        input.replace(ACCOUNT, "api/register"),
        input.replace("GET ", "POST "),
        input.replace("Upgrade: websocket", "Upgrade: h2c"),
        input.replace("Connection:", "Connection: close\r\nConnection:"),
        input.replace("Host:", "Host: 127.0.0.1:8080\r\nHost:"),
        input.replace("Upgrade:", "Transfer-Encoding: chunked\r\nUpgrade:"),
        input.replace("Host:", "Origin: https://other.test\r\nHost:"),
        input.replace("==", "!!!"),
        input.replace("Version: 13", "Version: 11"),
    ] {
        assert!(build(&bad).is_none());
    }
}

#[test]
fn port_stays_exclusive_while_any_job_copy_exists() {
    let listener = listener().unwrap();
    let addr = listener.local_addr().unwrap();
    assert_eq!(addr.ip(), Ipv4Addr::LOCALHOST);
    let guard = listener.try_clone().unwrap();
    drop(listener);
    assert!(TcpListener::bind(addr).is_err());
    drop(guard);
}

fn fixture() -> (TlsAcceptor, String) {
    let der = fs::read(env::var_os("ORBIT_TEST_CERT_DER").unwrap()).unwrap();
    let key = fs::read(env::var_os("ORBIT_TEST_KEY_DER").unwrap()).unwrap();
    let hash = format!("{:x}", Sha256::digest(&der));
    let server = rustls::ServerConfig::builder_with_provider(crate::tls::provider())
        .with_safe_default_protocol_versions()
        .unwrap()
        .with_no_client_auth()
        .with_single_cert(
            vec![CertificateDer::from(der)],
            PrivatePkcs8KeyDer::from(key).into(),
        )
        .unwrap();
    (TlsAcceptor::from(Arc::new(server)), hash)
}

#[tokio::test]
#[ignore = "requires disposable DER fixtures"]
async fn pinned_ws_tls() {
    timeout(Duration::from_secs(10), async {
        let (acceptor, pin) = fixture();
        let server = tokio::net::TcpListener::bind((Ipv4Addr::LOCALHOST,0)).await.unwrap();
        let addr = server.local_addr().unwrap();
        for success in [true,false] {
            let local = listener().unwrap();
            let address = local.local_addr().unwrap();
            let selected = if success { pin.clone() } else { "0".repeat(64) };
            let gateway = Gateway::new(addr,digest(),&selected).unwrap();
            let bridge = tokio::spawn(gateway.serve(local));
            let mut client = TcpStream::connect(address).await.unwrap();
            client.write_all(request(&address.to_string()).as_bytes()).await.unwrap();
            let peer = acceptor.accept(server.accept().await.unwrap().0).await;
            if !success {
                assert!(peer.is_err(), "certificate change must fail the handshake before authentication");
                bridge.abort();
                continue;
            }
            let mut peer = peer.unwrap();
            let (req,end) = read_headers(&mut peer).await.unwrap();
            assert_eq!(&req[..end], request(&addr.to_string()).as_bytes());
            let response = b"HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=\r\n\r\n\x82\x02hi";
            peer.write_all(response).await.unwrap();
            let mut data = vec![0;response.len()];
            client.read_exact(&mut data).await.unwrap();
            assert_eq!(&data,response);
            let frame = b"\x82\x82abcd\x01\x02";
            client.write_all(frame).await.unwrap();
            let mut data = [0;8];
            peer.read_exact(&mut data).await.unwrap();
            assert_eq!(&data,frame);
            bridge.abort();
        }
    }).await.unwrap();
}

#[tokio::test]
#[ignore = "requires DER fixtures, pinned EasyTier core and built Orbit executable"]
async fn official_core_ws() {
    let binary = std::path::PathBuf::from(env::var_os("ORBIT_TEST_CORE").unwrap());
    assert!(binary.is_absolute());
    let hash = format!("{:x}", Sha256::digest(fs::read(&binary).unwrap()));
    assert!([
        PINNED[0].1,
        "da7eb2d24b5416f3d3407636949e964a0750e3f9dc53a828cb6799a57ead445d"
    ]
    .contains(&hash.as_str()));
    core_ws(&binary).await;
}

#[tokio::test]
#[ignore = "requires DER fixtures, prepared Orbit bundle and built Orbit executable"]
async fn bundled_core_ws() {
    use crate::versions::{BUNDLED_CORE, BUNDLED_TUN};

    let runtime = std::path::PathBuf::from(env::var_os("ORBIT_CORE_BUNDLE_DIR").unwrap())
        .join("bundled-core");
    // Hold the release pins on both files for the lifetime of the real core.
    let _locks = crate::engine::verify_pins(
        &runtime,
        &[("easytier-core.exe", BUNDLED_CORE), ("wintun.dll", BUNDLED_TUN)],
    )
    .expect("bundled core and driver must match the candidate pins");
    core_ws(&runtime.join("easytier-core.exe")).await;
}

async fn core_ws(binary: &std::path::Path) {
    let (acceptor, pin) = fixture();
    let server = tokio::net::TcpListener::bind((Ipv4Addr::LOCALHOST, 0))
        .await
        .unwrap();
    let addr = server.local_addr().unwrap();
    let workspace = Workspace::create().unwrap();
    let (job, _) = job_handle("").unwrap();
    let listener = listener().unwrap();
    let endpoint = format!("wss://{addr}/{ACCOUNT}");
    let local = local_url(&listener, &endpoint).unwrap();
    let gateway = launch(&listener, &endpoint, &pin, &workspace.0, &job).unwrap();
    let mut env = child_environment(
        "30000000-0000-4000-8000-000000000001",
        "orbit-test",
        &local,
        &workspace.0,
    )
    .unwrap();
    let core = spawn(
        binary,
        &workspace.0,
        &mut env,
        &job,
        Process::LoopbackTest,
        Some(&listener),
    )
    .unwrap();
    drop(listener);
    let received = timeout(Duration::from_secs(15), async {
        let mut peer = acceptor.accept(server.accept().await.unwrap().0).await.unwrap();
        let (req,_) = read_headers(&mut peer).await.unwrap();
        let req = std::str::from_utf8(&req).unwrap();
        assert!(req.starts_with(&format!("GET /{ACCOUNT} HTTP/1.1\r\nHost: {addr}\r\n")));
        let key = req.split("Sec-WebSocket-Key: ").nth(1).unwrap().split("\r\n").next().unwrap();
        // RFC 6455's required WebSocket challenge, unrelated to TLS trust.
        let response = ring::digest::digest(&ring::digest::SHA1_FOR_LEGACY_USE_ONLY, format!("{key}258EAFA5-E914-47DA-95CA-C5AB0DC85B11").as_bytes());
        let answer = STANDARD.encode(response.as_ref());
        peer.write_all(format!("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {answer}\r\n\r\n").as_bytes()).await.unwrap();
        for _ in 0..16 {
            let _opcode = peer.read_u8().await.unwrap();
            let flag = peer.read_u8().await.unwrap();
            assert_eq!(flag & 128,128);
            let n = match flag & 127 {
                126 => peer.read_u16().await.unwrap() as usize,
                127 => panic!("oversized test frame"),
                n => n as usize,
            };
            let mut mask = [0;4];
            peer.read_exact(&mut mask).await.unwrap();
            let mut payload = vec![0;n];
            peer.read_exact(&mut payload).await.unwrap();
            for (i,b) in payload.iter_mut().enumerate() {
                *b ^= mask[i%4];
            }
            if payload.windows(ACCOUNT.len()).any(|v|v==ACCOUNT.as_bytes()) {
                return true;
            }
        }
        false
    }).await;
    assert!(crate::engine::alive(&gateway), "gateway failed");
    assert!(crate::engine::alive(&core), "test core failed");
    assert!(received.unwrap());
    drop(job);
    for process in [gateway, core] {
        for _ in 0..50 {
            if !crate::engine::alive(&process) {
                break;
            }
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
        assert!(!crate::engine::alive(&process));
    }
}
