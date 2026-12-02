"""Trusted Linux launcher. Only the chrooted child reads the script payload."""

import ctypes
import os
import resource
import signal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from processes import identity, save_identity  # noqa: E402

GUEST_ID = 65532
PR_SET_PDEATHSIG = 1
PR_SET_NO_NEW_PRIVS = 38
STARTUP_FAILURE = 78


def prctl(option, value):
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(option, value, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), 'Cannot apply Linux worker isolation')


def attach_to_parent(parent):
    prctl(PR_SET_PDEATHSIG, signal.SIGKILL)
    if os.getppid() != parent:
        os._exit(STARTUP_FAILURE)


def main():
    result_fd, slot_fd = map(int, sys.argv[1:3])
    directory, root = sys.argv[3:5]
    memory_limit, guardian = map(int, sys.argv[5:7])
    attach_to_parent(guardian)
    parent = os.getpid()
    launcher_identity = identity(parent)
    child = os.fork()
    if child == 0:
        try:
            attach_to_parent(parent)
            os.close(slot_fd)
            os.chroot(root)
            os.chdir('/')
            os.setgroups([])
            os.setgid(GUEST_ID)
            os.setuid(GUEST_ID)
            # Linux clears the parent death signal when credentials change.
            attach_to_parent(parent)
            prctl(PR_SET_NO_NEW_PRIVS, 1)
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            resource.setrlimit(resource.RLIMIT_AS, (memory_limit, memory_limit))
            os.execve('/usr/local/bin/python3', ['python3', '-ISB', '/worker/worker.py', str(result_fd)],
                      {'LANG': 'C.UTF-8', 'PYTHONIOENCODING': 'utf-8'})
        except Exception:
            os._exit(STARTUP_FAILURE)
    # Recovery identifies the launcher. The guardian samples the child that executes the script.
    save_identity(directory, {**launcher_identity, 'script_pid': child}, 'worker.json')
    os.close(result_fd)
    os.close(0)
    _, status = os.waitpid(child, 0)
    code = os.waitstatus_to_exitcode(status)
    return code if code >= 0 else 1


if __name__ == '__main__':
    sys.exit(main())
