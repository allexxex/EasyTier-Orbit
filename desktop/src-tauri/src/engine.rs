//! One job per config-managed EasyTier process. During a mode switch the
//! desktop and service briefly hold the same job. A PID alone never identifies a core.
mod bridge;
pub(crate) use bridge::{run_ip_gateway, valid_pinned_config};
use sha2::{Digest, Sha256};
use std::{
    ffi::{OsStr, OsString},
    fs::{self, File},
    io,
    mem::size_of,
    net::{Ipv4Addr, TcpListener},
    os::windows::{
        ffi::{OsStrExt, OsStringExt},
        fs::{MetadataExt, OpenOptionsExt},
        io::{AsRawHandle, AsRawSocket, FromRawHandle, OwnedHandle},
    },
    path::{Path, PathBuf},
    ptr::{null, null_mut},
    sync::atomic::{AtomicU64, Ordering},
    time::{Instant, SystemTime, UNIX_EPOCH},
};
use windows_sys::Win32::{
    Foundation::{
        GetLastError, LocalFree, ERROR_ALREADY_EXISTS, ERROR_FILE_NOT_FOUND, HANDLE, WAIT_TIMEOUT,
    },
    Security::{
        Authorization::{
            ConvertStringSecurityDescriptorToSecurityDescriptorW, GetSecurityInfo, SE_KERNEL_OBJECT,
        },
        IsWellKnownSid, WinBuiltinAdministratorsSid, WinLocalSystemSid, OWNER_SECURITY_INFORMATION,
        SECURITY_ATTRIBUTES,
    },
    Storage::FileSystem::{
        CreateDirectoryW, FILE_ATTRIBUTE_REPARSE_POINT, FILE_FLAG_BACKUP_SEMANTICS,
        FILE_FLAG_OPEN_REPARSE_POINT, FILE_SHARE_READ, FILE_SHARE_WRITE, READ_CONTROL,
    },
    System::{
        JobObjects::{
            CreateJobObjectW, IsProcessInJob, JobObjectBasicProcessIdList,
            JobObjectExtendedLimitInformation, OpenJobObjectW, QueryInformationJobObject,
            SetInformationJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
        },
        Threading::{
            CreateProcessW, DeleteProcThreadAttributeList, GetExitCodeProcess,
            InitializeProcThreadAttributeList, OpenProcess, QueryFullProcessImageNameW,
            UpdateProcThreadAttribute, WaitForSingleObject, CREATE_NO_WINDOW,
            CREATE_UNICODE_ENVIRONMENT, EXTENDED_STARTUPINFO_PRESENT, PROCESS_INFORMATION,
            PROCESS_QUERY_LIMITED_INFORMATION, PROCESS_SYNCHRONIZE,
            PROC_THREAD_ATTRIBUTE_HANDLE_LIST, PROC_THREAD_ATTRIBUTE_JOB_LIST, STARTUPINFOEXW,
        },
    },
};

const START: &str = "core_start";
const INTEGRITY: &str = "core_integrity";
const CORE: &str = "easytier-core.exe";
// Upstream 2.7.2 Windows x86_64, verified against the official v2.7.2 release archive.
pub(super) const PINNED: [(&str, &str); 3] = [
    (
        CORE,
        "e0b4c1fdb1041e179235451ad6433d691e4b2978e87e8c762db48cb7baa747a9",
    ),
    (
        "Packet.dll",
        "c7c03a87eac7243ccbe331554624b18803010b740e311fc8cfddb573096eacac",
    ),
    (
        "wintun.dll",
        "e5da8447dc2c320edc0fc52fa01885c103de8c118481f683643cacc3220dafce",
    ),
];

#[derive(Default)]
pub struct Engine {
    active: Option<Session>,
}

struct Session {
    build: String,
    started: Instant,
    identity: [u8; 32],
    lease: String,
    process: Option<OwnedHandle>,
    gateway: Option<OwnedHandle>,
    job: Option<OwnedHandle>,
    _pinned: Vec<File>,
    _workspace: Workspace,
}

impl Drop for Session {
    fn drop(&mut self) {
        drop(self.job.take());
        if let Some(process) = &self.process {
            // SAFETY: our process handle remains live throughout this bounded wait.
            // A named job may still be held by its new owner. Bound the
            // total delay for twelve simultaneous registrations.
            let timeout = if self.lease.is_empty() { 3000 } else { 250 };
            unsafe { WaitForSingleObject(process.as_raw_handle(), timeout) };
        }
    }
}

fn alive(process: &OwnedHandle) -> bool {
    unsafe { WaitForSingleObject(process.as_raw_handle(), 0) == WAIT_TIMEOUT }
}

// Tauri canonicalizes the desktop resource directory (verbatim DOS path).
// QueryFullProcessImageNameW normally returns the ordinary DOS spelling.
// Resolve both while verify() pins the installed image and its directory.
fn same_image(actual: &Path, expected: &Path) -> bool {
    match (actual.canonicalize(), expected.canonicalize()) {
        (Ok(a), Ok(b)) => a == b,
        _ => false,
    }
}

/// Only inspect members of the authenticated job during a transfer. The
/// original core can have helper processes while it configures a room.
/// Pin a read-only handle to the exact core and use that handle thereafter.
fn attached_core(job: &OwnedHandle, expected: &Path) -> Option<OwnedHandle> {
    #[repr(C)]
    struct Members {
        assigned: u32,
        count: u32,
        ids: [usize; 64],
    }
    let mut members = Members {
        assigned: 0,
        count: 0,
        ids: [0; 64],
    };
    // SAFETY: a bounded, aligned JOBOBJECT_BASIC_PROCESS_ID_LIST. Reject
    // truncation and never act on an ID outside this job.
    if unsafe {
        QueryInformationJobObject(
            job.as_raw_handle(),
            JobObjectBasicProcessIdList,
            (&mut members as *mut Members).cast(),
            size_of::<Members>() as u32,
            null_mut(),
        )
    } == 0
        || members.assigned != members.count
    {
        return None;
    }
    let mut core = None;
    for &id in members.ids.get(..members.count as usize)? {
        // SAFETY: borrow only for membership, image and exit checks.
        let raw = unsafe {
            OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_SYNCHRONIZE,
                0,
                u32::try_from(id).ok()?,
            )
        };
        if raw.is_null() {
            continue;
        }
        let process = unsafe { OwnedHandle::from_raw_handle(raw) };
        let mut belongs = 0;
        let mut path = [0u16; 1024];
        let mut len = path.len() as u32;
        if unsafe { IsProcessInJob(raw, job.as_raw_handle(), &mut belongs) } == 0
            || belongs == 0
            || unsafe { QueryFullProcessImageNameW(raw, 0, path.as_mut_ptr(), &mut len) } == 0
            || !same_image(
                Path::new(&OsString::from_wide(&path[..len as usize])),
                expected,
            )
            || !alive(&process)
        {
            continue;
        }
        if core.replace(process).is_some() {
            return None;
        }
    }
    core
}

impl Engine {
    /// Fail before sending any registration request. Verify again and keep
    /// the files locked when actually launching the child process.
    pub(super) fn preflight(runtime: &Path) -> Result<(), String> {
        crate::versions::resolve(runtime).map(drop)
    }

    pub fn stop(&mut self) {
        self.active = None;
    }

    /// The receiving side already holds the job. Do not wait for the
    /// still-running child or delete its current working directory.
    pub fn release(&mut self) {
        if let Some(mut session) = self.active.take() {
            session.process = None;
            session._workspace.0.clear();
        }
    }

    #[cfg(test)]
    pub fn ensure(
        &mut self,
        runtime: &Path,
        device_id: &str,
        hostname: &str,
        config_server: &str,
        lease: &str,
    ) -> Result<(), String> {
        self.ensure_config(runtime, device_id, hostname, config_server, lease, None)
    }

    pub(super) fn ensure_config(
        &mut self,
        runtime: &Path,
        device_id: &str,
        hostname: &str,
        config_server: &str,
        lease: &str,
        pin: Option<&str>,
    ) -> Result<(), String> {
        // Do not report a successfully spawned core when Windows cannot create its TUN.
        #[cfg(not(test))]
        if crate::inspection::elevated() != Some(true) {
            self.stop();
            return Err("core_admin_required".into());
        }
        let mut identity = fingerprint(device_id, hostname, config_server)?;
        if let Some(pin) = pin {
            identity = Sha256::new()
                .chain_update(identity)
                .chain_update(pin)
                .finalize()
                .into();
        }
        if let Some(session) = &self.active {
            if session.identity == identity
                && session.lease == lease
                && session.process.as_ref().is_some_and(alive)
                && session.gateway.as_ref().is_none_or(alive)
            {
                return Ok(());
            }
        }
        let crashed = self
            .active
            .as_ref()
            .filter(|s| {
                s.identity == identity
                    && s.lease == lease
                    && s.started.elapsed().as_secs() < 30
                    && s.process.as_ref().is_some_and(|h| !alive(h))
            })
            .map(|s| s.build.clone());
        self.stop();
        let image = crashed
            .as_deref()
            .and_then(|id| crate::versions::failed(runtime, id).ok())
            .map(Ok)
            .unwrap_or_else(|| crate::versions::resolve(runtime))
            .map_err(|_| INTEGRITY)?;
        let id = image.id.clone();
        let launch = |this: &mut Self, image| {
            this.launch(
                image,
                identity,
                device_id,
                hostname,
                (config_server, pin),
                lease,
            )
        };
        match launch(self, image) {
            Err(e) if e == START && lease.is_empty() => {
                let Ok(previous) = crate::versions::failed(runtime, &id) else {
                    return Err(e);
                };
                launch(self, previous)
            }
            result => result,
        }
    }

    fn launch(
        &mut self,
        image: crate::versions::Image,
        identity: [u8; 32],
        device_id: &str,
        hostname: &str,
        (config_server, pin): (&str, Option<&str>),
        lease: &str,
    ) -> Result<(), String> {
        let runtime = &image.path;
        let (job, existing) = job_handle(lease).map_err(|_| START)?;
        let workspace = Workspace::open(runtime, lease, existing).map_err(|_| START)?;
        let mut session = Session {
            build: image.id,
            started: Instant::now(),
            identity,
            lease: lease.to_owned(),
            process: None,
            gateway: None,
            job: Some(job),
            _pinned: image.locks,
            _workspace: workspace,
        };
        let job = session.job.as_ref().ok_or(START)?;
        if existing {
            session.process = Some(attached_core(job, &runtime.join(CORE)).ok_or(START)?);
            if pin.is_some() {
                let exe = std::env::current_exe().map_err(|_| START)?;
                session.gateway = Some(attached_core(job, &exe).ok_or(START)?);
            }
            self.active = Some(session);
            return Ok(());
        }
        let workspace = &session._workspace;
        // Both processes and the exclusively bound socket belong to this job,
        // so an SCM handover cannot strand a live core without its gateway.
        let listener;
        let local;
        let (config_server, socket) = if let Some(pin) = pin {
            listener = bridge::listener().map_err(|_| bridge::ERROR)?;
            local = bridge::local_url(&listener, config_server)?;
            session.gateway = Some(bridge::launch(
                &listener,
                config_server,
                pin,
                &workspace.0,
                job,
            )?);
            (local.as_str(), Some(&listener))
        } else {
            (config_server, None)
        };
        let mut environment = child_environment(device_id, hostname, config_server, &workspace.0)?;
        let launched = spawn(
            &runtime.join(CORE),
            &workspace.0,
            &mut environment,
            job,
            Process::Core,
            socket,
        );
        environment.fill(0);
        let process = launched.map_err(|_| START)?;
        // Catch immediate loader/argument failures. Network readiness comes
        // from the backend and is deliberately not inferred from this check.
        // SAFETY: the session owns the newly created process handle.
        if unsafe { WaitForSingleObject(process.as_raw_handle(), 100) } != WAIT_TIMEOUT {
            return Err(START.into());
        }
        if session.gateway.as_ref().is_some_and(|h| !alive(h)) {
            return Err(bridge::ERROR.into());
        }
        session.process = Some(process);
        self.active = Some(session);
        Ok(())
    }
}

fn fingerprint(id: &str, name: &str, config: &str) -> Result<[u8; 32], String> {
    let mut hash = Sha256::new();
    for value in [id, name, config] {
        if value.is_empty() || value.contains('\0') {
            return Err(START.into());
        }
        hash.update(value.as_bytes());
        hash.update([0]);
    }
    Ok(hash.finalize().into())
}

pub(crate) fn verify_pins(runtime: &Path, pins: &[(&str, &str)]) -> io::Result<Vec<File>> {
    if !runtime.is_absolute() {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let directory = File::options()
        .read(true)
        .share_mode(FILE_SHARE_READ | FILE_SHARE_WRITE)
        .custom_flags(FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT)
        .open(runtime)?;
    let meta = directory.metadata()?;
    if !meta.is_dir() || meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
        return Err(io::ErrorKind::InvalidData.into());
    }
    // Retain the opened handles so the verified files cannot be swapped
    // between hashing, process creation and a later DLL load.
    let mut locks = vec![directory];
    for &(name, expected) in pins {
        locks.push(verified_file(&runtime.join(name), expected)?);
    }
    Ok(locks)
}

/// Return the same locked handle that was hashed. The cursor is at EOF.
pub(super) fn verified_file(path: &Path, expected: &str) -> io::Result<File> {
    let mut file = File::options()
        .read(true)
        .share_mode(FILE_SHARE_READ)
        .custom_flags(FILE_FLAG_OPEN_REPARSE_POINT)
        .open(path)?;
    let meta = file.metadata()?;
    if !meta.is_file()
        || meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0
        || meta.len() > 64 * 1024 * 1024
    {
        return Err(io::ErrorKind::InvalidData.into());
    }
    let mut sum = Sha256::new();
    io::copy(&mut file, &mut sum)?;
    if format!("{:x}", sum.finalize()) != expected {
        return Err(io::ErrorKind::InvalidData.into());
    }
    Ok(file)
}

struct Workspace(PathBuf);

impl Workspace {
    fn open(runtime: &Path, lease: &str, existing: bool) -> io::Result<Self> {
        if lease.is_empty() {
            return Self::create();
        }
        // The installer protects the parent against user writes. Keep the
        // same private scratch path across sessions, including after reboot.
        let dir = runtime
            .parent()
            .ok_or(io::ErrorKind::InvalidInput)?
            .join(format!("work-{:x}", Sha256::digest(lease.as_bytes())));
        if !existing {
            let security = PrivateSecurity::new("O:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)")?;
            if unsafe { CreateDirectoryW(wide(dir.as_os_str()).as_ptr(), &security.0) } == 0
                && unsafe { GetLastError() } != ERROR_ALREADY_EXISTS
            {
                return Err(io::Error::last_os_error());
            }
        }
        let m = fs::symlink_metadata(&dir)?;
        if !m.is_dir() || m.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
            return Err(io::ErrorKind::InvalidData.into());
        }
        Ok(Self(dir))
    }

    fn create() -> io::Result<Self> {
        // Different origins can launch at the same clock tick. A machine ID
        // comes from the server and need not be globally unique either.
        static NEXT: AtomicU64 = AtomicU64::new(0);
        let sequence = NEXT.fetch_add(1, Ordering::Relaxed);
        let nonce = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos();
        let name = format!("EtOrbit-{}-{nonce:x}-{sequence:x}", std::process::id());
        let dir = std::env::temp_dir().join(name);
        fs::create_dir(&dir)?;
        Ok(Self(dir))
    }
}

impl Drop for Workspace {
    fn drop(&mut self) {
        // Never walk or recursively delete a directory supplied by a process.
        if !self.0.as_os_str().is_empty() {
            let _ = fs::remove_dir(&self.0);
        }
    }
}

fn child_environment(
    id: &str,
    name: &str,
    config: &str,
    workspace: &Path,
) -> Result<Vec<u16>, String> {
    let windows = std::env::var_os("SystemRoot").ok_or(START)?;
    let scratch = workspace.as_os_str();
    let mut block = Vec::new();
    // CreateProcessW expects a sorted sequence of name=value\0 and an extra
    // terminator. Construct a fresh block, never pass through proxy or ET_*.
    for (key, value) in [
        ("ET_CONFIG_SERVER", OsStr::new(config)),
        ("ET_HOSTNAME", OsStr::new(name)),
        ("ET_MACHINE_ID", OsStr::new(id)),
        ("LOCALAPPDATA", scratch),
        ("SystemRoot", windows.as_os_str()),
        ("TEMP", scratch),
        ("TMP", scratch),
        ("USERPROFILE", scratch),
        ("windir", windows.as_os_str()),
    ] {
        block.extend(key.encode_utf16());
        block.push(b'=' as u16);
        block.extend(value.encode_wide());
        block.push(0);
    }
    block.push(0);
    Ok(block)
}

fn wide(text: &OsStr) -> Vec<u16> {
    text.encode_wide().chain([0]).collect()
}

struct PrivateSecurity(SECURITY_ATTRIBUTES);
impl PrivateSecurity {
    fn new(sddl: &str) -> io::Result<Self> {
        let mut sd = null_mut();
        // SAFETY: Convert allocates a descriptor owned by this wrapper.
        if unsafe {
            ConvertStringSecurityDescriptorToSecurityDescriptorW(
                wide(OsStr::new(sddl)).as_ptr(),
                1,
                &mut sd,
                null_mut(),
            )
        } == 0
        {
            return Err(io::Error::last_os_error());
        }
        Ok(Self(SECURITY_ATTRIBUTES {
            nLength: size_of::<SECURITY_ATTRIBUTES>() as u32,
            lpSecurityDescriptor: sd,
            bInheritHandle: 0,
        }))
    }
}
impl Drop for PrivateSecurity {
    fn drop(&mut self) {
        unsafe { LocalFree(self.0.lpSecurityDescriptor) };
    }
}

fn trusted_job(job: &OwnedHandle) -> bool {
    let mut sd = null_mut();
    let mut owner = null_mut();
    let mut policy = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
    // SAFETY: owner is borrowed from sd only until LocalFree. Never change
    // the policy of an object another process created.
    unsafe {
        if GetSecurityInfo(
            job.as_raw_handle(),
            SE_KERNEL_OBJECT,
            OWNER_SECURITY_INFORMATION,
            &mut owner,
            null_mut(),
            null_mut(),
            null_mut(),
            &mut sd,
        ) != 0
        {
            return false;
        }
        let trusted = !owner.is_null()
            && (IsWellKnownSid(owner, WinBuiltinAdministratorsSid) != 0
                || IsWellKnownSid(owner, WinLocalSystemSid) != 0);
        LocalFree(sd);
        trusted
            && QueryInformationJobObject(
                job.as_raw_handle(),
                JobObjectExtendedLimitInformation,
                (&mut policy as *mut JOBOBJECT_EXTENDED_LIMIT_INFORMATION).cast(),
                size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
                null_mut(),
            ) != 0
            && policy.BasicLimitInformation.LimitFlags == JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    }
}

pub(super) fn valid_lease(s: &str) -> bool {
    s.len() == 32
        && s.bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
}

fn job_handle(lease: &str) -> io::Result<(OwnedHandle, bool)> {
    let security;
    let name;
    let handle = if lease.is_empty() {
        unsafe { CreateJobObjectW(null(), null()) }
    } else {
        if !cfg!(feature = "installed") || !valid_lease(lease) {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        name = wide(OsStr::new(&format!(r"Global\EasyTierOrbit-{lease}")));
        // Attaching to a job started in session zero needs neither write
        // access nor permission to assign processes. Request only query
        // and owner inspection, even when this process is the service.
        const JOB_OBJECT_QUERY: u32 = 0x0004;
        let existing = unsafe { OpenJobObjectW(READ_CONTROL | JOB_OBJECT_QUERY, 0, name.as_ptr()) };
        if !existing.is_null() {
            let job = unsafe { OwnedHandle::from_raw_handle(existing) };
            if !trusted_job(&job) {
                return Err(io::ErrorKind::PermissionDenied.into());
            }
            return Ok((job, true));
        }
        let error = unsafe { GetLastError() };
        if error != ERROR_FILE_NOT_FOUND {
            return Err(io::Error::from_raw_os_error(error as i32));
        }
        security = PrivateSecurity::new("O:BAD:P(A;;GA;;;SY)(A;;GA;;;BA)")?;
        unsafe { CreateJobObjectW(&security.0, name.as_ptr()) }
    };
    let error = unsafe { GetLastError() };
    if handle.is_null() {
        return Err(io::Error::from_raw_os_error(error as i32));
    }
    let job = unsafe { OwnedHandle::from_raw_handle(handle) };
    if !lease.is_empty() && error == ERROR_ALREADY_EXISTS {
        // Another owner won the race. Never modify its limits or add a child.
        return Err(io::ErrorKind::AlreadyExists.into());
    }
    let mut policy = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
    policy.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    // SAFETY: the information class matches the supplied struct and length.
    if unsafe {
        SetInformationJobObject(
            handle,
            JobObjectExtendedLimitInformation,
            (&policy as *const JOBOBJECT_EXTENDED_LIMIT_INFORMATION).cast(),
            size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
        )
    } == 0
    {
        return Err(io::Error::last_os_error());
    }
    Ok((job, false))
}

// Use the same kill-on-close Windows job as actual sessions. No server
// identity, application environment, inherited stdio or RPC listener.
pub(crate) fn probe_version(dir: &Path) -> Result<(), String> {
    let workspace = Workspace::create().map_err(|_| START)?;
    let (job, _) = job_handle("").map_err(|_| START)?;
    let windows = std::env::var_os("SystemRoot").ok_or(START)?;
    let mut environment = Vec::new();
    for (key, value) in [
        ("LOCALAPPDATA", workspace.0.as_os_str()),
        ("SystemRoot", windows.as_os_str()),
        ("TEMP", workspace.0.as_os_str()),
        ("TMP", workspace.0.as_os_str()),
        ("USERPROFILE", workspace.0.as_os_str()),
        ("windir", windows.as_os_str()),
    ] {
        environment.extend(key.encode_utf16());
        environment.push(b'=' as u16);
        environment.extend(value.encode_wide());
        environment.push(0);
    }
    environment.push(0);
    let process = spawn(
        &dir.join(CORE),
        &workspace.0,
        &mut environment,
        &job,
        Process::Version,
        None,
    )
    .map_err(|_| START)?;
    let mut code = 1;
    // The owned process and job stay live for the entire bounded probe.
    if unsafe { WaitForSingleObject(process.as_raw_handle(), 8000) } != 0
        || unsafe { GetExitCodeProcess(process.as_raw_handle(), &mut code) } == 0
        || code != 0
    {
        return Err(START.into());
    }
    Ok(())
}

enum Process {
    Core,
    Version,
    Gateway,
    #[cfg(test)]
    LoopbackTest,
}

fn spawn(
    exe: &Path,
    workspace: &Path,
    environment: &mut [u16],
    job: &OwnedHandle,
    kind: Process,
    socket: Option<&TcpListener>,
) -> io::Result<OwnedHandle> {
    // Session-zero cores have a system default DACL. A returning elevated
    // desktop only needs limited image queries and waits on the process.
    let access = if cfg!(feature = "installed")
        && std::env::args_os().nth(1).is_some_and(|a| a == "--service")
    {
        Some(PrivateSecurity::new(&format!(
            "D:P(A;;GA;;;SY)(A;;0x{:08x};;;BA)",
            PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_SYNCHRONIZE
        ))?)
    } else {
        None
    };
    let image = wide(exe.as_os_str());
    let cwd = wide(workspace.as_os_str());
    let rpc = if matches!(kind, Process::Core) {
        Some(TcpListener::bind((Ipv4Addr::LOCALHOST, 0))?)
    } else {
        None
    };
    let args = if let Some(rpc) = &rpc {
        format!(
            "{CORE} --rpc-portal {} --file-log-level off --console-log-level off",
            rpc.local_addr()?
        )
    } else if matches!(kind, Process::Gateway) {
        "easytier-orbit.exe --ip-gateway".to_string()
    } else {
        format!("{CORE} --version")
    };
    #[cfg(test)]
    let args = if matches!(kind, Process::LoopbackTest) {
        format!("{CORE} --no-tun --no-listener --rpc-portal 127.0.0.1:0 --disable-p2p --disable-ipv6 --disable-upnp --disable-udp-hole-punching --disable-tcp-hole-punching --stun-servers --stun-servers-v6 --file-log-level off --console-log-level off")
    } else {
        args
    };
    let mut line = wide(OsStr::new(&args));
    let mut startup = STARTUPINFOEXW::default();
    startup.StartupInfo.cb = size_of::<STARTUPINFOEXW>() as u32;
    let mut child = PROCESS_INFORMATION::default();
    let mut bytes = 0;
    let raw = job.as_raw_handle();
    let inherited = socket.map(|s| s.as_raw_socket() as HANDLE);
    let count = if inherited.is_some() { 2 } else { 1 };
    // SAFETY: the first call queries the buffer size. A pointer-aligned
    // backing allocation, job handle array and all UTF-16 buffers remain live
    // until CreateProcessW returns and the attribute list is destroyed.
    unsafe {
        InitializeProcThreadAttributeList(null_mut(), count, 0, &mut bytes);
        if bytes == 0 {
            return Err(io::Error::last_os_error());
        }
        let mut storage = vec![0usize; bytes.div_ceil(size_of::<usize>())];
        let list = storage.as_mut_ptr().cast();
        if InitializeProcThreadAttributeList(list, count, 0, &mut bytes) == 0 {
            return Err(io::Error::last_os_error());
        }
        startup.lpAttributeList = list;
        // Assign at process creation. A failure here must never fall back to
        // spawning an unmanaged process, even for an instant.
        let assigned = UpdateProcThreadAttribute(
            list,
            0,
            PROC_THREAD_ATTRIBUTE_JOB_LIST as usize,
            (&raw as *const HANDLE).cast(),
            size_of::<HANDLE>(),
            null_mut(),
            null(),
        );
        // Restrict inheritance to the single WS socket. Never let a child
        // keep the job itself alive, inherit another listener or see stdio.
        let restricted = inherited.as_ref().is_none_or(|handle| {
            UpdateProcThreadAttribute(
                list,
                0,
                PROC_THREAD_ATTRIBUTE_HANDLE_LIST as usize,
                (handle as *const HANDLE).cast(),
                size_of::<HANDLE>(),
                null_mut(),
                null(),
            ) != 0
        });
        let created = assigned != 0 && restricted && {
            drop(rpc);
            CreateProcessW(
                image.as_ptr(),
                line.as_mut_ptr(),
                access.as_ref().map_or(null(), |a| &a.0),
                null(),
                i32::from(inherited.is_some()),
                CREATE_NO_WINDOW | EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT,
                environment.as_ptr().cast(),
                cwd.as_ptr(),
                &startup.StartupInfo,
                &mut child,
            ) != 0
        };
        let failure = (!created).then(io::Error::last_os_error);
        DeleteProcThreadAttributeList(list);
        if let Some(error) = failure {
            return Err(error);
        }
        // CreateProcessW succeeded. We own both returned handles but need
        // only a process handle to observe liveness.
        drop(OwnedHandle::from_raw_handle(child.hThread));
        Ok(OwnedHandle::from_raw_handle(child.hProcess))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_bad_runtime_without_starting_a_process() {
        fn assert_send<T: Send>() {}
        assert_send::<Engine>();
        let mut engine = Engine::default();
        assert_eq!(
            engine.ensure(Path::new("missing"), "one", "two", "three", ""),
            Err(INTEGRITY.to_owned())
        );
        engine.stop();
        engine.stop();
    }

    #[test]
    fn desktop_and_service_paths_resolve_to_the_same_pinned_file() {
        let executable = std::env::current_exe().unwrap();
        let canonical = executable.canonicalize().unwrap();
        let full = canonical.to_str().unwrap();
        let dos = Path::new(full.strip_prefix(r"\\?\").unwrap_or(full));
        assert!(same_image(dos, &canonical));
        assert!(same_image(&canonical, dos));
        assert!(!same_image(dos.parent().unwrap(), &canonical));
        let absent = dos.with_extension("orbit-absent-for-test");
        assert!(!same_image(&absent, &absent));
    }

    #[test]
    fn identity_boundaries_and_nul_injection() {
        assert_ne!(fingerprint("ab", "c", "d"), fingerprint("a", "bc", "d"));
        assert_ne!(fingerprint("a", "b", "c"), fingerprint("a", "b", "d"));
        assert!(fingerprint("a", "b\0ET_PROXY=test", "c").is_err());
        assert!(fingerprint("a", "b", "").is_err());
    }

    #[test]
    fn private_child_environment() {
        let dir = Path::new(r"C:\Example\工作区");
        let env = child_environment("device", "测试主机", "test-value", dir).unwrap();
        assert!(env.ends_with(&[0, 0]));
        let decoded = String::from_utf16(&env).unwrap();
        let fields: Vec<_> = decoded.trim_end_matches('\0').split('\0').collect();
        assert_eq!(fields.len(), 9);
        assert_eq!(fields[0], "ET_CONFIG_SERVER=test-value");
        assert_eq!(fields[1], "ET_HOSTNAME=测试主机");
        assert_eq!(fields[2], "ET_MACHINE_ID=device");
        assert!(fields[3..].iter().all(|s| !s.starts_with("ET_")));
        assert!(fields.iter().any(|s| s == &r"TEMP=C:\Example\工作区"));
    }
}
