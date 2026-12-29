package issuer

import (
	"os/exec"
	"syscall"
)

// SIGKILL on backend exit prevents a stale issuer from continuing to advertise credentials.
func childOptions(cmd *exec.Cmd) { cmd.SysProcAttr = &syscall.SysProcAttr{Pdeathsig: syscall.SIGKILL} }

func supervise(_ *exec.Cmd) (func(), error) { return func() {}, nil }
