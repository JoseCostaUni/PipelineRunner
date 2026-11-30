"""The tunnel: how every job, on a compute node without network, reaches back into the cluster.

ONE ssh connection from the cluster to the login node (a Deployment, runner/cluster/tunnel/) binds with ssh
-R a Unix socket per forward in HPC_PROJECT_ROOT/tunnel on the login node. Every job connects to those
sockets itself, over the HPC system's own network, with ssh -L, and puts interLink's relay in front of them
(runner/hpc/tunnel/pre-exec.sh, which Argo's workflowDefaults give every pod as its pre-exec). So nothing is
set up per pod on this side, and no byte goes through Slurm's I/O forwarding.

It replaces interLink 0.6.3's reverse tunnel, which did all this again for every pod: a shadow pod, an
'srun --overlap' into the job and an sshd there, with the data through srun's stdin and stdout (tag
per-pod-tunnel; docs/architecture.md).

The tunnel logs in with the credentials of runner/cluster/tunnel/credentials.yaml, in the virtual node's
namespace."""
import hashlib
import shlex
import subprocess
import time

from .. import LisaError
from ..context import Context
from ..paths import OWNER, RUNNER
from ..settings import API_NAME, API_PORT, Settings
from ..templates import render_one, render_yaml

SECRET, KNOWN_HOSTS = "lisa-hpc-ssh-key", "lisa-hpc-known-hosts"
NAME = "lisa-tunnel"
KEY_TYPES = ("ssh-ed25519", "ssh-rsa", "ecdsa-sha2")
WAIT = 300          # seconds a job waits for the tunnel before it fails


def image(s: Settings) -> str:
    """interLink's ssh-tunnel image (OpenSSH's client on Debian), the one its shadow pods used."""
    return f"ghcr.io/interlink-hq/interlink/ssh-tunnel:{s.il_version}"


def folder(s: Settings) -> str:
    """On the login node: the tunnel's sockets, and what every job runs to reach them."""
    return s.hpc_path("tunnel")


# --- the credentials --------------------------------------------------------------------------------
def _created_marker(ctx: Context):
    return ctx.settings.home.state / f"created-namespace-{ctx.settings.node}"


def credentials_on(ctx: Context) -> None:
    s, c, ns = ctx.settings, ctx.cluster, ctx.settings.node
    if not c.get("v1", "Namespace", ns):
        c.create({"apiVersion": "v1", "kind": "Namespace",
                  "metadata": {"name": ns, "labels": {"app.kubernetes.io/managed-by": OWNER}}})
        _created_marker(ctx).touch()
    ctx.login.run("true")       # pins the login node's host keys, and proves they and the key work
    secret, known = render_yaml("runner/cluster/tunnel/credentials.yaml", namespace=ns)
    secret["stringData"] = {"id_ed25519": s.ssh_key.read_text()}
    known["data"] = {"known_hosts": s.home.known_hosts.read_text()}
    c.apply(secret)
    c.apply(known)


def credentials_off(ctx: Context) -> None:
    c, ns = ctx.cluster, ctx.settings.node
    for kind, name in (("Secret", SECRET), ("ConfigMap", KNOWN_HOSTS)):
        c.delete("v1", kind, name, ns)
        # Copies interLink made into its shadow namespaces, in the versions that used them.
        for obj in c.list("v1", kind, fields=f"metadata.name={name}"):
            if "interlink.eu/replicated-from" in (obj["metadata"].get("annotations") or {}):
                c.delete("v1", kind, name, obj["metadata"]["namespace"])
                ctx.say(f"deleted {kind} {obj['metadata']['namespace']}/{name} (interLink's copy)")
    if _created_marker(ctx).exists():
        c.delete("v1", "Namespace", ns)
        _created_marker(ctx).unlink()


def probe(ctx: Context) -> bool:
    """A pod with the tunnel's image reads the login node's host keys, as the tunnel does first."""
    s, c, ns = ctx.settings, ctx.cluster, ctx.settings.node
    pod = render_one("cli/manifests/tunnel-probe.yaml", namespace=ns, image=image(s), login_host=s.hpc_login_host)
    name = pod["metadata"]["name"]
    c.delete("v1", "Pod", name, ns)
    while c.get("v1", "Pod", name, ns):
        time.sleep(1)
    c.create(pod)
    phase = ""
    for _ in range(150):
        phase = (c.get("v1", "Pod", name, ns) or {}).get("status", {}).get("phase", "")
        if phase in ("Succeeded", "Failed"):
            break
        time.sleep(2)
    out = c.pod_log(ns, name, "probe")
    c.delete("v1", "Pod", name, ns)
    reached = any(t in out for t in KEY_TYPES)
    ctx.console.check(reached, f"a pod on this cluster reaches the sshd of {s.hpc_login_host} (as the tunnel will)",
                      f"a pod on this cluster does not reach the sshd of {s.hpc_login_host} "
                      f"(pod {phase or 'not started'}): {out.strip()[-200:]}")
    return reached


# --- the tunnel itself ------------------------------------------------------------------------------
def manifests(s: Settings) -> list[dict]:
    """The ConfigMap with tunnel.sh and the Deployment, filled in; a hash of the script and the forwards on
    the pod, so that a change restarts it."""
    forwards = " ".join(f"{f.listen}:{f.dial}:{f.port}" for f in s.tunnel_forwards())
    config, deployment = render_yaml("runner/cluster/tunnel/tunnel.yaml", namespace=s.node, image=image(s),
                                     login=f"{s.hpc_user}@{s.hpc_login_host}", sockets=folder(s),
                                     forwards=forwards)
    script = (RUNNER / "cluster/tunnel/tunnel.sh").read_text()
    config["data"] = {"tunnel.sh": script}
    digest = hashlib.sha256((script + forwards + image(s)).encode()).hexdigest()[:16]
    deployment["spec"]["template"]["metadata"]["annotations"]["lisa-runner/configuration"] = digest
    return [config, deployment]


def on(ctx: Context) -> None:
    s, c = ctx.settings, ctx.cluster
    for obj in manifests(s):
        c.apply(obj)
    if not c.wait_deployment(s.node, NAME, timeout=180):
        raise LisaError(f"the tunnel did not come up in 3 minutes; its log:\n{log(ctx, 20)}")
    problems: list[str] = []
    for _ in range(10):         # the ssh binds the sockets as it connects; the readiness probe follows
        problems = verify(ctx)
        if not problems:
            break
        time.sleep(3)
    if problems:
        raise LisaError("the tunnel is up but does not work end to end from the login node:\n  "
                        + "\n  ".join(problems) + f"\nits log:\n{log(ctx, 20)}")
    ctx.say(f"tunnel up: one ssh connection to {s.hpc_login_host}, sockets in {folder(s)} for "
            + ", ".join(f"{f.host}:{f.port}" for f in s.tunnel_forwards()))


def off(ctx: Context) -> None:
    s, c = ctx.settings, ctx.cluster
    deleted = c.delete("apps/v1", "Deployment", NAME, s.node)
    c.delete("v1", "ConfigMap", NAME, s.node)
    # The login node's sshd leaves the sockets behind; the tunnel removes them as it starts, and so do we.
    try:
        r = ctx.login.run(f"rm -f {shlex.quote(folder(s))}/*.sock")
        left = "" if r.ok else r.err.strip()
    except LisaError as e:
        left = str(e)
    if deleted:
        ctx.say("tunnel stopped" + (f" (its sockets stay on the login node: {left})" if left else ""))


def verify(ctx: Context) -> list[str]:
    """From the login node, what is wrong with the tunnel's sockets: each must be there, and the Kubernetes
    API and the Global Storage must answer through theirs (any HTTP status: they only have to be reached)."""
    s = ctx.settings
    t = folder(s)
    http = {API_PORT: f"https://{API_NAME}:{API_PORT}/version",
            s.gs_port: f"{'http' if s.gs_insecure else 'https'}://{s.gs_fqdn}:{s.gs_port}/"}
    lines = []
    for f in s.tunnel_forwards():
        sock = shlex.quote(f"{t}/{f.listen}.sock")
        lines.append(f'[ -S {sock} ] || echo "no socket {t}/{f.listen}.sock (for {f.host}:{f.port})"')
        if f.listen in http:
            lines.append(f"c=$(curl -sk -m 10 -o /dev/null -w '%{{http_code}}' --unix-socket {sock} "
                         f"{shlex.quote(http[f.listen])} 2>/dev/null); "
                         f'[ -n "$c" ] && [ "$c" != 000 ] || echo "{f.host}:{f.port} does not answer through '
                         f'{t}/{f.listen}.sock (curl: ${{c:-nothing}})"')
    r = ctx.login.run("\n".join(lines), timeout=120)
    return [x for x in (r.out + r.err).splitlines() if x.strip()]


def ready(ctx: Context) -> bool:
    d = ctx.cluster.get("apps/v1", "Deployment", NAME, ctx.settings.node) or {}
    return d.get("status", {}).get("readyReplicas", 0) >= 1


def state(ctx: Context) -> str:
    d = ctx.cluster.get("apps/v1", "Deployment", NAME, ctx.settings.node)
    return f"{d.get('status', {}).get('readyReplicas', 0)}/1 ready" if d else "not there"


def log(ctx: Context, tail: int | None = None) -> str:
    ns = ctx.settings.node
    pods = ctx.cluster.list("v1", "Pod", ns, labels=f"app={NAME}")
    if not pods:
        return "(no tunnel pod)\n"
    return ctx.cluster.pod_log(ns, pods[-1]["metadata"]["name"], "tunnel", tail=tail)


# --- the jobs' end ----------------------------------------------------------------------------------
def job_env(s: Settings) -> str:
    """tunnel.env, which pre-exec.sh reads in every job: how to reach the login node and what to forward."""
    values = {
        "LISA_LOGIN": s.hpc_login_internal,             # the login node, as compute nodes reach it
        "LISA_USER": s.hpc_user,
        "LISA_HOST_KEY_ALIAS": s.hpc_login_host,        # its host keys, as pinned under this name
        "LISA_PORTS": " ".join(str(f.listen) for f in s.tunnel_forwards()),
        "LISA_ALIASES": " ".join(s.tunnel_aliases()),
        "LISA_BIND": s.tunnel_bind,                     # empty: each job derives its own
        "LISA_CHECK": f"{API_NAME}:{API_PORT}",         # answers once the whole path works
        "LISA_WAIT": WAIT,
        "LISA_PYTHON": "python3",
    }
    return (f"# Written by 'lisa sync' from {s.source.name}; read by pre-exec.sh in every job.\n"
            + "".join(f"{k}={shlex.quote(str(v))}\n" for k, v in values.items()))


# --- what the site allows ----------------------------------------------------------------------------
def remote_forward(ctx: Context) -> tuple[bool, str]:
    """Whether the login node's sshd lets us bind a Unix socket with ssh -R, as the tunnel does: a socket
    in runner/ for a second, removed after."""
    login, sock = ctx.login, ctx.settings.hpc_path("runner", "probe-forward.sock")
    login.run(f"rm -f {shlex.quote(sock)}")
    cmd = login.openssh("-o", "ExitOnForwardFailure=yes", "-R", f"{sock}:127.0.0.1:9") + [
        f"sleep 1; [ -S {shlex.quote(sock)} ] && echo bound; rm -f {shlex.quote(sock)}"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    return "bound" in p.stdout, (p.stderr or p.stdout).strip()
