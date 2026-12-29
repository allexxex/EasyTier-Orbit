//go:build !windows && !linux

package issuer

import "os/exec"

func childOptions(cmd *exec.Cmd)            {}
func supervise(_ *exec.Cmd) (func(), error) { return func() {}, nil }
