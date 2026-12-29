//! Read-only. Only counts and verdicts leave this module, never adapter names,
//! OS account information, IP addresses or a raw HTTP response.
use crate::service::Service;
use serde::Serialize;
use std::{mem::size_of, net::Ipv4Addr, ptr};
use windows_sys::Win32::{
    Foundation::{CloseHandle, ERROR_BUFFER_OVERFLOW, ERROR_NO_DATA},
    NetworkManagement::{
        IpHelper::{
            GetAdaptersAddresses, GAA_FLAG_SKIP_ANYCAST, GAA_FLAG_SKIP_DNS_SERVER,
            GAA_FLAG_SKIP_MULTICAST, IP_ADAPTER_ADDRESSES_LH,
        },
        Ndis::IfOperStatusUp,
    },
    Networking::WinSock::{AF_INET, SOCKADDR_IN},
    Security::{GetTokenInformation, TokenElevation, TOKEN_ELEVATION, TOKEN_QUERY},
    System::Threading::{GetCurrentProcess, OpenProcessToken},
};

#[derive(Serialize)]
pub struct Report {
    core: String,
    elevated: Option<bool>,
    expected: usize,
    matched: Option<usize>,
    overlap: Option<bool>,
    endpoint: String,
}

fn elevated() -> Option<bool> {
    let mut token = ptr::null_mut();
    let mut info = TOKEN_ELEVATION::default();
    let mut size = 0;
    // Query the current token only. No privilege or token is modified.
    unsafe {
        if OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut token) == 0 {
            return None;
        }
        let ok = GetTokenInformation(
            token,
            TokenElevation,
            (&mut info as *mut TOKEN_ELEVATION).cast(),
            size_of::<TOKEN_ELEVATION>() as u32,
            &mut size,
        );
        CloseHandle(token);
        (ok != 0).then_some(info.TokenIsElevated != 0)
    }
}

fn interfaces() -> Option<Vec<(Ipv4Addr, u8)>> {
    let mut bytes = 15_000u32;
    for _ in 0..3 {
        if bytes == 0 || bytes > 2_000_000 {
            return None;
        }
        // Keep the aligned backing buffer alive while walking the Win32 lists.
        let mut buffer = vec![0u64; (bytes as usize).div_ceil(8)];
        let mut adapter = buffer.as_mut_ptr().cast::<IP_ADAPTER_ADDRESSES_LH>();
        let mut result = Vec::new();
        unsafe {
            let flags = GAA_FLAG_SKIP_ANYCAST | GAA_FLAG_SKIP_MULTICAST | GAA_FLAG_SKIP_DNS_SERVER;
            match GetAdaptersAddresses(AF_INET as u32, flags, ptr::null(), adapter, &mut bytes) {
                ERROR_BUFFER_OVERFLOW => continue,
                ERROR_NO_DATA => return Some(result),
                0 => (),
                _ => return None,
            }
            while let Some(a) = adapter.as_ref() {
                adapter = a.Next;
                if a.OperStatus != IfOperStatusUp {
                    continue;
                }
                let mut unicast = a.FirstUnicastAddress;
                while let Some(u) = unicast.as_ref() {
                    unicast = u.Next;
                    let addr = u.Address;
                    if addr.lpSockaddr.is_null()
                        || addr.iSockaddrLength < size_of::<SOCKADDR_IN>() as i32
                    {
                        continue;
                    }
                    let v4 = &*addr.lpSockaddr.cast::<SOCKADDR_IN>();
                    if v4.sin_family == AF_INET && u.OnLinkPrefixLength <= 32 {
                        result.push((
                            Ipv4Addr::from(v4.sin_addr.S_un.S_addr.to_ne_bytes()),
                            u.OnLinkPrefixLength,
                        ));
                    }
                }
            }
        }
        return Some(result);
    }
    None
}

fn matches(rooms: &[Ipv4Addr], local: &[(Ipv4Addr, u8)]) -> (usize, bool) {
    let mut count = 0;
    let mut overlap = false;
    for (i, room) in rooms.iter().enumerate() {
        if rooms[..i]
            .iter()
            .any(|other| other.octets()[..3] == room.octets()[..3])
        {
            overlap = true;
        }
        let mut exact = 0;
        for &(ip, prefix) in local {
            if ip == *room {
                exact += 1;
                continue;
            }
            let bits = prefix.min(24);
            if bits > 0 && (ip.to_bits() ^ room.to_bits()).leading_zeros() >= u32::from(bits) {
                overlap = true;
            }
        }
        // A single local address may be claimed by two different servers.
        if exact
            > rooms[..i]
                .iter()
                .filter(|earlier| **earlier == *room)
                .count()
        {
            count += 1;
        }
        if exact > 1 {
            overlap = true;
        }
    }
    (count, overlap)
}

pub async fn inspect(
    service: &Service,
    base: Option<String>,
    rooms: Vec<Ipv4Addr>,
) -> Result<Report, String> {
    if rooms.len() > 1024 || rooms.iter().any(|a| !a.is_private()) {
        return Err("invalid_request".into());
    }
    let local = tauri::async_runtime::spawn_blocking(move || {
        let result = interfaces().map(|ips| matches(&rooms, &ips));
        Report {
            core: crate::versions::status()
                .ok()
                .and_then(|data| {
                    data.as_str()
                        .or_else(|| data["status"].as_str())
                        .map(str::to_owned)
                })
                .unwrap_or_else(|| "unknown".to_owned()),
            elevated: elevated(),
            expected: rooms.len(),
            matched: result.map(|x| x.0),
            overlap: result.map(|x| x.1),
            endpoint: "skipped".into(),
        }
    });
    let check = async {
        let Some(url) = base else {
            return "skipped".to_owned();
        };
        match service.check_device(&url).await {
            Ok(()) => "ready".into(),
            Err(key) => key,
        }
    };
    let (local, endpoint) = tokio::join!(local, check);
    let mut result = local.map_err(|_| "core_check")?;
    result.endpoint = endpoint;
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn room_networks_and_active_interfaces() {
        let a = Ipv4Addr::new(10, 84, 7, 1);
        let b = Ipv4Addr::new(10, 84, 7, 2);
        let c = Ipv4Addr::new(10, 84, 12, 1);
        assert_eq!(matches(&[a], &[(a, 24), (c, 24)]), (1, false));
        assert_eq!(matches(&[a], &[(c, 16)]), (0, true));
        assert_eq!(matches(&[a, b], &[]), (0, true));
        assert_eq!(matches(&[a, a], &[(a, 24)]), (1, true));
        assert_eq!(matches(&[a, a], &[(a, 24), (a, 24)]), (2, true));
        assert_eq!(matches(&[a], &[(a, 24), (a, 24)]), (1, true));
        assert_eq!(matches(&[a, c], &[(a, 24)]), (1, false));
    }
    #[tokio::test]
    async fn offline_check_is_read_only_and_returns_only_verdicts() {
        let v = inspect(&Service::default(), None, vec![]).await.unwrap();
        assert_eq!(v.endpoint, "skipped");
        assert_eq!(v.expected, 0);
        assert!(v.elevated.is_some());
        assert_eq!(v.matched, Some(0));
        assert_eq!(v.overlap, Some(false));
        assert_eq!(
            serde_json::to_value(&v).unwrap().as_object().unwrap().len(),
            6
        );
    }
}
