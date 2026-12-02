"""POSIX identity and file-lock helpers for the worker lifecycle."""

try:
    import fcntl
except ImportError:  # Runtime construction rejects unsupported process hosts.
    fcntl = None
import json
import os
from pathlib import Path
import stat

import psutil


def private_directory(path, *, create=True):
    path = Path(path).absolute()
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError('Runtime directory must be owned by the service user with mode 0700')
    return path


def identity(pid):
    process = psutil.Process(pid)
    return {'pid': pid, 'created': process.create_time(),
            'executable': process.exe(), 'command': process.cmdline()}


def matching_process(record):
    """A reused PID or changed command is never sufficient authority to kill."""
    if not isinstance(record, dict):
        return None
    try:
        process = psutil.Process(record['pid'])
        if process.status() == psutil.STATUS_ZOMBIE:
            return None
        if (process.create_time() != record['created']
                or process.exe() != record['executable']
                or process.cmdline() != record['command']):
            return None
        return process
    except psutil.AccessDenied as exc:
        # macOS may report EINVAL/AccessDenied while a killed process is
        # becoming a zombie. Recheck existence/status, never infer death from
        # access denial alone and never kill a process we cannot identify.
        try:
            current = psutil.Process(record['pid'])
            if current.status() == psutil.STATUS_ZOMBIE:
                return None
        except psutil.NoSuchProcess:
            return None
        raise RuntimeError('Cannot verify runtime process identity; recovery refused') from exc
    except (psutil.NoSuchProcess, KeyError):
        return None


def save_identity(directory, record, name='identity.json'):
    target = Path(directory) / name
    temporary = target.with_suffix('.tmp')
    temporary.write_text(json.dumps(record), encoding='utf-8')
    os.replace(temporary, target)


def recover_invocation(directory):
    """Reap only a recorded orphan; leave live guardians and ambiguous state alone."""
    directory = Path(directory)
    with open(directory.parent / 'recovery.lock', 'a+b') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _recover_locked(directory)


def _recover_locked(directory):
    """Serialize startup sweeping and per-host cleanup across all callers."""
    if not directory.exists():
        return False
    directory = private_directory(directory, create=False)
    target = directory / 'identity.json'
    if not target.exists():
        owner = directory / 'owner.json'
        if owner.exists() and not matching_process(json.loads(owner.read_text())):
            # No user code can run until the guardian has durably registered
            # its worker. Empty startup directories can therefore be reclaimed.
            owner.unlink()
            (directory / 'identity.tmp').unlink(missing_ok=True)
            (directory / 'owner.tmp').unlink(missing_ok=True)
            directory.rmdir()
            return True
        return False
    record = json.loads(target.read_text(encoding='utf-8'))
    if matching_process(record['guardian']):
        return False
    worker_record = record.get('worker')
    startup_record = directory / 'worker.json'
    if worker_record is None and startup_record.exists():
        worker_record = json.loads(startup_record.read_text())
    worker = matching_process(worker_record)
    if worker:
        entries = {str(Path(__file__).with_name(name).resolve()) for name in ('worker.py', 'isolate.py')}
        command = worker_record['command']
        if entries.isdisjoint(command) or str(directory) not in command:
            raise ValueError('Worker identity does not match the fixed entry and invocation')
        worker.kill()
        try:
            worker.wait(timeout=5)
        except psutil.TimeoutExpired:
            # Some POSIX init processes reap zombies later; they hold no locks.
            if worker.status() != psutil.STATUS_ZOMBIE:
                raise
    target.unlink()
    (directory / 'owner.json').unlink(missing_ok=True)
    for name in ('identity.tmp', 'owner.tmp', 'worker.json', 'worker.tmp'):
        (directory / name).unlink(missing_ok=True)
    directory.rmdir()
    return True
