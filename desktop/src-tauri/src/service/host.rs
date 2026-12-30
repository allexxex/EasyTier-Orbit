//! User-opted machine service. Only the installed, elevated desktop can edit
//! its protected state. Only a pinned core's job has a private WS listener.
use super::{http, identity::hostname, Result, MAX_SERVERS};
use crate::engine::{valid_lease, valid_pinned_config, Engine};
use serde::{Deserialize, Serialize};
use std::{
    collections::BTreeMap,
    env, fs,
    mem::size_of,
    os::windows::fs::MetadataExt,
    path::{Path, PathBuf},
    ptr::{null, null_mut},
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex,
    },
    thread,
    time::{Duration, Instant},
};
use windows_sys::Win32::{
    Foundation::{GetLastError, LocalFree, ERROR_SERVICE_DOES_NOT_EXIST},
    Security::{
        Authorization::ConvertStringSecurityDescriptorToSecurityDescriptorW,
        Cryptography::{
            BCryptGenRandom, CryptProtectData, CryptUnprotectData, BCRYPT_USE_SYSTEM_PREFERRED_RNG,
            CRYPTPROTECT_LOCAL_MACHINE, CRYPTPROTECT_UI_FORBIDDEN, CRYPT_INTEGER_BLOB,
        },
        SECURITY_ATTRIBUTES,
    },
    Storage::FileSystem::FILE_ATTRIBUTE_REPARSE_POINT,
    System::{
        Registry::{RegCreateKeyExW, REG_CREATED_NEW_KEY},
        Services::*,
    },
};
use winreg::{
    enums::{HKEY_LOCAL_MACHINE, KEY_READ, KEY_WRITE, REG_BINARY},
    RegKey, RegValue,
};

const NAME: &str = "EasyTierOrbit";
const STATE: &str = r"SYSTEM\CurrentControlSet\Services\EasyTierOrbit\Orbit";
const FAILED: &str = "service_failed";
const FOREIGN: &str = "service_conflict";
const STOPPED: &str = "service_stopped";
const STORE: &str = "service_store";
pub(super) const PENDING: &str = "service_handover_pending";
const POLL: Duration = Duration::from_millis(350);
static QUIT: AtomicBool = AtomicBool::new(false);
static WRITER: Mutex<()> = Mutex::new(());
type Profiles = BTreeMap<String, Profile>;

#[derive(Serialize, Deserialize, Clone, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub(super) struct Profile {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(super) guard: Option<String>,
    pub(super) id: String,
    pub(super) endpoint: String,
    pub(super) lease: String,
    // SYSTEM cannot use the desktop user's certificate store. Preserve the
    // selected pin inside the same protected revision as the WSS endpoint.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pin: Option<String>,
}

impl Profile {
    pub(super) fn new(
        id: String,
        endpoint: String,
        previous: Option<&Self>,
        pin: Option<String>,
    ) -> Result<Self> {
        if let Some(old) = previous.filter(|p| p.id == id && p.endpoint == endpoint && p.pin == pin)
        {
            return Ok(old.clone());
        }
        let mut lease = String::new();
        if cfg!(feature = "installed") {
            // This opaque job name never includes an address or a device credential.
            let mut bytes = [0u8; 16];
            if unsafe {
                BCryptGenRandom(
                    null_mut(),
                    bytes.as_mut_ptr(),
                    bytes.len() as u32,
                    BCRYPT_USE_SYSTEM_PREFERRED_RNG,
                )
            } != 0
            {
                return Err(STORE.into());
            }
            lease = format!("{:032x}", u128::from_le_bytes(bytes));
        }
        Ok(Self {
            guard: None,
            id,
            endpoint,
            lease,
            pin,
        })
    }

    fn valid_endpoint(&self, base: &str) -> bool {
        http::valid_config(base, &self.endpoint)
            && self
                .pin
                .as_deref()
                .is_none_or(|pin| valid_pinned_config(base, &self.endpoint, pin))
    }

    pub(super) fn ensure(
        &self,
        engine: &mut Engine,
        runtime: &Path,
        name: &str,
        base: &str,
    ) -> Result<()> {
        if !self.valid_endpoint(base) {
            return Err("invalid_response".into());
        }
        engine.ensure_config(
            runtime,
            &self.id,
            name,
            &self.endpoint,
            &self.lease,
            self.pin.as_deref(),
        )
    }

    fn reuse_service_lease(&mut self, old: Option<&Self>) {
        if let Some(p) =
            old.filter(|p| p.id == self.id && p.endpoint == self.endpoint && p.pin == self.pin)
        {
            self.lease.clone_from(&p.lease);
        }
    }
}

#[derive(Serialize)]
pub(crate) struct Status {
    pub installed: bool,
    pub enabled: bool,
    pub running: bool,
    pub recovering: u32,
    pub origins: Vec<String>,
    // A running service can temporarily lack its latest receipt. Only SCM
    // can confirm that there are no longer live jobs to transfer.
    #[serde(skip)]
    pub(super) stopped: bool,
}

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain([0]).collect()
}
fn valid(profiles: &Profiles) -> bool {
    let mut unique = std::collections::BTreeSet::new();
    profiles.len() <= MAX_SERVERS
        && profiles.iter().all(|(base, p)| {
            valid_lease(&p.lease)
                && p.guard.as_ref().is_none_or(|key| http::hex(key, 64))
                && unique.insert(&p.lease)
                && http::origin(base).as_ref() == Ok(base)
                && http::uuid(&p.id)
                && p.valid_endpoint(base)
        })
}

fn paths() -> Result<(PathBuf, String)> {
    let dir: String = RegKey::predef(HKEY_LOCAL_MACHINE)
        .open_subkey(r"SOFTWARE\Microsoft\Windows\CurrentVersion")
        .and_then(|k| k.get_value("ProgramFilesDir"))
        .map_err(|_| FOREIGN)?;
    let root = PathBuf::from(dir).join("EasyTier Orbit");
    let exe = root.join("easytier-orbit.exe");
    if !cfg!(feature = "installed")
        || !root.is_absolute()
        || env::current_exe().map_err(|_| FOREIGN)? != exe
        || [&root, &exe].iter().any(|p| {
            fs::symlink_metadata(p).map_or(true, |m| {
                m.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0
            })
        })
    {
        return Err(FOREIGN.into());
    }
    Ok((root, format!("\"{}\" --service", exe.display())))
}

struct Handle(SC_HANDLE);
impl Drop for Handle {
    fn drop(&mut self) {
        unsafe {
            CloseServiceHandle(self.0);
        }
    }
}
fn manager(extra: u32) -> Result<Handle> {
    let ptr = unsafe { OpenSCManagerW(null(), null(), SC_MANAGER_CONNECT | extra) };
    if ptr.is_null() {
        Err(FAILED.into())
    } else {
        Ok(Handle(ptr))
    }
}
fn open(access: u32) -> Result<Option<Handle>> {
    let (_, command) = paths()?;
    let mgr = manager(0)?;
    let h = unsafe {
        OpenServiceW(
            mgr.0,
            wide(NAME).as_ptr(),
            access | SERVICE_QUERY_CONFIG | SERVICE_QUERY_STATUS,
        )
    };
    if h.is_null() {
        return if unsafe { GetLastError() } == ERROR_SERVICE_DOES_NOT_EXIST {
            Ok(None)
        } else {
            Err(FAILED.into())
        };
    }
    let handle = Handle(h);
    // QueryServiceConfig's complete buffer is bounded by 8 KiB. Ensure the
    // service belongs to this exact installation before any state change.
    let mut buf = [0usize; 1024];
    let mut needed = 0;
    let cfg = buf.as_mut_ptr() as *mut QUERY_SERVICE_CONFIGW;
    let expected = wide(&command);
    unsafe {
        if QueryServiceConfigW(h, cfg, size_of::<[usize; 1024]>() as u32, &mut needed) == 0
            || (*cfg).dwServiceType != SERVICE_WIN32_OWN_PROCESS
            || (*cfg).lpBinaryPathName.is_null()
            || expected
                .iter()
                .enumerate()
                .any(|(i, c)| *(*cfg).lpBinaryPathName.add(i) != *c)
        {
            return Err(FOREIGN.into());
        }
    }
    Ok(Some(handle))
}

impl Handle {
    fn info(&self) -> Result<SERVICE_STATUS_PROCESS> {
        let mut state = SERVICE_STATUS_PROCESS::default();
        let mut used = 0;
        if unsafe {
            QueryServiceStatusEx(
                self.0,
                SC_STATUS_PROCESS_INFO,
                (&mut state as *mut SERVICE_STATUS_PROCESS).cast(),
                size_of::<SERVICE_STATUS_PROCESS>() as u32,
                &mut used,
            )
        } == 0
        {
            return Err(FAILED.into());
        }
        Ok(state)
    }
    fn wait(&self, want: u32) -> Result<()> {
        let start = Instant::now();
        while self.info()?.dwCurrentState != want {
            if start.elapsed() > Duration::from_secs(24) {
                return Err(FAILED.into());
            }
            thread::sleep(Duration::from_millis(120));
        }
        Ok(())
    }
    fn start(&self) -> Result<()> {
        if self.info()?.dwCurrentState == SERVICE_STOPPED
            && unsafe { StartServiceW(self.0, 0, null()) } == 0
        {
            return Err(FAILED.into());
        }
        self.wait(SERVICE_RUNNING)
    }
}

// DPAPI machine protection alone does not restrict other local users. Create
// the key with a protected DACL granting access only to SYSTEM and admins.
fn create_key() -> Result<RegKey> {
    let mut sd = null_mut();
    let mut key = null_mut();
    let mut kind = 0;
    unsafe {
        if ConvertStringSecurityDescriptorToSecurityDescriptorW(
            wide("D:P(A;;KA;;;SY)(A;;KA;;;BA)").as_ptr(),
            1,
            &mut sd,
            null_mut(),
        ) == 0
        {
            return Err(STORE.into());
        }
        let attr = SECURITY_ATTRIBUTES {
            nLength: size_of::<SECURITY_ATTRIBUTES>() as u32,
            lpSecurityDescriptor: sd,
            bInheritHandle: 0,
        };
        let rc = RegCreateKeyExW(
            HKEY_LOCAL_MACHINE,
            wide(STATE).as_ptr(),
            0,
            null(),
            0,
            KEY_READ | KEY_WRITE,
            &attr,
            &mut key,
            &mut kind,
        );
        LocalFree(sd);
        if rc != 0 {
            return Err(STORE.into());
        }
    }
    let key = RegKey::predef(key);
    if kind != REG_CREATED_NEW_KEY {
        return Err(FOREIGN.into());
    }
    Ok(key)
}
fn store(write: bool) -> Result<RegKey> {
    RegKey::predef(HKEY_LOCAL_MACHINE)
        .open_subkey_with_flags(
            STATE,
            if write {
                KEY_READ | KEY_WRITE
            } else {
                KEY_READ
            },
        )
        .map_err(|_| STORE.into())
}
fn dpapi(input: &mut [u8], protect: bool) -> Result<Vec<u8>> {
    if input.is_empty() || input.len() > 131072 {
        return Err(STORE.into());
    }
    let src = CRYPT_INTEGER_BLOB {
        cbData: input.len() as u32,
        pbData: input.as_mut_ptr(),
    };
    let mut dest = CRYPT_INTEGER_BLOB::default();
    unsafe {
        let success = if protect {
            CryptProtectData(
                &src,
                null(),
                null(),
                null(),
                null(),
                CRYPTPROTECT_LOCAL_MACHINE | CRYPTPROTECT_UI_FORBIDDEN,
                &mut dest,
            )
        } else {
            CryptUnprotectData(
                &src,
                null_mut(),
                null(),
                null(),
                null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut dest,
            )
        };
        if success == 0 || dest.pbData.is_null() {
            return Err(STORE.into());
        }
        let bytes = std::slice::from_raw_parts_mut(dest.pbData, dest.cbData as usize);
        let output = bytes.to_vec();
        bytes.fill(0);
        LocalFree(dest.pbData.cast());
        Ok(output)
    }
}

fn read_blob(key: &RegKey) -> Result<Vec<u8>> {
    let value = key.get_raw_value("Profiles").map_err(|_| STORE)?;
    if value.vtype != REG_BINARY || value.bytes.len() > 131072 {
        return Err(STORE.into());
    }
    Ok(value.bytes)
}
fn decrypt(mut blob: Vec<u8>) -> Result<Profiles> {
    let mut bytes = dpapi(&mut blob, false)?;
    let data = serde_json::from_slice::<Profiles>(&bytes);
    bytes.fill(0);
    data.ok().filter(valid).ok_or(STORE.into())
}
fn write(key: &RegKey, p: &Profiles) -> Result<Vec<u8>> {
    if !valid(p) {
        return Err(STORE.into());
    }
    let mut bytes = serde_json::to_vec(p).map_err(|_| STORE)?;
    let blob = dpapi(&mut bytes, true);
    bytes.fill(0);
    let blob = blob?;
    key.set_raw_value(
        "Profiles",
        &RegValue {
            vtype: REG_BINARY,
            bytes: blob.clone(),
        },
    )
    .map_err(|_| STORE)?;
    Ok(blob)
}
fn receipt(blob: &[u8], pid: u32) -> String {
    use sha2::{Digest, Sha256};
    format!("{pid}:{:x}", Sha256::digest(blob))
}
// SCM repeats the final action indefinitely. End the schedule with NONE
// so persistent failures cannot cause an unbounded process restart loop.
const RECOVERY: [SC_ACTION; 4] = [
    SC_ACTION {
        Type: SC_ACTION_RESTART,
        Delay: 2_000,
    },
    SC_ACTION {
        Type: SC_ACTION_RESTART,
        Delay: 10_000,
    },
    SC_ACTION {
        Type: SC_ACTION_RESTART,
        Delay: 30_000,
    },
    SC_ACTION {
        Type: SC_ACTION_NONE,
        Delay: 0,
    },
];
fn configure_recovery(key: &RegKey) -> Result<()> {
    // Installed by the service on its first boot, including in-place
    // upgrades retaining a 0.7 service. Do not reset the failure counter
    // or overwrite later operator policy on every restart.
    if key.get_value::<u32, _>("RecoveryVersion").ok() == Some(1) {
        return Ok(());
    }
    let h = open(SERVICE_CHANGE_CONFIG | SERVICE_START)?.ok_or(FOREIGN)?;
    if h.info()?.dwProcessId != std::process::id() {
        return Err(FOREIGN.into());
    }
    let mut actions = RECOVERY;
    let policy = SERVICE_FAILURE_ACTIONSW {
        dwResetPeriod: 24 * 60 * 60,
        cActions: actions.len() as u32,
        lpsaActions: actions.as_mut_ptr(),
        ..Default::default()
    };
    let flag = SERVICE_FAILURE_ACTIONS_FLAG {
        fFailureActionsOnNonCrashFailures: 1,
    };
    // SAFETY: the verified handle is for this service process. The stack
    // structures and action array remain live across both synchronous calls.
    unsafe {
        if ChangeServiceConfig2W(
            h.0,
            SERVICE_CONFIG_FAILURE_ACTIONS,
            (&raw const policy).cast(),
        ) == 0
            || ChangeServiceConfig2W(
                h.0,
                SERVICE_CONFIG_FAILURE_ACTIONS_FLAG,
                (&raw const flag).cast(),
            ) == 0
        {
            return Err(FAILED.into());
        }
    }
    key.set_value("RecoveryVersion", &1u32)
        .map_err(|_| STORE.into())
}
// Receipts are bound to BOTH the service process and the encrypted revision.
// A zero mask keeps the original all-ready receipt, also used by the installer.
// Partial failures use positions in that revision's canonical BTreeMap order.
const _: () = assert!(MAX_SERVERS < u16::BITS as usize);
fn applied(revision: &str, failed: u16) -> String {
    if failed == 0 {
        revision.to_owned()
    } else {
        format!("{revision}:failed:{failed:04x}")
    }
}
fn failures(value: &str, revision: &str, count: usize) -> Option<u16> {
    if value == revision {
        return Some(0);
    }
    let suffix = value.strip_prefix(revision)?.strip_prefix(":failed:")?;
    let mask = u16::from_str_radix(suffix, 16).ok()?;
    (count <= MAX_SERVERS && mask > 0 && mask < (1u16 << count) && value == applied(revision, mask))
        .then_some(mask)
}
#[derive(Clone, Copy)]
enum WaitFor {
    All,
    Profile(usize),
    Retired,
}
impl WaitFor {
    fn accepts(self, failed: u16) -> bool {
        match self {
            Self::All => failed == 0,
            Self::Profile(i) => failed & (1 << i) == 0,
            // The worker drops retired jobs before writing any receipt.
            Self::Retired => true,
        }
    }
}
fn acknowledged(
    key: &RegKey,
    service: &Handle,
    blob: &[u8],
    count: usize,
    scope: WaitFor,
) -> Result<()> {
    let start = Instant::now();
    loop {
        let state = service.info()?;
        if state.dwCurrentState != SERVICE_RUNNING {
            return Err(STOPPED.into());
        }
        if let Some(failed) = key
            .get_value::<String, _>("Applied")
            .ok()
            .and_then(|v| failures(&v, &receipt(blob, state.dwProcessId), count))
        {
            // A completed but failed launch must not hold the shared writer
            // lock for 20s while other origins are trying to refresh.
            return if scope.accepts(failed) {
                Ok(())
            } else {
                Err(FAILED.into())
            };
        }
        if start.elapsed() > Duration::from_secs(20) {
            return Err(FAILED.into());
        }
        thread::sleep(Duration::from_millis(160));
    }
}
const DELETE_RIGHT: u32 = 0x10000;
fn unregister(h: &Handle) -> Result<()> {
    let status = h.info()?.dwCurrentState;
    if status != SERVICE_STOPPED {
        if status != SERVICE_STOP_PENDING {
            let mut s = SERVICE_STATUS::default();
            if unsafe { ControlService(h.0, SERVICE_CONTROL_STOP, &mut s) } == 0 {
                return Err(FAILED.into());
            }
        }
        h.wait(SERVICE_STOPPED)?;
    }
    if let Ok(key) = store(true) {
        write(&key, &Profiles::new())?;
    }
    if unsafe { DeleteService(h.0) } == 0 {
        return Err(FAILED.into());
    }
    Ok(())
}
fn install(profiles: &Profiles) -> Result<()> {
    let (_, cmd) = paths()?;
    let mgr = manager(SC_MANAGER_CREATE_SERVICE)?;
    let h = unsafe {
        CreateServiceW(
            mgr.0,
            wide(NAME).as_ptr(),
            wide("EasyTier Orbit").as_ptr(),
            SERVICE_QUERY_STATUS | SERVICE_START | SERVICE_STOP | DELETE_RIGHT,
            SERVICE_WIN32_OWN_PROCESS,
            SERVICE_AUTO_START,
            SERVICE_ERROR_NORMAL,
            wide(&cmd).as_ptr(),
            null(),
            null_mut(),
            null(),
            null(),
            null(),
        )
    };
    if h.is_null() {
        return Err(FAILED.into());
    }
    let h = Handle(h);
    let result = (|| {
        let key = create_key()?;
        let blob = write(&key, profiles)?;
        h.start()?;
        acknowledged(&key, &h, &blob, profiles.len(), WaitFor::All)
    })();
    if result.is_err() {
        unregister(&h)?;
    }
    result
}

pub(crate) fn remove() -> Result<()> {
    remove_checked(None)
}

fn check_handover(state: u32, saved: &Profiles, desktop: &Profiles) -> Result<()> {
    if state != SERVICE_STOPPED && saved.iter().any(|(base, p)| desktop.get(base) != Some(p)) {
        return Err(PENDING.into());
    }
    Ok(())
}

// Uninstall explicitly discards the service. The desktop switch must first
// hold every service job, including servers still reconnecting after reboot.
pub(super) fn remove_checked(desktop: Option<&Profiles>) -> Result<()> {
    let _lock = WRITER.lock().map_err(|_| FAILED)?;
    if let Some(h) = open(SERVICE_STOP | DELETE_RIGHT)? {
        if let Some(profiles) = desktop {
            let saved = decrypt(read_blob(&store(false)?)?)?;
            check_handover(h.info()?.dwCurrentState, &saved, profiles)?;
        }
        unregister(&h)?;
    }
    Ok(())
}
pub(super) fn enable(profiles: &Profiles) -> Result<()> {
    let _lock = WRITER.lock().map_err(|_| FAILED)?;
    if let Some(h) = open(SERVICE_START)? {
        h.start()?;
        let key = store(false)?;
        let blob = read_blob(&key)?;
        acknowledged(&key, &h, &blob, decrypt(blob.clone())?.len(), WaitFor::All)
    } else {
        install(profiles)
    }
}
pub(super) fn status() -> Result<Status> {
    let d = Status {
        installed: cfg!(feature = "installed") && !cfg!(test),
        enabled: false,
        running: false,
        recovering: 0,
        origins: vec![],
        stopped: true,
    };
    if !d.installed {
        return Ok(d);
    }
    let _lock = WRITER.lock().map_err(|_| FAILED)?;
    let Some(h) = open(0)? else { return Ok(d) };
    let key = store(false)?;
    let blob = read_blob(&key)?;
    let info = h.info()?;
    let origins: Vec<_> = decrypt(blob.clone())?.into_keys().collect();
    let failed = if info.dwCurrentState == SERVICE_RUNNING {
        key.get_value::<String, _>("Applied")
            .ok()
            .and_then(|v| failures(&v, &receipt(&blob, info.dwProcessId), origins.len()))
    } else {
        None
    };
    Ok(Status {
        enabled: true,
        running: failed == Some(0),
        recovering: failed.unwrap_or_default().count_ones(),
        origins,
        stopped: info.dwCurrentState == SERVICE_STOPPED,
        ..d
    })
}

// Roll back a failed addition or replacement as a fresh revision. Removing
// a connection is intentional and must never resurrect a retired profile.
fn commit_profile(
    previous: &Profiles,
    next: &Profiles,
    mut save: impl FnMut(&Profiles) -> Result<Vec<u8>>,
    confirm: impl FnOnce(&[u8]) -> Result<()>,
) -> Result<()> {
    let revision = save(next)?;
    if let Err(e) = confirm(&revision) {
        save(previous)?;
        return Err(e);
    }
    Ok(())
}

// One atomic value covers all servers. Profile changes require a receipt
// for the same revision and the specific origin being updated.
pub(super) fn route(base: &str, profile: Option<&mut Profile>) -> Result<bool> {
    if !cfg!(feature = "installed") || cfg!(test) {
        return Ok(false);
    }
    let _lock = WRITER.lock().map_err(|_| FAILED)?;
    let Some(h) = open(0)? else { return Ok(false) };
    let key = store(true)?;
    let blob = read_blob(&key)?;
    let mut p = decrypt(blob.clone())?;
    if let Some(profile) = profile {
        if h.info()?.dwCurrentState != SERVICE_RUNNING {
            return Err(STOPPED.into());
        }
        // A new desktop process has no in-memory lease after a tray exit.
        profile.reuse_service_lease(p.get(base));
        let scope = WaitFor::Profile(p.keys().take_while(|s| s.as_str() < base).count());
        if p.get(base) == Some(profile) {
            acknowledged(&key, &h, &blob, p.len(), scope)?;
        } else {
            let mut next = p.clone();
            next.insert(base.to_owned(), profile.clone());
            commit_profile(
                &p,
                &next,
                |v| write(&key, v),
                |b| acknowledged(&key, &h, b, next.len(), scope),
            )?;
        }
        return Ok(true);
    }
    let changed = if base.is_empty() {
        let any = !p.is_empty();
        p.clear();
        any
    } else {
        p.remove(base).is_some()
    };
    let next = if changed { write(&key, &p)? } else { blob };
    if h.info()?.dwCurrentState == SERVICE_STOPPED {
        return Ok(true);
    }
    acknowledged(&key, &h, &next, p.len(), WaitFor::Retired)?;
    Ok(true)
}

unsafe extern "system" fn control(code: u32) {
    if matches!(code, SERVICE_CONTROL_STOP | SERVICE_CONTROL_SHUTDOWN) {
        QUIT.store(true, Ordering::Release);
    }
}
fn report(handle: SERVICE_STATUS_HANDLE, state: u32, code: u32) {
    let s = SERVICE_STATUS {
        dwServiceType: SERVICE_WIN32_OWN_PROCESS,
        dwCurrentState: state,
        dwControlsAccepted: if state == SERVICE_RUNNING {
            SERVICE_ACCEPT_STOP | SERVICE_ACCEPT_SHUTDOWN
        } else {
            0
        },
        dwWin32ExitCode: code,
        dwWaitHint: if state == SERVICE_START_PENDING {
            15000
        } else if state == SERVICE_STOP_PENDING {
            30000
        } else {
            0
        },
        ..Default::default()
    };
    unsafe {
        SetServiceStatus(handle, &s);
    }
}
// A temporary store error at boot or during a refresh must not terminate
// every active engine. Existing jobs may keep running during bounded retries,
// but no new work is launched until the current revision has been validated.
fn retry_store<T>(
    mut load: impl FnMut() -> Result<T>,
    mut stopped: impl FnMut() -> bool,
    mut pause: impl FnMut(Duration),
) -> Result<Option<T>> {
    let mut retries = 10;
    loop {
        if stopped() {
            return Ok(None);
        }
        match load() {
            Ok(value) => return Ok(Some(value)),
            Err(e) if e == STORE && retries > 0 => {
                retries -= 1;
                for _ in 0..3 {
                    if stopped() {
                        return Ok(None);
                    }
                    pause(POLL);
                }
            }
            Err(e) => return Err(e),
        }
    }
}

fn access_store<T>(load: impl FnMut() -> Result<T>) -> Result<Option<T>> {
    retry_store(load, || QUIT.load(Ordering::Acquire), thread::sleep)
}

// Delay retries only for the failing profile. A healthy worker, a different
// origin and all retirements stay on the regular 350ms poll.
#[derive(Default)]
struct Health {
    retry_after: BTreeMap<String, Instant>,
}
impl Health {
    fn poll(
        &mut self,
        now: Instant,
        desired: &Profiles,
        mut ensure: impl FnMut(&str, &Profile) -> Result<()>,
    ) -> u16 {
        let mut failed = 0;
        for (i, (base, p)) in desired.iter().enumerate() {
            if self.retry_after.get(base).is_some_and(|until| *until > now) {
                failed |= 1 << i;
            } else if ensure(base, p).is_err() {
                self.retry_after.insert(base.clone(), now + POLL * 12);
                failed |= 1 << i;
            } else {
                self.retry_after.remove(base);
            }
        }
        failed
    }
}

// Each origin refreshes independently. The worker must be able to retire
// another job even if one hub is offline, or a TLS connection takes seconds.
struct NetworkWatch {
    profile: Profile,
    ready: Arc<AtomicBool>,
    task: tokio::task::JoinHandle<()>,
}

impl Drop for NetworkWatch {
    fn drop(&mut self) {
        self.task.abort();
    }
}

fn monitor(
    runtime: &tokio::runtime::Runtime,
    service: &Arc<super::Service>,
    desired: &Profiles,
    watches: &mut BTreeMap<String, NetworkWatch>,
) {
    watches.retain(|base, watch| desired.get(base) == Some(&watch.profile));
    for (base, profile) in desired {
        let Some(key) = profile.guard.as_ref() else {
            continue;
        };
        if watches.contains_key(base) {
            continue;
        }
        let origin = base.clone();
        let device = profile.id.clone();
        let pin = profile.pin.clone();
        let key = key.clone();
        let service = service.clone();
        let ready = Arc::new(AtomicBool::new(false));
        let checked = ready.clone();
        let task = runtime.spawn(async move {
            let mut state = super::guard::Checked::default();
            loop {
                let ok = match service.connection(&origin, pin.clone()) {
                    Ok(connection) => service
                        .networks
                        .check_service(&mut state, &connection, &device, &key)
                        .await
                        .is_ok(),
                    Err(_) => false,
                };
                checked.store(ok, Ordering::Release);
                tokio::time::sleep(Duration::from_secs(5)).await;
            }
        });
        watches.insert(
            base.clone(),
            NetworkWatch {
                profile: profile.clone(),
                ready,
                task,
            },
        );
    }
}

fn worker(h: SERVICE_STATUS_HANDLE) -> Result<()> {
    let runtime = paths()?.0.join("core");
    Engine::preflight(&runtime)?;
    report(h, SERVICE_START_PENDING, 0);
    let initial = access_store(|| {
        let key = store(true)?;
        let _ = key.delete_value("Applied");
        let raw = read_blob(&key)?;
        let profiles = decrypt(raw.clone())?;
        Ok((key, raw, profiles))
    })?;
    let Some((key, mut prior, mut desired)) = initial else {
        report(h, SERVICE_STOP_PENDING, 0);
        return Ok(());
    };
    let mut engines = BTreeMap::<String, Engine>::new();
    let executor = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
        .map_err(|_| FAILED)?;
    let service = Arc::new(super::Service::default());
    let mut watches = BTreeMap::new();
    let mut revision_start = Instant::now();
    monitor(&executor, &service, &desired, &mut watches);
    let mut health = Health::default();
    let mut previous = None;
    report(h, SERVICE_RUNNING, 0);
    configure_recovery(&key)?;
    let name = hostname();
    while !QUIT.load(Ordering::Acquire) {
        let Some(update) = access_store(|| {
            let raw = read_blob(&key)?;
            if raw == prior {
                return Ok(None);
            }
            let replacement = decrypt(raw.clone())?;
            Ok(Some((raw, replacement)))
        })?
        else {
            break;
        };
        if let Some((raw, replacement)) = update {
            health
                .retry_after
                .retain(|base, _| replacement.get(base) == desired.get(base));
            desired = replacement;
            prior = raw;
            engines.retain(|base, _| desired.contains_key(base));
            monitor(&executor, &service, &desired, &mut watches);
            revision_start = Instant::now();
            previous = None;
        }
        let mut pending = 0u16;
        let failed = health.poll(Instant::now(), &desired, |base, p| {
            if watches.get(base).is_some_and(|watch| {
                !watch.ready.load(Ordering::Acquire) || watch.task.is_finished()
            }) {
                // Do not relaunch an unchecked profile after reboot. Existing
                // jobs remain alive while their own hub is unavailable.
                pending |= 1 << desired.keys().take_while(|s| s.as_str() < base).count();
                return Ok(());
            }
            p.ensure(
                engines.entry(base.to_owned()).or_default(),
                &runtime,
                &name,
                base,
            )
        });
        let failed = failed | pending;
        if previous != Some(failed)
            && (pending == 0 || revision_start.elapsed() >= Duration::from_secs(10))
        {
            let value = applied(&receipt(&prior, std::process::id()), failed);
            if access_store(|| key.set_value("Applied", &value).map_err(|_| STORE.into()))?
                .is_none()
            {
                break;
            }
            previous = Some(failed);
        }
        thread::sleep(POLL);
    }
    report(h, SERVICE_STOP_PENDING, 0);
    let _ = key.delete_value("Applied");
    drop(engines);
    Ok(())
}
unsafe extern "system" fn service_main(_: u32, _: *mut *mut u16) {
    let h = RegisterServiceCtrlHandlerW(wide(NAME).as_ptr(), Some(control));
    if h.is_null() {
        return;
    }
    let result = std::panic::catch_unwind(|| worker(h));
    // A normal stop or shutdown must never enqueue an SCM recovery action,
    // including when a registry operation failed at the same time.
    let clean = QUIT.load(Ordering::Acquire) || matches!(result, Ok(Ok(())));
    report(h, SERVICE_STOPPED, if clean { 0 } else { 1064 });
}
pub(crate) fn dispatch() -> bool {
    let mut name = wide(NAME);
    let table = [
        SERVICE_TABLE_ENTRYW {
            lpServiceName: name.as_mut_ptr(),
            lpServiceProc: Some(service_main),
        },
        SERVICE_TABLE_ENTRYW::default(),
    ];
    unsafe { StartServiceCtrlDispatcherW(table.as_ptr()) != 0 }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn scm_failure_schedule_is_finite_and_contains_no_commands() {
        assert_eq!(
            RECOVERY.map(|action| action.Type),
            [
                SC_ACTION_RESTART,
                SC_ACTION_RESTART,
                SC_ACTION_RESTART,
                SC_ACTION_NONE
            ]
        );
        assert_eq!(RECOVERY.map(|action| action.Delay), [2000, 10000, 30000, 0]);
    }

    #[test]
    fn only_ready_origins_acknowledge_exact_revisions() {
        let rev = receipt(b"ciphertext", 17);
        let partial = applied(&rev, 2);
        assert_eq!(failures(&partial, &rev, 2), Some(2));
        assert_eq!(failures(&partial, &rev, 1), None);
        assert_eq!(failures(&partial, &receipt(b"ciphertext", 18), 2), None);
        assert_eq!(failures(&partial, &receipt(b"next", 17), 2), None);
        assert_eq!(failures(&format!("{rev}:failed:0000"), &rev, 2), None);
        assert_eq!(failures(&format!("{rev}:failed:1"), &rev, 2), None);
        assert_eq!(
            failures(&format!("{rev}:failed:ffff"), &rev, MAX_SERVERS),
            None
        );
        assert_eq!(applied(&rev, 0), rev);
        assert_eq!(failures(&rev, &rev, 0), Some(0));
        assert!(WaitFor::Profile(0).accepts(2));
        assert!(!WaitFor::Profile(1).accepts(2));
        assert!(!WaitFor::All.accepts(2));
        assert!(WaitFor::Retired.accepts(2));
        assert!(WaitFor::All.accepts(0));
    }

    #[test]
    fn one_failed_launch_does_not_slow_another_or_block_retirement() {
        let mut profiles = pair();
        let mut health = Health::default();
        let now = Instant::now();
        let mut success = 0;
        let mut failure = 0;
        let first = profiles.first_key_value().unwrap().0.clone();
        for round in 0..12 {
            let failed = health.poll(now + POLL * round, &profiles, |base, _| {
                if base == first {
                    failure += 1;
                    Err("core_start".into())
                } else {
                    success += 1;
                    Ok(())
                }
            });
            assert_eq!(failed, 1);
            assert!(WaitFor::Profile(1).accepts(failed));
        }
        assert_eq!((failure, success), (1, 12));
        assert_eq!(health.poll(now + POLL * 12, &profiles, |_, _| Ok(())), 0);
        assert!(health.retry_after.is_empty());
        profiles.remove(&first);
        assert_eq!(
            health.poll(now + POLL * 13, &profiles, |_, _| Err(FAILED.into())),
            1
        );
        profiles.clear();
        assert_eq!(health.poll(now + POLL * 14, &profiles, |_, _| panic!()), 0);
    }

    #[test]
    fn boot_and_runtime_retry_only_store_errors_and_obey_stop() {
        let mut reads = 0;
        let mut elapsed = Duration::ZERO;
        let loaded = retry_store(
            || {
                reads += 1;
                if reads < 3 {
                    Err(STORE.into())
                } else {
                    Ok(7)
                }
            },
            || false,
            |delay| elapsed += delay,
        );
        assert_eq!(loaded, Ok(Some(7)));
        assert_eq!(elapsed, POLL * 6);
        let failure = || Err::<(), _>(STORE.to_owned());
        elapsed = Duration::ZERO;
        assert_eq!(
            retry_store(failure, || false, |d| elapsed += d),
            Err(STORE.to_owned())
        );
        assert_eq!(elapsed, POLL * 30);
        assert!(elapsed < Duration::from_secs(20));
        let quitting = std::cell::Cell::new(false);
        assert_eq!(
            retry_store(failure, || quitting.get(), |_| quitting.set(true)),
            Ok(None)
        );
        assert_eq!(
            retry_store::<()>(|| Err(FOREIGN.into()), || false, |_| panic!()),
            Err(FOREIGN.into())
        );
    }
    #[test]
    fn service_rejects_untrusted_oroversized_profiles() {
        let id = "a3be2180-5490-4d12-83bc-01995e8b81c2";
        let mut p = Profiles::new();
        let profile = Profile {
            guard: None,
            pin: None,
            id: id.into(),
            endpoint: format!("wss://config.example.test/{}", "a".repeat(30)),
            lease: "a".repeat(32),
        };
        p.insert("https://example.test".into(), profile.clone());
        assert!(valid(&p));
        p.get_mut("https://example.test").unwrap().endpoint = "ws://127.0.0.1:9/test".into();
        assert!(!valid(&p));
        p.clear();
        for n in 0..=MAX_SERVERS {
            p.insert(
                format!("https://s{n}.example.test"),
                Profile {
                    lease: format!("{n:032x}"),
                    ..profile.clone()
                },
            );
        }
        assert!(!valid(&p));
        assert!(!serde_json::to_string(&p).unwrap().contains("token"));
    }
    #[test]
    fn pinned_jobs_bind_to_one_origin_and_one_leaf() {
        let base = "https://192.0.2.22:3030";
        let original = Profile {
            guard: None,
            id: "a3be2180-5490-4d12-83bc-01995e8b81c2".into(),
            endpoint: format!("wss://192.0.2.22:3030/{}", "a".repeat(30)),
            lease: "a".repeat(32),
            pin: Some("c".repeat(64)),
        };
        let revision = serde_json::to_vec(&original).unwrap();
        let restored: Profile = serde_json::from_slice(&revision).unwrap();
        assert!(restored == original);
        assert!(restored.valid_endpoint(base));
        assert!(!restored.valid_endpoint("https://192.0.2.22:3040"));
        let mut next = Profile {
            lease: "b".repeat(32),
            ..original.clone()
        };
        for changed in [None, Some("d".repeat(64))] {
            next.pin = changed;
            next.reuse_service_lease(Some(&original));
            assert_ne!(next.lease, original.lease);
        }
        next.pin = Some("bad".into());
        assert!(!next.valid_endpoint(base));
        // The previous revision had no pin field. Preserve that wire shape.
        next.pin = None;
        let legacy = serde_json::to_string(&next).unwrap();
        assert!(!legacy.contains("pin"));
        assert!(serde_json::from_str::<Profile>(&legacy)
            .unwrap()
            .pin
            .is_none());
    }

    #[test]
    fn only_the_same_registration_reuses_a_job() {
        let original = Profile {
            guard: None,
            pin: None,
            id: "a3be2180-5490-4d12-83bc-01995e8b81c2".into(),
            endpoint: format!("wss://config.example.test/{}", "a".repeat(30)),
            lease: "a".repeat(32),
        };
        let mut next = Profile {
            lease: "b".repeat(32),
            ..original.clone()
        };
        next.endpoint.push('1');
        next.reuse_service_lease(Some(&original));
        assert_ne!(next.lease, original.lease);
        next.endpoint.pop();
        next.reuse_service_lease(Some(&original));
        assert_eq!(next.lease, original.lease);
        let mut map = Profiles::from([("https://example.test".to_owned(), original)]);
        assert!(valid(&map));
        map.insert("https://s.example.test".into(), next);
        assert!(!valid(&map));
        for invalid in ["", "..", "Global\\fake", &"g".repeat(32), &"1".repeat(33)] {
            assert!(!valid_lease(invalid));
        }
    }
    #[test]
    fn receipt_requires_current_revision_and_process() {
        assert_ne!(receipt(b"a", 1), receipt(b"b", 1));
        assert_ne!(receipt(b"a", 1), receipt(b"a", 2));
    }

    fn pair() -> Profiles {
        ["a", "b"]
            .into_iter()
            .map(|s| {
                (
                    format!("https://{s}.example.test"),
                    Profile {
                        guard: None,
                        pin: None,
                        id: "a3be2180-5490-4d12-83bc-01995e8b81c2".into(),
                        endpoint: format!("wss://config.example.test/{}", s.repeat(30)),
                        lease: s.repeat(32),
                    },
                )
            })
            .collect()
    }

    #[test]
    fn running_service_needs_every_job_even_before_acknowledgement() {
        let saved = pair();
        let mut desktop = saved.clone();
        assert!(check_handover(SERVICE_RUNNING, &saved, &desktop).is_ok());
        let base = "https://b.example.test";
        desktop.get_mut(base).unwrap().lease = "c".repeat(32);
        assert_eq!(
            check_handover(SERVICE_RUNNING, &saved, &desktop).unwrap_err(),
            PENDING
        );
        desktop.remove(base);
        for state in [SERVICE_START_PENDING, SERVICE_RUNNING, SERVICE_STOP_PENDING] {
            assert_eq!(
                check_handover(state, &saved, &desktop).unwrap_err(),
                PENDING
            );
        }
        assert!(check_handover(SERVICE_STOPPED, &saved, &desktop).is_ok());
        assert!(check_handover(SERVICE_RUNNING, &Profiles::new(), &desktop).is_ok());
    }

    #[test]
    fn failed_profile_changes_restore_every_previous_job() {
        let next = pair();
        for replacement in [false, true] {
            let mut previous = next.clone();
            let base = "https://a.example.test";
            if replacement {
                previous.get_mut(base).unwrap().lease = "c".repeat(32);
            } else {
                previous.remove(base);
            }
            for confirm in [Ok(()), Err(FAILED.to_owned())] {
                let mut written = Vec::new();
                let result = commit_profile(
                    &previous,
                    &next,
                    |entries| {
                        written.push(entries.clone());
                        Ok(vec![written.len() as u8])
                    },
                    |revision| {
                        assert_eq!(revision, &[1]);
                        confirm.clone()
                    },
                );
                assert_eq!(result, confirm);
                assert!(written[0] == next);
                if confirm.is_err() {
                    assert_eq!(written.len(), 2);
                    assert!(written[1] == previous);
                } else {
                    assert_eq!(written.len(), 1);
                }
            }
        }
    }
}
