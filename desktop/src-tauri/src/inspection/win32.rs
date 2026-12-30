//! Windows IP Helper provides both tables without running an external command
//! or making any changes to an adapter, address, route, or interface metric.
use super::{Adapter, Address, Snapshot};
use std::{mem::size_of, net::Ipv4Addr, ptr};
use windows::core::PCWSTR;
use windows_sys::Win32::{
    Foundation::{ERROR_BUFFER_OVERFLOW, ERROR_NO_DATA},
    NetworkManagement::{
        IpHelper::{
            FreeMibTable, GetAdaptersAddresses, GetIpForwardTable2, GAA_FLAG_SKIP_ANYCAST,
            GAA_FLAG_SKIP_DNS_SERVER, GAA_FLAG_SKIP_MULTICAST, IP_ADAPTER_ADDRESSES_LH,
            MIB_IPFORWARD_ROW2, MIB_IPFORWARD_TABLE2,
        },
        Ndis::IfOperStatusUp,
    },
    Networking::WinSock::{
        IpDadStateDuplicate, IpDadStateInvalid, IpDadStatePreferred, AF_INET, SOCKADDR_IN,
    },
};

pub(super) fn read() -> Option<Snapshot> {
    let mut local = adapters()?;
    let mut table = ptr::null_mut();
    // SAFETY: IP Helper allocates this table on success. Its header contains
    // the length of the trailing row array. No pointers escape the guard.
    unsafe {
        if GetIpForwardTable2(AF_INET, &mut table) != 0 || table.is_null() {
            return None;
        }
        let table = RouteTable(table);
        let count = (*table.0).NumEntries as usize;
        let first = ptr::addr_of!((*table.0).Table).cast::<MIB_IPFORWARD_ROW2>();
        for row in std::slice::from_raw_parts(first, count) {
            add_route(&mut local, row);
        }
    }
    Some(local)
}

struct RouteTable(*mut MIB_IPFORWARD_TABLE2);

impl Drop for RouteTable {
    fn drop(&mut self) {
        // SAFETY: created only from a successful GetIpForwardTable2 call.
        unsafe { FreeMibTable(self.0.cast()) }
    }
}

fn add_route(local: &mut Snapshot, row: &MIB_IPFORWARD_ROW2) {
    let dest = row.DestinationPrefix;
    // Only equally/more specific routes can divert traffic away from a
    // room's /24. In particular a default route or split VPN /1 is fine.
    if !(24..=32).contains(&dest.PrefixLength) || (!row.Immortal && row.ValidLifetime == 0) {
        return;
    }
    // SAFETY: the LUID is the same 64-bit identifier in both tables. Read
    // the IPv4 variant of the destination only after checking its family.
    unsafe {
        if dest.Prefix.si_family != AF_INET {
            return;
        }
        if let Some(adapter) = local.adapters.get_mut(&row.InterfaceLuid.Value) {
            let ip = Ipv4Addr::from(dest.Prefix.Ipv4.sin_addr.S_un.S_addr.to_ne_bytes());
            adapter.routes.push((ip, dest.PrefixLength));
        }
    }
}

fn adapters() -> Option<Snapshot> {
    let mut bytes = 15_000u32;
    for _ in 0..3 {
        if bytes == 0 || bytes > 2_000_000 {
            return None;
        }
        let mut buffer = vec![0u64; (bytes as usize).div_ceil(8)];
        let mut adapter = buffer.as_mut_ptr().cast::<IP_ADAPTER_ADDRESSES_LH>();
        let mut local = Snapshot::default();
        // SAFETY: the aligned backing buffer owns the linked lists and the
        // null-terminated friendly names. Only owned values leave this loop.
        unsafe {
            let flags = GAA_FLAG_SKIP_ANYCAST | GAA_FLAG_SKIP_MULTICAST | GAA_FLAG_SKIP_DNS_SERVER;
            match GetAdaptersAddresses(AF_INET as u32, flags, ptr::null(), adapter, &mut bytes) {
                ERROR_BUFFER_OVERFLOW => continue,
                ERROR_NO_DATA => return Some(local),
                0 => (),
                _ => return None,
            }
            while let Some(a) = adapter.as_ref() {
                adapter = a.Next;
                if a.OperStatus != IfOperStatusUp {
                    continue;
                }
                let mut entry = Adapter::default();
                if !a.FriendlyName.is_null() {
                    entry.name = PCWSTR(a.FriendlyName).to_string().unwrap_or_default();
                }
                let mut unicast = a.FirstUnicastAddress;
                while let Some(u) = unicast.as_ref() {
                    unicast = u.Next;
                    let addr = u.Address;
                    if addr.lpSockaddr.is_null()
                        || addr.iSockaddrLength < size_of::<SOCKADDR_IN>() as i32
                        || u.DadState == IpDadStateInvalid
                        || u.ValidLifetime == 0
                    {
                        continue;
                    }
                    let v4 = &*addr.lpSockaddr.cast::<SOCKADDR_IN>();
                    if v4.sin_family == AF_INET && u.OnLinkPrefixLength <= 32 {
                        entry.addresses.push(Address {
                            ip: Ipv4Addr::from(v4.sin_addr.S_un.S_addr.to_ne_bytes()),
                            prefix: u.OnLinkPrefixLength,
                            preferred: u.DadState == IpDadStatePreferred,
                            duplicate: u.DadState == IpDadStateDuplicate,
                        });
                    }
                }
                local.adapters.insert(a.Luid.Value, entry);
            }
        }
        return Some(local);
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn native_snapshot_joins_ipv4_loopback_to_its_own_routes() {
        // This only reads IP Helper. No probing, socket, TUN or external NIC
        // is required. Never include native interface details in failures.
        let local = read().expect("could not read local IPv4 tables");
        assert!(local.adapters.values().any(|a| {
            !a.name.is_empty()
                && a.addresses
                    .iter()
                    .any(|v| v.ip == Ipv4Addr::LOCALHOST && v.preferred)
                && a.routes.contains(&(Ipv4Addr::LOCALHOST, 32))
        }));
    }

    #[test]
    fn routes_must_be_live_on_an_active_adapter_and_compete_with_the_room() {
        let mut s = Snapshot::default();
        s.adapters.insert(8, Adapter::default());
        let mut row = MIB_IPFORWARD_ROW2::default();
        row.InterfaceLuid.Value = 8;
        row.ValidLifetime = 100;
        let mut dest = SOCKADDR_IN::default();
        dest.sin_family = AF_INET;
        dest.sin_addr.S_un.S_addr = u32::from_ne_bytes([10, 72, 1, 0]);
        row.DestinationPrefix.Prefix.Ipv4 = dest;
        for bits in [0, 1, 8, 16, 23, 33] {
            row.DestinationPrefix.PrefixLength = bits;
            add_route(&mut s, &row);
        }
        row.DestinationPrefix.PrefixLength = 24;
        row.ValidLifetime = 0;
        add_route(&mut s, &row);
        row.ValidLifetime = 100;
        row.InterfaceLuid.Value = 9;
        add_route(&mut s, &row);
        assert!(s.adapters[&8].routes.is_empty());
        row.InterfaceLuid.Value = 8;
        add_route(&mut s, &row);
        assert_eq!(s.adapters[&8].routes, [(Ipv4Addr::new(10, 72, 1, 0), 24)]);
    }
}
