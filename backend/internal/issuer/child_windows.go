package issuer

import (
	"os/exec"
	"syscall"
	"unsafe"
)

func childOptions(cmd *exec.Cmd) { cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true} }

// Only the backend holds this unnamed, non-inheritable job. If the backend is
// terminated without Close, Windows also terminates this particular issuer.
func supervise(cmd *exec.Cmd) (func(), error) {
	const (
		processSetQuota = 0x100
		extendedLimits  = 9
		killOnJobClose  = 0x2000
	)
	kernel := syscall.NewLazyDLL("kernel32.dll")
	job, _, e := kernel.NewProc("CreateJobObjectW").Call(0, 0)
	if job == 0 {
		return nil, e
	}
	closeJob := func() { _ = syscall.CloseHandle(syscall.Handle(job)) }
	// JOBOBJECT_EXTENDED_LIMIT_INFORMATION has a 16-byte time prefix,
	// then the LimitFlags DWORD. Leave all other resource limits at zero.
	var info struct {
		times [2]int64
		flags uint32
		rest  [60 + 8*unsafe.Sizeof(uintptr(0))]byte
	}
	info.flags = killOnJobClose
	ok, _, e := kernel.NewProc("SetInformationJobObject").Call(
		job, extendedLimits, uintptr(unsafe.Pointer(&info)), unsafe.Sizeof(info))
	if ok == 0 {
		closeJob()
		return nil, e
	}
	child, err := syscall.OpenProcess(syscall.PROCESS_TERMINATE|processSetQuota, false, uint32(cmd.Process.Pid))
	if err != nil {
		closeJob()
		return nil, err
	}
	defer syscall.CloseHandle(child)
	if ok, _, e := kernel.NewProc("AssignProcessToJobObject").Call(job, uintptr(child)); ok == 0 {
		closeJob()
		return nil, e
	}
	return closeJob, nil
}
