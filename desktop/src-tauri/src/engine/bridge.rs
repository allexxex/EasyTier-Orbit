//! EasyTier uses its 30-hex account token both in GET and in a binary WS
//! message. Keep that protocol intact. A per-job socket accepts only that
//! account and talks exclusively to the pinned registration IP and port.
use super::{spawn, Process};
use crate::tls;
use base64::{engine::general_purpose::STANDARD, Engine as _};
use rustls::pki_types::ServerName;
use sha2::{Digest, Sha256};
use socket2::{Domain, Socket, Type};
use std::{
    env, io,
    mem::size_of,
    net::{Ipv4Addr, SocketAddr, TcpListener},
    os::windows::{
        ffi::OsStrExt,
        io::{AsRawSocket, FromRawSocket, OwnedHandle, RawSocket},
    },
    path::Path,
    sync::Arc,
    time::Duration,
};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::TcpStream,
    task::JoinSet,
    time::timeout,
};
use tokio_rustls::TlsConnector;
use windows_sys::Win32::{
    Foundation::{SetHandleInformation, HANDLE, HANDLE_FLAG_INHERIT},
    Networking::WinSock::{
        getsockopt, setsockopt, WSAGetLastError, SOL_SOCKET, SO_ACCEPTCONN, SO_EXCLUSIVEADDRUSE,
    },
};

pub(super) const ERROR: &str = "ip_gateway";
type Result<T> = std::result::Result<T, String>;

fn token(value: &str) -> bool {
    value.len() == 30 && value.bytes().all(|c| c.is_ascii_hexdigit())
}

fn target(endpoint: &str) -> Option<(SocketAddr, &str)> {
    let (host, account) = endpoint.strip_prefix("wss://")?.split_once('/')?;
    let addr = host
        .parse::<SocketAddr>()
        .ok()
        .filter(|a| a.port() > 0)
        .or_else(|| {
            Some(SocketAddr::new(
                host.trim_matches(['[', ']']).parse().ok()?,
                443,
            ))
        })?;
    if !token(account)
        || (host != addr.to_string() && !(addr.port() == 443 && host == authority(addr)))
    {
        return None;
    }
    Some((addr, account))
}

fn authority(addr: SocketAddr) -> String {
    let authority = addr.to_string();
    authority
        .strip_suffix(":443")
        .unwrap_or(&authority)
        .to_owned()
}

pub(crate) fn valid_pinned_config(base: &str, endpoint: &str, pin: &str) -> bool {
    tls::valid_pin(pin)
        && target(endpoint).is_some_and(|(addr, _)| tls::address(base) == Some(addr))
}

// SO_EXCLUSIVEADDRUSE must be set before bind. Merely reserving a port,
// then dropping the listener to launch a child, leaves a local race.
pub(super) fn listener() -> io::Result<TcpListener> {
    let socket = Socket::new(Domain::IPV4, Type::STREAM, None)?;
    let raw = socket.as_raw_socket();
    let enabled: i32 = 1;
    // SAFETY: raw is live. The address and size describe a Winsock BOOL.
    if unsafe {
        setsockopt(
            raw as usize,
            SOL_SOCKET,
            SO_EXCLUSIVEADDRUSE,
            (&raw const enabled).cast(),
            size_of::<i32>() as i32,
        )
    } != 0
    {
        return Err(io::Error::from_raw_os_error(unsafe { WSAGetLastError() }));
    }
    socket.bind(&SocketAddr::from((Ipv4Addr::LOCALHOST, 0)).into())?;
    socket.listen(8)?;
    // The process attribute list explicitly limits inheritance to this handle.
    if unsafe { SetHandleInformation(raw as HANDLE, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT) } == 0
    {
        return Err(io::Error::last_os_error());
    }
    Ok(socket.into())
}

pub(super) fn local_url(listener: &TcpListener, endpoint: &str) -> Result<String> {
    let (_, account) = target(endpoint).ok_or(ERROR)?;
    let addr = listener.local_addr().map_err(|_| ERROR)?;
    Ok(format!("ws://{addr}/{account}"))
}

pub(super) fn launch(
    listener: &TcpListener,
    endpoint: &str,
    pin: &str,
    workspace: &Path,
    job: &OwnedHandle,
) -> Result<OwnedHandle> {
    let (addr, account) = target(endpoint).ok_or(ERROR)?;
    if !tls::valid_pin(pin) {
        return Err(ERROR.into());
    }
    #[cfg(not(test))]
    let exe = env::current_exe().map_err(|_| ERROR)?;
    #[cfg(test)]
    let exe = std::path::PathBuf::from(env::var_os("ORBIT_TEST_GATEWAY").ok_or(ERROR)?);
    let system = env::var_os("SystemRoot").ok_or(ERROR)?;
    let socket = listener.as_raw_socket();
    let digest = Sha256::digest(account);
    // Fresh environment. The gateway only needs a hash of the authorized
    // account, never the device credentials, administrator password or proxy.
    let mut env: Vec<u16> = format!("ORBIT_WS_ADDR={addr}\0ORBIT_WS_HASH={digest:x}\0ORBIT_WS_PIN={pin}\0ORBIT_WS_SOCKET={socket}\0SystemRoot=")
        .encode_utf16().chain(system.encode_wide()).chain([0, 0]).collect();
    spawn(
        &exe,
        workspace,
        &mut env,
        job,
        Process::Gateway,
        Some(listener),
    )
    .map_err(|_| ERROR.into())
}

fn inherited_listener(raw: RawSocket) -> Result<TcpListener> {
    // Initialize Winsock before querying a handle inherited at process startup.
    drop(Socket::new(Domain::IPV4, Type::STREAM, None).map_err(|_| ERROR)?);
    let mut listening: i32 = 0;
    let mut size = size_of::<i32>() as i32;
    // SAFETY: Winsock validates the handle. Never assume ownership of
    // an arbitrary integer or of a non-listening socket from the environment.
    let rc = unsafe {
        getsockopt(
            raw as usize,
            SOL_SOCKET,
            SO_ACCEPTCONN,
            (&raw mut listening).cast(),
            &mut size,
        )
    };
    if rc != 0 || listening == 0 {
        return Err(ERROR.into());
    }
    // SAFETY: this new gateway process exclusively owns the above validated
    // listener handle, inherited once via PROC_THREAD_ATTRIBUTE_HANDLE_LIST.
    let listener = unsafe { TcpListener::from_raw_socket(raw) };
    if listener.local_addr().map_err(|_| ERROR)?.ip() != Ipv4Addr::LOCALHOST {
        return Err(ERROR.into());
    }
    Ok(listener)
}

pub(crate) fn run_ip_gateway() -> Result<()> {
    let read = |key| env::var(key).map_err(|_| ERROR);
    let socket = read("ORBIT_WS_SOCKET")?.parse().map_err(|_| ERROR)?;
    let listener = inherited_listener(socket)?;
    let addr = read("ORBIT_WS_ADDR")?.parse().map_err(|_| ERROR)?;
    let hash = read("ORBIT_WS_HASH")?;
    let pin = read("ORBIT_WS_PIN")?;
    let gateway = Gateway::new(addr, hash, &pin)?;
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .map_err(|_| ERROR)?
        .block_on(gateway.serve(listener))
        .map_err(|_| ERROR.into())
}

struct Gateway {
    addr: SocketAddr,
    hash: String,
    connector: TlsConnector,
}

impl Gateway {
    fn new(addr: SocketAddr, hash: String, pin: &str) -> Result<Self> {
        if addr.port() == 0 || !tls::valid_pin(&hash) || !tls::valid_pin(pin) {
            return Err(ERROR.into());
        }
        let connector = TlsConnector::from(Arc::new(tls::pinned_config(pin)?));
        Ok(Self {
            addr,
            hash,
            connector,
        })
    }

    async fn serve(self, listener: TcpListener) -> io::Result<()> {
        listener.set_nonblocking(true)?;
        let listener = tokio::net::TcpListener::from_std(listener)?;
        let route = Arc::new(self);
        let mut workers = JoinSet::new();
        loop {
            tokio::select! {
                _ = workers.join_next(), if !workers.is_empty() => (),
                conn = listener.accept() => {
                    let (stream, peer) = conn?;
                    if peer.ip() != Ipv4Addr::LOCALHOST || workers.len() >= 8 {
                        continue;
                    }
                    let route = route.clone();
                    workers.spawn(async move {
                        let _ = route.relay(stream).await;
                    });
                }
            }
        }
    }

    async fn relay(&self, mut client: TcpStream) -> io::Result<()> {
        let mut upstream = timeout(Duration::from_secs(10), async {
            let (req, end) = read_headers(&mut client).await?;
            let request = upgrade(
                &req[..end],
                &client.local_addr()?.to_string(),
                &self.hash,
                self.addr,
            )
            .ok_or(io::ErrorKind::InvalidData)?;
            let socket = TcpStream::connect(self.addr).await?;
            let name = ServerName::IpAddress(self.addr.ip().into());
            // No HTTP request, token, frame, redirect or transparent retry
            // can precede certificate and handshake signature verification.
            let mut tls = self.connector.connect(name, socket).await?;
            tls.write_all(request.as_bytes()).await?;
            let (reply, _) = read_headers(&mut tls).await?;
            if !reply.starts_with(b"HTTP/1.1 101 ") {
                return Err(io::ErrorKind::InvalidData.into());
            }
            // EasyTier also checks Sec-WebSocket-Accept. Preserve any bytes
            // already read beyond the header terminators on either side.
            client.write_all(&reply).await?;
            tls.write_all(&req[end..]).await?;
            Ok::<_, io::Error>(tls)
        })
        .await??;
        let (mut left, mut right) = client.split();
        let (mut source, mut sink) = tokio::io::split(&mut upstream);
        tokio::select! {
            r = tokio::io::copy(&mut left, &mut sink) => r?,
            r = tokio::io::copy(&mut source, &mut right) => r?,
        };
        Ok(())
    }
}

async fn read_headers(
    stream: &mut (impl tokio::io::AsyncRead + Unpin),
) -> io::Result<(Vec<u8>, usize)> {
    let mut data = vec![0; 8192];
    let mut n = 0usize;
    while n < data.len() {
        let count = stream.read(&mut data[n..]).await?;
        if count == 0 {
            return Err(io::ErrorKind::UnexpectedEof.into());
        }
        let from = n.saturating_sub(3);
        n += count;
        if let Some(offset) = data[from..n].windows(4).position(|w| w == b"\r\n\r\n") {
            data.truncate(n);
            return Ok((data, from + offset + 4));
        }
    }
    Err(io::ErrorKind::InvalidData.into())
}

// Both official 2.6.4 and 2.7.2 use exactly these five request headers.
// Reconstruct the upstream request; never tunnel a local HTTP request.
fn upgrade(bytes: &[u8], local: &str, expected: &str, remote: SocketAddr) -> Option<String> {
    let text = std::str::from_utf8(bytes).ok()?.strip_suffix("\r\n\r\n")?;
    let mut lines = text.split("\r\n");
    let account = lines
        .next()?
        .strip_prefix("GET /")?
        .strip_suffix(" HTTP/1.1")?;
    if !token(account) || format!("{:x}", Sha256::digest(account)) != expected {
        return None;
    }
    let mut seen = 0;
    let mut key = "";
    for line in lines {
        let (name, value) = line.split_once(": ")?;
        let flag = match name.to_ascii_lowercase().as_str() {
            "host" if value == local => 1,
            "connection" if value.eq_ignore_ascii_case("upgrade") => 2,
            "upgrade" if value.eq_ignore_ascii_case("websocket") => 4,
            "sec-websocket-version" if value == "13" => 8,
            "sec-websocket-key"
                if value.len() == 24 && STANDARD.decode(value).ok()?.len() == 16 =>
            {
                key = value;
                16
            }
            _ => return None,
        };
        if seen & flag != 0 {
            return None;
        }
        seen |= flag;
    }
    let host = authority(remote);
    (seen == 31).then(|| format!("GET /{account} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"))
}

#[cfg(test)]
mod tests;
