// Compiled only into the x64 installer helper. This code takes no user paths,
// service names, command lines or download addresses.
static constexpr auto registration =
    LR"(SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\EasyTierOrbit)";
static constexpr auto service_key = LR"(SYSTEM\CurrentControlSet\Services\EasyTierOrbit\Orbit)";
static constexpr auto service_name = L"EasyTierOrbit";

struct Key {
    HKEY h=nullptr;
    ~Key() { if(h) RegCloseKey(h); }

    bool open(const wchar_t* path, REGSAM flags=KEY_READ) {
        return RegOpenKeyExW(HKEY_LOCAL_MACHINE,path,0,flags,&h)==ERROR_SUCCESS;
    }
    wstring get(const wchar_t* name) const {
        wchar_t text[512]={};
        DWORD n=sizeof(text);
        if (RegGetValueW(h,nullptr,name,RRF_RT_REG_SZ,nullptr,text,&n)!=ERROR_SUCCESS ||
            n!=sizeof(wchar_t)*(wcslen(text)+1)) return {};
        return text;
    }
    bool set_version() const {
        return RegSetValueExW(h,L"DisplayVersion",0,REG_SZ,
            reinterpret_cast<const BYTE*>(current_version),
            static_cast<DWORD>((wcslen(current_version)+1)*sizeof(wchar_t)))==ERROR_SUCCESS;
    }
    bool size(DWORD kib) const {
        return RegSetValueExW(h,L"EstimatedSize",0,REG_DWORD,
            reinterpret_cast<const BYTE*>(&kib),sizeof(kib))==ERROR_SUCCESS;
    }
};

static bool machine_webview() {
    // Do not rely on per-user registrations or execute a discovered runtime.
    Key key;
    if (!key.open(LR"(SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5})",
                  KEY_READ|KEY_WOW64_32KEY)) return false;
    const auto version=key.get(L"pv");
    unsigned major=0,minor=0,build=0,revision=0;
    if (version.empty() || version.size()>28 || version.find_first_not_of(L"0123456789.")!=wstring::npos ||
        swscanf_s(version.c_str(),L"%u.%u.%u.%u",&major,&minor,&build,&revision)!=4 ||
        major<110 || major>65535 || minor>65535 || build>65535 || revision>65535 ||
        std::to_wstring(major)+L"."+std::to_wstring(minor)+L"."+std::to_wstring(build)+L"."+
        std::to_wstring(revision)!=version) return false;
    PWSTR p=nullptr;
    if (FAILED(SHGetKnownFolderPath(FOLDERID_ProgramFilesX86,KF_FLAG_DEFAULT,nullptr,&p))) return false;
    wstring path=p;
    CoTaskMemFree(p);
    if (!ordinary(path,true)) return false;
    for (auto part:{L"Microsoft",L"EdgeWebView",L"Application",version.c_str()}) {
        path+=L"\\";
        path+=part;
        if (!ordinary(path,true)) return false;
    }
    path+=L"\\msedgewebview2.exe";
    DWORD kind=0;
    return ordinary(path,false) && GetBinaryTypeW(path.c_str(),&kind) && kind==SCS_64BIT_BINARY;
}

static bool clean_install() {
    // A partial/orphan registration must not turn into a new installation.
    for (auto name:{registration,LR"(SYSTEM\CurrentControlSet\Services\EasyTierOrbit)"}) {
        Key key;
        if (RegOpenKeyExW(HKEY_LOCAL_MACHINE,name,0,KEY_READ,&key.h)!=ERROR_FILE_NOT_FOUND)
            return false;
    }
    return true;
}

static bool workspace(const wstring& name) {
    return name.size()==69 && name.compare(0,5,L"work-")==0 &&
           name.find_first_not_of(L"0123456789abcdef",5)==wstring::npos;
}

// Enumerate only compiled directories. Do not follow or delete user-provided
// extras. Running cores may hold private scratch folders until SCM stops them.
template<size_t N,size_t M>
static bool known_tree(const wstring& root,const Record (&files)[N],
                       const wchar_t* const (&dirs)[M],bool allow_work) {
    std::set<wstring> directory_names(std::begin(dirs),std::end(dirs));
    std::set<wstring> file_names{L"Uninstall.exe"};
    for (const auto& item:files) file_names.insert(item.path);
    directory_names.insert(L"");
    for (const auto& dir:directory_names) {
        const auto prefix=dir.empty()?L"":dir+L"\\";
        const auto base=root+L"\\"+prefix;
        WIN32_FIND_DATAW e{};
        HANDLE search=FindFirstFileW((base+L"*").c_str(),&e);
        if (search==INVALID_HANDLE_VALUE) return false;
        bool valid=true;
        do {
            const wstring name=e.cFileName;
            if (name==L"." || name==L"..") continue;
            if (e.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) { valid=false; break; }
            const auto rel=prefix+name;
            if (e.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) {
                if (allow_work && dir.empty() && workspace(name)) continue;
                if (!directory_names.count(rel)) { valid=false; break; }
            } else if (!file_names.count(rel)) { valid=false; break; }
        } while (FindNextFileW(search,&e));
        valid=valid && GetLastError()==ERROR_NO_MORE_FILES;
        FindClose(search);
        if (!valid) return false;
    }
    return true;
}

static bool valid_old(const wstring& root,PSECURITY_DESCRIPTOR sd) {
    if (!secure_root(root,sd)) return false;
    for (const auto dir:old_dirs) if (!ordinary(root+L"\\"+dir,true)) return false;
    if (!ordinary(root+L"\\Uninstall.exe",false) || !known_tree(root,old_files,old_dirs,true)) return false;
    BCRYPT_ALG_HANDLE alg=nullptr;
    if (BCryptOpenAlgorithmProvider(&alg,BCRYPT_SHA256_ALGORITHM,nullptr,0)) return false;
    bool ok=std::all_of(std::begin(old_files),std::end(old_files),
        [&](const Record& r){return matches(root+L"\\"+r.path,r.digest,alg);});
    BCryptCloseAlgorithmProvider(alg,0);
    return ok;
}

// Match the service's full acknowledgement for the exact protected profile
// revision. The helper never decrypts a user profile or writes a service key.
static bool acknowledged(DWORD pid) {
    Key key;
    if (!key.open(service_key)) return false;
    std::vector<BYTE> blob(131072);
    DWORD n=static_cast<DWORD>(blob.size());
    if (RegGetValueW(key.h,nullptr,L"Profiles",RRF_RT_REG_BINARY,nullptr,
                     blob.data(),&n)!=ERROR_SUCCESS || n==0) return false;
    BCRYPT_ALG_HANDLE alg=nullptr;
    BYTE digest[32]={};
    if (BCryptOpenAlgorithmProvider(&alg,BCRYPT_SHA256_ALGORITHM,nullptr,0)) return false;
    const auto result=BCryptHash(alg,nullptr,0,blob.data(),n,digest,sizeof(digest));
    BCryptCloseAlgorithmProvider(alg,0);
    if (result) return false;
    static constexpr auto hex=L"0123456789abcdef";
    auto expected=std::to_wstring(pid)+L":";
    for (BYTE b:digest) {expected+=hex[b>>4];expected+=hex[b&15];}
    return key.get(L"Applied")==expected;
}

struct Service {
    SC_HANDLE mgr=nullptr, svc=nullptr;
    bool running=false;
    ~Service() {
        if (svc) CloseServiceHandle(svc);
        if (mgr) CloseServiceHandle(mgr);
    }
    bool status(SERVICE_STATUS_PROCESS& s) const {
        DWORD needed=0;
        return QueryServiceStatusEx(svc,SC_STATUS_PROCESS_INFO,reinterpret_cast<BYTE*>(&s),
                                    sizeof(s),&needed)!=FALSE;
    }
    bool open(const wstring& root) {
        mgr=OpenSCManagerW(nullptr,nullptr,SC_MANAGER_CONNECT);
        if (!mgr) return false;
        svc=OpenServiceW(mgr,service_name,SERVICE_QUERY_CONFIG|SERVICE_QUERY_STATUS|SERVICE_STOP|SERVICE_START);
        if (!svc) return GetLastError()==ERROR_SERVICE_DOES_NOT_EXIST;
        alignas(QUERY_SERVICE_CONFIGW) BYTE buffer[8192]={};
        DWORD needed=0;
        auto cfg=reinterpret_cast<QUERY_SERVICE_CONFIGW*>(buffer);
        SERVICE_STATUS_PROCESS state{};
        if (!QueryServiceConfigW(svc,cfg,sizeof(buffer),&needed) ||
            cfg->dwServiceType!=SERVICE_WIN32_OWN_PROCESS || cfg->dwStartType!=SERVICE_AUTO_START ||
            !cfg->lpServiceStartName || _wcsicmp(cfg->lpServiceStartName,L"LocalSystem") ||
            !cfg->lpBinaryPathName || cfg->lpBinaryPathName!=L"\""+root+L"\\easytier-orbit.exe\" --service" ||
            !status(state)) return false;
        running=state.dwCurrentState==SERVICE_RUNNING;
        return running || state.dwCurrentState==SERVICE_STOPPED;
    }
    bool stop() const {
        if (!running) return true;
        bool requested=false;
        for (int i=0;i<300;++i) {
            SERVICE_STATUS_PROCESS s{};
            if (!status(s)) return false;
            if (s.dwCurrentState==SERVICE_STOPPED) return true;
            if (!requested && s.dwCurrentState==SERVICE_RUNNING) {
                SERVICE_STATUS reply{};
                if (!ControlService(svc,SERVICE_CONTROL_STOP,&reply)) return false;
                requested=true;
            }
            Sleep(100);
        }
        return false;
    }
    bool resume() const {
        if (!running) return true;
        if (!StartServiceW(svc,0,nullptr) && GetLastError()!=ERROR_SERVICE_ALREADY_RUNNING) return false;
        for (int i=0;i<350;++i) {
            SERVICE_STATUS_PROCESS state{};
            if (!status(state) || state.dwCurrentState==SERVICE_STOPPED) return false;
            if (state.dwCurrentState==SERVICE_RUNNING && acknowledged(state.dwProcessId)) return true;
            Sleep(100);
        }
        return false;
    }
};

static bool rename_dir(const wstring& from,const wstring& to) {
    for (int i=0;i<50;++i) {
        if (MoveFileW(from.c_str(),to.c_str())) return true;
        auto e=GetLastError();
        if (e!=ERROR_SHARING_VIOLATION && e!=ERROR_ACCESS_DENIED) return false;
        Sleep(100);
    }
    return false;
}

static void retire(const wstring& backup,PSECURITY_DESCRIPTOR sd) {
    // Never run the old uninstaller. Only retire approved old files. Any
    // unrecognised data or locked files are retained in the protected backup.
    if (!secure_root(backup,sd)) return;
    const auto prefix=backup+L"\\";
    for (auto dir:old_dirs) if (!ordinary(prefix+dir,true)) return;
    for (auto& entry:old_files) {
        auto file=prefix+entry.path;
        if (ordinary(file,false)) DeleteFileW(file.c_str());
    }
    if (ordinary(prefix+L"Uninstall.exe",false)) DeleteFileW((prefix+L"Uninstall.exe").c_str());
    for (auto it=std::rbegin(old_dirs);it!=std::rend(old_dirs);++it)
        RemoveDirectoryW((prefix+*it).c_str());
    RemoveDirectoryW(backup.c_str());
}

// Keep the checked old tree intact until both the service and registration
// commit. Rollback never runs an old uninstaller or invokes a user command.
static int upgrade(const wstring& dest,const wstring& staging,const wstring& backup,
                   PSECURITY_DESCRIPTOR sd) {
    if (!missing(backup)) return 71;
    Key key;
    DWORD size=0,n=sizeof(size);
    if (!key.open(registration,KEY_READ|KEY_SET_VALUE) ||
        key.get(L"DisplayVersion")!=L"0.7.3" || key.get(L"InstallLocation")!=dest ||
        key.get(L"DisplayName")!=L"EasyTier Orbit" ||
        key.get(L"UninstallString")!=L"\""+dest+L"\\Uninstall.exe\"" ||
        RegGetValueW(key.h,nullptr,L"EstimatedSize",RRF_RT_REG_DWORD,nullptr,&size,&n)!=ERROR_SUCCESS)
        return 72;
    if (!valid_old(dest,sd)) return 73;
    Service service;
    if (!service.open(dest)) return 74;
    if (!service.stop()) return 75;
    if (!rename_dir(dest,backup)) return service.resume()?76:79;
    if (!rename_dir(staging,dest)) {
        return rename_dir(backup,dest) && service.resume()?76:79;
    }
    int error=77;
    if (service.resume()) {
        if (key.size(installed_kib) && key.set_version()) {
            retire(backup,sd);
            return 0;
        }
        error=78;
    }
    if (!service.stop() || !rename_dir(dest,staging) || !rename_dir(backup,dest)) return 79;
    const bool restored=service.resume();
    return key.size(size) && restored?error:79;
}
