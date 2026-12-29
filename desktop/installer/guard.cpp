// Build-only source for the x64 helper embedded in both NSIS stages.
// Only the fixed, ACL-protected Program Files path may be changed.
// Files are compiled into this binary. No disk manifest or registry path is trusted.
#define NOMINMAX
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <aclapi.h>
#include <bcrypt.h>
#include <sddl.h>
#include <shlobj.h>
#include <string>
#include <vector>
#include <iterator>
#include <cwchar>
#include <set>
#include <algorithm>

struct Record { const wchar_t* path; const char* digest; };
#include "payload.inc"
using std::wstring;

static bool ordinary(const wstring& path, bool directory) {
    DWORD a = GetFileAttributesW(path.c_str());
    return a != INVALID_FILE_ATTRIBUTES && !(a & FILE_ATTRIBUTE_REPARSE_POINT) &&
           !!(a & FILE_ATTRIBUTE_DIRECTORY) == directory;
}

// Never inherit even an accidentally user-writable ACL. Give WebView2 app
// containers read/execute permission on the fixed runtime.
static constexpr auto policy =
    L"O:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;GRGX;;;BU)"
    L"(A;OICI;GRGX;;;S-1-15-2-1)(A;OICI;GRGX;;;S-1-15-2-2)";

static bool secure_root(const wstring& root, PSECURITY_DESCRIPTOR expected) {
    if (!ordinary(root, true)) return false;
    PACL acl=nullptr, goal=nullptr;
    PSECURITY_DESCRIPTOR actual=nullptr;
    PSID owner=nullptr;
    DWORD status=GetNamedSecurityInfoW(root.c_str(), SE_FILE_OBJECT,
        OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
        &owner, nullptr, &acl, nullptr, &actual);
    if (status != ERROR_SUCCESS) return false;
    BOOL present=FALSE, defaulted=FALSE;
    SECURITY_DESCRIPTOR_CONTROL flags=0;
    DWORD revision=0;
    bool good = owner && (IsWellKnownSid(owner, WinBuiltinAdministratorsSid) ||
                         IsWellKnownSid(owner, WinLocalSystemSid)) &&
        GetSecurityDescriptorControl(actual, &flags, &revision) && (flags & SE_DACL_PROTECTED) &&
        GetSecurityDescriptorDacl(expected, &present, &goal, &defaulted) &&
        present && goal && acl && goal->AceCount == acl->AceCount;
    GENERIC_MAPPING map{FILE_GENERIC_READ, FILE_GENERIC_WRITE, FILE_GENERIC_EXECUTE, FILE_ALL_ACCESS};
    for (DWORD i=0; good && i<acl->AceCount; ++i) {
        void *a=nullptr,*b=nullptr;
        good=GetAce(acl,i,&a) && GetAce(goal,i,&b);
        if (!good) break;
        auto rule=static_cast<ACCESS_ALLOWED_ACE*>(a);
        auto desired=static_cast<ACCESS_ALLOWED_ACE*>(b);
        DWORD mask=desired->Mask;
        MapGenericMask(&mask,&map);
        good=rule->Header.AceType==ACCESS_ALLOWED_ACE_TYPE &&
             rule->Header.AceFlags==desired->Header.AceFlags && rule->Mask==mask &&
             EqualSid(&rule->SidStart,&desired->SidStart);
    }
    LocalFree(actual);
    return good;
}

static bool matches(const wstring& path, const char* wanted, BCRYPT_ALG_HANDLE alg) {
    if (!ordinary(path,false)) return false;
    HANDLE file=CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_SEQUENTIAL_SCAN,nullptr);
    if (file==INVALID_HANDLE_VALUE) return false;
    BY_HANDLE_FILE_INFORMATION info{};
    BCRYPT_HASH_HANDLE h=nullptr;
    bool ok = GetFileInformationByHandle(file,&info) && info.nNumberOfLinks==1 &&
        !(info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) &&
        BCryptCreateHash(alg,&h,nullptr,0,nullptr,0,0)==0;
    BYTE data[65536], sum[32];
    DWORD n;
    while(ok) {
        ok=ReadFile(file,data,sizeof(data),&n,nullptr)!=0;
        if (!ok || !n) break;
        ok=BCryptHashData(h,data,n,0)==0;
    }
    ok=ok && BCryptFinishHash(h,sum,sizeof(sum),0)==0;
    static constexpr char hex[]="0123456789abcdef";
    for(size_t i=0;ok && i<std::size(sum);++i)
        ok=hex[sum[i]>>4]==wanted[2*i] && hex[sum[i]&15]==wanted[2*i+1];
    if (h) BCryptDestroyHash(h);
    CloseHandle(file);
    return ok;
}

static bool missing(const wstring& path) {
    if (GetFileAttributesW(path.c_str())!=INVALID_FILE_ATTRIBUTES) return false;
    const auto err=GetLastError();
    return err==ERROR_FILE_NOT_FOUND || err==ERROR_PATH_NOT_FOUND;
}

#include "upgrade.inc"

static int run(const wstring& cmd, const wstring& dest, PSECURITY_DESCRIPTOR sd) {
    PWSTR p=nullptr;
    if (FAILED(SHGetKnownFolderPath(FOLDERID_ProgramFilesX64, KF_FLAG_DEFAULT, nullptr,&p))) return 10;
    const wstring pf=p;
    CoTaskMemFree(p);
    if (!ordinary(pf,true) || dest!=pf+L"\\EasyTier Orbit" || pf.size()>60) return 11;
    const auto staging=dest+L"."+current_version+L".installing";
    const auto backup=dest+L".0.7.3.previous";
    if (cmd==L"reserve" || cmd==L"reserve_update") {
        if constexpr (lite) {
            if (!machine_webview()) return 70;
        }
        if (!missing(backup)) return 71;
        if (cmd==L"reserve_update") {
            if (!secure_root(dest,sd)) return 72;
        } else if (!missing(dest) || !clean_install()) return 12;
        SECURITY_ATTRIBUTES sa{sizeof(sa),sd,FALSE};
        if (!CreateDirectoryW(staging.c_str(),&sa)) return 12;
        if (!secure_root(staging,sd)) {
            RemoveDirectoryW(staging.c_str());
            return 13;
        }
        return 0;
    }
    const bool rollback=cmd==L"rollback";
    const bool publish=cmd==L"publish" || cmd==L"upgrade";
    const bool remove=cmd==L"remove";
    if (!rollback && !publish && !remove && cmd!=L"verify") return 14;
    const auto& root=publish||rollback?staging:dest;
    if (!secure_root(root,sd)) return 15;
    const auto prefix=root+L"\\";
    for(auto dir:directories) {
        const auto path=prefix+dir;
        if (!ordinary(path,true) && !(rollback && missing(path))) return 16;
    }
    const auto uninstaller=prefix+L"Uninstall.exe";
    if(!ordinary(uninstaller,false) && !(rollback && missing(uninstaller))) return 17;
    BCRYPT_ALG_HANDLE alg=nullptr;
    if (!rollback) {
        if (BCryptOpenAlgorithmProvider(&alg,BCRYPT_SHA256_ALGORITHM,nullptr,0)!=0) return 18;
        bool verified=std::all_of(std::begin(records),std::end(records),
            [&](const Record& r){return matches(prefix+r.path,r.digest,alg);});
        BCryptCloseAlgorithmProvider(alg,0);
        if (!verified) return 19;
    }
    if (publish && !known_tree(root,records,directories,false)) return 16;
    if (cmd==L"upgrade") return upgrade(dest,staging,backup,sd);
    if (publish) return MoveFileW(staging.c_str(),dest.c_str()) ? 0 : 20;
    if (remove||rollback) {
        for (const auto& item:records) {
            const auto path=prefix+item.path;
            if (rollback && missing(path)) continue;
            if (!ordinary(path,false) || !DeleteFileW(path.c_str())) return 21;
        }
        if (!missing(uninstaller) && !DeleteFileW(uninstaller.c_str())) return 22;
        for (auto it=std::rbegin(directories);it!=std::rend(directories);++it)
            RemoveDirectoryW((prefix+*it).c_str());
        // Unknown files, if any, keep their original directory.
        RemoveDirectoryW(root.c_str());
    }
    return 0;
}

int wmain(int argc, wchar_t** argv) {
    if (argc!=3) return 1;
    PSECURITY_DESCRIPTOR sd=nullptr;
    if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(policy,SDDL_REVISION_1,&sd,nullptr)) return 2;
    int result=run(argv[1],argv[2],sd);
    LocalFree(sd);
    return result;
}
