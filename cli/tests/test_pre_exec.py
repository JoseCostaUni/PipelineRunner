"""The tunnel's end in a job (runner/hpc/tunnel/pre-exec.sh), sourced by a shell as the plugin's job script
sources it, with interLink's relay for real and a stand-in for ssh that binds the -L sockets as ssh -N -L
does. It must: map the names to the pod's address in the containers' /etc/hosts, wait for the sockets and
the relay, say how long that took, and stop what it started when the job's shell ends, without taking
away the plugin's own clean-up."""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

import pytest

from lisa.paths import RUNNER

pytestmark = pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")

# Stands in for ssh: binds every local socket of -L local:remote, writes its pid, and waits, as ssh -N does.
FAKE_SSH = """#!{python}
import os, socket, sys, time
socks = []
args = sys.argv[1:]
for i, a in enumerate(args):
    if a == "-L":
        path = args[i + 1].split(":")[0]
        s = socket.socket(socket.AF_UNIX)
        s.bind(path)
        s.listen(1)
        socks.append(s)
with open(os.environ["FAKE_SSH_PIDS"], "a") as f:
    f.write(f"{{os.getpid()}}\\n")
while True:
    time.sleep(1)
"""


def free_ports(n: int) -> list[int]:
    socks = [socket.socket() for _ in range(n)]
    for s in socks:
        s.bind(("127.0.0.1", 0))
    ports = [s.getsockname()[1] for s in socks]
    for s in socks:
        s.close()
    return ports


@pytest.fixture
def short(tmp_path):
    """A folder with a short path: a Unix socket's path may not be longer than 104 bytes on a Mac, and
    pytest's own temporary folders there are close to that already."""
    d = Path(tempfile.mkdtemp(prefix="lt", dir="/tmp"))
    yield d
    shutil.rmtree(d, ignore_errors=True)


def setup(tmp_path: Path, ssh: bool = True, wait: int = 20) -> tuple[Path, Path, dict]:
    t = tmp_path / "tunnel"
    t.mkdir()
    shutil.copy(RUNNER / "hpc/tunnel/pre-exec.sh", t)
    shutil.copy(RUNNER / "hpc/tunnel/relay.py", t)
    ports = " ".join(map(str, free_ports(2)))
    # LISA_CHECK empty: no Kubernetes API behind the stand-in. 127.0.0.1: the only loopback address on a Mac.
    (t / "tunnel.env").write_text(textwrap.dedent(f"""\
        LISA_LOGIN=login
        LISA_USER=me
        LISA_HOST_KEY_ALIAS=login.example
        LISA_PORTS='{ports}'
        LISA_ALIASES='global-storage.ns.svc.cluster.local global-storage kubernetes.default.svc.cluster.local'
        LISA_BIND=127.0.0.1
        LISA_CHECK=
        LISA_WAIT={wait}
        LISA_PYTHON={sys.executable}
        """))
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    fake = bin_ / "ssh"
    fake.write_text(FAKE_SSH.format(python=sys.executable) if ssh else "#!/bin/sh\nexec sleep 600\n")
    fake.chmod(0o755)
    d = tmp_path / "sock" / "0123456789ab"            # the plugin's per-pod folder
    d.mkdir(parents=True)
    d.chmod(0o700)
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "INTERLINK_SOCKET_DIR": str(d),
           "FAKE_SSH_PIDS": str(tmp_path / "ssh.pids"), "SLURM_JOB_NAME": "pod-uid", "TMPDIR": str(tmp_path)}
    return t, d, env


# What the plugin's job script does around the pre-exec: its own EXIT trap first, then the annotation's
# line, then the job (here: report what the containers would get).
JOB = """trap 'rm -rf "$INTERLINK_SOCKET_DIR"' EXIT
source {t}/pre-exec.sh
echo "relay pid $lisa_relay"
echo "SINGULARITY_BIND=$SINGULARITY_BIND"
echo "APPTAINER_BIND=$APPTAINER_BIND"
cat "${{SINGULARITY_BIND%%:*}}"
"""


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def test_a_job_reaches_the_tunnel_and_cleans_up(short):
    tmp_path = short
    t, d, env = setup(tmp_path)
    p = subprocess.run(["bash", "-c", JOB.format(t=t)], env=env, capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    out = p.stdout
    assert "lisa: tunnel ready after" in out and "(127.0.0.1, through login)" in out
    hosts = out.split("APPTAINER_BIND=")[1]
    assert "127.0.0.1 global-storage.ns.svc.cluster.local global-storage kubernetes.default.svc.cluster.local" in hosts
    bind = next(x for x in out.splitlines() if x.startswith("SINGULARITY_BIND="))
    assert bind.endswith(":/etc/hosts") and str(tmp_path) in bind
    # After the job's shell: the plugin's clean-up still ran, and nothing we started is left.
    assert not d.exists()
    relay = int(next(x for x in out.splitlines() if x.startswith("relay pid ")).split()[-1])
    ssh = [int(x) for x in (tmp_path / "ssh.pids").read_text().split()]
    for _ in range(50):
        if not any(alive(x) for x in [relay, *ssh]):
            break
        time.sleep(0.1)
    assert not [x for x in [relay, *ssh] if alive(x)]
    assert not list(tmp_path.glob("lisa-hosts.*"))


def test_a_job_whose_tunnel_does_not_come_up_fails_and_says_why(short):
    tmp_path = short
    t, d, env = setup(tmp_path, ssh=False, wait=2)
    p = subprocess.run(["bash", "-c", JOB.format(t=t)], env=env, capture_output=True, text=True, timeout=60)
    assert p.returncode == 1
    assert "lisa: the tunnel did not answer within 2s (me@login" in p.stderr
    assert "relay pid" not in p.stdout                      # the job's containers never start
    assert not d.exists()


def test_the_pods_address_comes_from_its_uid():
    """Two pods on one node must not share it: as interLink's, from the UID, never in 127.0.0.0/24."""
    def address(uid: str) -> str:
        script = (RUNNER / "hpc/tunnel/pre-exec.sh").read_text()
        start = script.index("  lisa_h=")
        end = script.index("\nfi", start)
        return subprocess.run(["bash", "-c", f"SLURM_JOB_NAME={uid}\n{script[start:end]}\necho $lisa_bind"],
                              capture_output=True, text=True, check=True).stdout.strip()
    a, b = address("0f6c-uid-one"), address("9a2e-uid-two")
    assert a != b
    for x in (a, b):
        parts = [int(n) for n in x.split(".")]
        assert parts[0] == 127 and parts[1] >= 1 and 1 <= parts[3] <= 254
