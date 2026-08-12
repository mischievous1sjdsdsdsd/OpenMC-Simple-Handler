"""Reusable SSH -> remote OpenMC executor for the VM at 192.168.146.128.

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

HOST = "192.168.146.128"
PORT = 22
USER = "li"
PWD = "123456"
CONDA_ACTIVATE = "source ~/miniconda3/etc/profile.d/conda.sh && conda activate openmc-env"
CROSS_SECTIONS = "/home/li/openmc_data/endfb-viii.0-hdf5/cross_sections.xml"
REMOTE_WORK = "/home/li/openmc_work"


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

    def run(self, cmd, timeout=600):
        """Run a shell command with the openmc env activated. Returns (rc, out, err)."""
        full = f"{self._prefix()} && {cmd}"
        # ensure remote work dir exists
        self.cli.exec_command(f"mkdir -p {REMOTE_WORK}")[1].channel.recv_exit_status()
        stdin, stdout, stderr = self.cli.exec_command(
            f"cd {REMOTE_WORK} && {full}", timeout=timeout)
        out = stdout.read().decode("utf-8", "replace")
        err = stderr.read().decode("utf-8", "replace")
        rc = stdout.channel.recv_exit_status()
        return rc, out, err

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

    def run_script(self, local_script, args=None, timeout=600, download=None):
        """Upload a python script, run it remotely, return parsed result dict.

        The script should write a JSON object to 'result.json' in its CWD.
        download: list of extra remote filenames to fetch into local work/remote.
        """
        args = args or []
        remote_path = self.put(local_script)
        arg_str = " ".join(str(a) for a in args)
        run_cmd = f"python {remote_path} {arg_str}"
        rc, out, err = self.run(run_cmd, timeout=timeout)
        result = {"rc": rc, "stdout": out, "stderr": err}
        # try to read result.json
        rc2, rout, rerr = self.run(f"cat result.json 2>/dev/null", timeout=20)
        if rout.strip():
            try:
                result["data"] = json.loads(rout)
            except Exception as ex:
                result["data_error"] = str(ex)
                result["raw_result"] = rout
        if download:
            for fn in download:
                try:
                    self.get(posixpath.join(REMOTE_WORK, fn),
                             os.path.join(os.path.dirname(local_script), fn))
                    result.setdefault("downloaded", []).append(fn)
                except Exception as ex:
                    result.setdefault("download_errors", []).append((fn, str(ex)))
        return result


if __name__ == "__main__":
    with RemoteOpenMC() as r:
        rc, out, err = r.run("openmc --version && python -c 'import openmc; print(openmc.__version__)'")
        print("RC:", rc)
        print(out)
        if err.strip():
            print("ERR:", err)