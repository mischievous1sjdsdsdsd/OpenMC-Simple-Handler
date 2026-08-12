"""Reusable SSH -> remote OpenMC executor for the VM (host/credentials from config.py).

Host-side helper. Import from the workspace python (D:\Games\Python3) with the
paramiko deps on sys.path. All remote commands activate the openmc-env conda
environment and set OPENMC_CROSS_SECTIONS so OpenMC sees the ENDF/B-VIII.0 HDF5
library.
"""
import os
import sys
import time
import json
import posixpath
import stat as statmod

for _wd in (os.path.dirname(__file__),):
    _pd = os.path.normpath(os.path.join(_wd, "..", "work", "pydeps"))
    if os.path.isdir(_pd):
        sys.path.insert(0, _pd)
        break
import paramiko

# VM connection parameters. Credentials are read from environment variables
# (preferred) and fall back to the local dev-VM defaults only when unset. Do
# NOT rely on the defaults in any shared/deployed setting -- set
# OPENMC_VM_HOST / OPENMC_VM_USER / OPENMC_VM_PWD instead, or move them to a
# git-ignored config file. (#5: no plaintext secrets in version control.)
# VM connection parameters now live in the project-level config.py (single
# source of truth). They honor OPENMC_VM_* env vars and config.local.json
# overrides; defaults point at the bundled dev-VM.
_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
import config
HOST = config.VM_HOST
PORT = config.VM_PORT
USER = config.VM_USER
PWD = config.VM_PWD
CONDA_ACTIVATE = config.VM_CONDA_ACTIVATE
CROSS_SECTIONS = config.VM_CROSS_SECTIONS
REMOTE_WORK = config.VM_REMOTE_WORK

# Cancellation: a web-layer client disconnect (or CLI Ctrl+C / SIGTERM)
# must not strand an OpenMC job on the VM holding the flock. Two channels:
#   _CANCEL        in-process event, set by signal handlers (SIGINT/SIGTERM)
#   _CANCEL_FILE   path polled by _run_interruptible; the web layer writes it
#                  on SSE disconnect (cross-platform: Windows TerminateProcess
#                  cannot run signal handlers, so the file is the reliable
#                  channel there). (#vm-cleanup)
import threading
_CANCEL = threading.Event()
_CANCEL_FILE = None


def set_cancel_file(path):
    global _CANCEL_FILE
    _CANCEL_FILE = path


def request_cancel():
    """Signal an in-flight VM run to abort + clean up (signal-safe)."""
    _CANCEL.set()
    f = _CANCEL_FILE
    if f:
        try:
            open(f, "w").close()
        except OSError:
            pass


def _cancel_requested():
    if _CANCEL.is_set():
        return True
    f = _CANCEL_FILE
    if f and os.path.exists(f):
        _CANCEL.set()
        return True
    return False


class RemoteOpenMC:
    def __init__(self, host=HOST, port=PORT, user=USER, pwd=PWD):
        self.host, self.port, self.user, self.pwd = host, port, user, pwd
        self.cli = None

    def connect(self):
        self.cli = paramiko.SSHClient()
        self.cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        self.cli.connect(self.host, port=self.port, username=self.user,
                         password=self.pwd, timeout=15,
                         allow_agent=False, look_for_keys=False)
        return self

    def close(self):
        if self.cli:
            self.cli.close()
            self.cli = None

    def __enter__(self):
        return self.connect()

    def __exit__(self, *a):
        self.close()

    def _prefix(self):
        return f"{CONDA_ACTIVATE} && export OPENMC_CROSS_SECTIONS={CROSS_SECTIONS}"

    def run(self, cmd, timeout=600, subdir=None):
        """Run a shell command with the openmc env activated. Returns (rc, out, err)."""
        full = f"{self._prefix()} && {cmd}"
        # run inside *subdir* when given so concurrent OpenMC runs never
        # share state.xml / summary.h5 / result.json (#concurrency).
        work_dir = subdir if subdir else REMOTE_WORK
        self.cli.exec_command(f"mkdir -p {work_dir}")[1].channel.recv_exit_status()
        stdin, stdout, stderr = self.cli.exec_command(
            f"cd {work_dir} && {full}", timeout=timeout)
        out = stdout.read().decode("utf-8", "replace")
        err = stderr.read().decode("utf-8", "replace")
        rc = stdout.channel.recv_exit_status()
        return rc, out, err

    def _run_interruptible(self, cmd, timeout, subdir, run_id):
        """Execute a long remote command with periodic cancel polling.

        Unlike run() (which blocks in stdout.read() until EOF), this opens a
        channel with a short timeout and polls for output / exit / cancel
        every ~0.3s. When a cancel is requested (in-process event or the
        cancel file written by the web layer on client disconnect) the remote
        process group is killed before returning, so an interrupted run never
        leaves an orphaned OpenMC holding the VM flock. (#vm-cleanup)
        """
        import socket
        full = "%s && %s" % (self._prefix(), cmd)
        transport = self.cli.get_transport()
        chan = transport.open_session()
        chan.settimeout(5.0)
        # setsid puts the remote command in its own process group so a
        # cancel can kill the whole tree (openmc + its python parent + any
        # children) with one kill -- -PGID. The echoed PGID is parsed below.
        # (#vm-cleanup)
        # $$ (the bash PID) is written to .pgid so a cancel can kill the
        # whole process group (kill -- -PGID gets the bash + openmc child).
        # No setsid: it detaches from the SSH channel so exit_status_ready()
        # fires immediately and the cancel poll loop never runs. The SSH
        # exec shell is already its own process-group leader, so -PID works.
        chan.exec_command(
            "cd " + subdir + " && bash -c 'echo $$ > .pgid; "
            + full + "'")
        deadline = time.time() + timeout
        out_buf, err_buf = [], []
        cancelled = False
        while True:
            if _cancel_requested():
                cancelled = True
                break
            if time.time() > deadline:
                break
            try:
                if chan.recv_ready():
                    out_buf.append(chan.recv(65536).decode("utf-8", "replace"))
                    continue
                if chan.recv_stderr_ready():
                    err_buf.append(chan.recv_stderr(65536).decode("utf-8", "replace"))
                    continue
                if chan.exit_status_ready():
                    while chan.recv_ready():
                        out_buf.append(chan.recv(65536).decode("utf-8", "replace"))
                    while chan.recv_stderr_ready():
                        err_buf.append(chan.recv_stderr(65536).decode("utf-8", "replace"))
                    break
                time.sleep(0.3)
            except socket.timeout:
                continue
        rc = chan.recv_exit_status() if chan.exit_status_ready() else (-1 if cancelled else 124)
        try:
            chan.close()
        except Exception:
            pass
        if cancelled:
            self._kill_remote_run(run_id)
        return rc, "".join(out_buf), "".join(err_buf)

    def _kill_remote_run(self, run_id):
        """Best-effort kill of the remote OpenMC process group for a run.

        fuser kills every process whose cwd or open files live in the run
        subdir (the python script AND its openmc child, whose argv is just
        'openmc' so pkill -f cannot scope it). pkill -f run_<id> is a fallback
        for the bash wrapper / python process. flock auto-releases once the
        holding process dies. (#vm-cleanup)
        """
        subdir = posixpath.join(REMOTE_WORK, "run_" + run_id)
        # 1) kill the process group setsid created (most reliable: gets
        #    openmc + python parent + children in one shot). Read the PGID
        #    the run wrote to .pgid; fall back to fuser/pkill if absent.
        # 2) fuser -k kills anything whose cwd/open-files are in the subdir.
        # 3) pkill -f run_<id> catches the bash wrapper by command line.
        kill_cmd = (
            "PGID=$(cat %s/.pgid 2>/dev/null); "
            "[ -n \"$PGID\" ] && kill -TERM -- -'$PGID' 2>/dev/null; "
            "sleep 1; "
            "[ -n \"$PGID\" ] && kill -KILL -- -'$PGID' 2>/dev/null; "
            "fuser -k -KILL %s 2>/dev/null; "
            "pkill -KILL -f 'run_%s' 2>/dev/null; "
            "echo killed" % (subdir, subdir, run_id))
        try:
            self.cli.exec_command(kill_cmd, timeout=20)[1].channel.recv_exit_status()
        except Exception:
            pass

    def put(self, local, remote=None):
        sftp = self.cli.open_sftp()
        try:
            if remote is None:
                remote = posixpath.join(REMOTE_WORK, os.path.basename(local))
            sftp.put(local, remote)
            return remote
        finally:
            sftp.close()

    def get(self, remote, local):
        sftp = self.cli.open_sftp()
        try:
            sftp.get(remote, local)
        finally:
            sftp.close()

    def run_script(self, local_script, args=None, timeout=600, download=None,
                   run_id=None, queue_timeout=None):
        """Upload a python script, run it remotely, return parsed result dict.

        The script should write a JSON object to 'result.json' in its CWD.
        download: list of extra remote filenames to fetch into local work/remote.

        *run_id* isolates this run into its own remote subdirectory so
        concurrent runs cannot overwrite each other's script, OpenMC output
        (state.xml/summary.h5), or result.json (#concurrency).  The isolated
        dir is removed after results are collected.

        A VM-side flock serializes OpenMC access across ALL hosts that share
        this single VM (#concurrency multi-host): the local openmc_lock in
        pipeline.py serializes same-host processes, but it cannot stop two
        different hosts from driving the same VM at once.  The flock lives on
        the VM itself, so every host agrees on it.  *queue_timeout* is how
        long to wait for the VM lock before giving up (default = timeout).
        """
        import uuid
        run_id = run_id or uuid.uuid4().hex[:12]
        remote_subdir = posixpath.join(REMOTE_WORK, "run_" + run_id)
        self.cli.exec_command(f"mkdir -p {remote_subdir}")[1].channel.recv_exit_status()
        remote_script = posixpath.join(remote_subdir, "script.py")
        sftp = self.cli.open_sftp()
        try:
            sftp.put(local_script, remote_script)
        finally:
            sftp.close()
        args = args or []
        arg_str = " ".join(str(a) for a in args)
        # VM-side flock: serialize OpenMC across all hosts sharing this VM.
        # The lock file lives on the VM (not on any one host), so every host
        # that SSHes in agrees on it -- this is the cross-host gate that a
        # host-local FileLock cannot provide.  flock auto-releases on SSH drop
        # / process death, so a crashed host never leaves a stale lock.
        # -x exclusive, -w <s> wait up to queue_timeout then exit 1 -> exit 99.
        vm_lock_file = posixpath.join(REMOTE_WORK, ".openmc.lock")
        queue_wait = queue_timeout if queue_timeout is not None else timeout
        run_cmd = (
            "(flock -x -w {qw} 9 || exit 99; "
            "python {script} {args}) 9>{lock}").format(
                qw=queue_wait, script=remote_script, args=arg_str,
                lock=vm_lock_file)
        # allow queue_wait (flock) + timeout (run) + 60s buffer
        rc, out, err = self._run_interruptible(
            run_cmd, timeout=queue_wait + timeout + 60,
            subdir=remote_subdir, run_id=run_id)
        result = {"rc": rc, "stdout": out, "stderr": err, "run_id": run_id}
        if rc == 99:
            result["busy"] = True
            result["stderr"] = (
                "OpenMC VM busy: another run holds the VM lock "
                "(waited %ds). Please retry shortly." % queue_wait)
        # try to read result.json from the isolated subdir
        rc2, rout, rerr = self.run(
            f"cat {posixpath.join(remote_subdir, 'result.json')} 2>/dev/null",
            timeout=20)
        if rout.strip():
            try:
                result["data"] = json.loads(rout)
            except Exception as ex:
                result["data_error"] = str(ex)
                result["raw_result"] = rout
        if download:
            for fn in download:
                try:
                    self.get(posixpath.join(remote_subdir, fn),
                             os.path.join(os.path.dirname(local_script), fn))
                    result.setdefault("downloaded", []).append(fn)
                except Exception as ex:
                    result.setdefault("download_errors", []).append((fn, str(ex)))
        # best-effort cleanup of the isolated remote dir (state.xml /
        # summary.h5 can be large).  Never fatal.
        try:
            self.run(f"rm -rf {remote_subdir}", timeout=30)
        except Exception:
            pass
        return result


if __name__ == "__main__":
    with RemoteOpenMC() as r:
        rc, out, err = r.run("openmc --version && python -c 'import openmc; print(openmc.__version__)'")
        print("RC:", rc)
        print(out)
        if err.strip():
            print("ERR:", err)