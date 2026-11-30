"""What lisa writes, with stand-ins for the cluster and the login node: the sidecar's files, Argo's
workflowDefaults, and a run's report."""
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
import yaml

from lisa.adapters.hpc import Result
from lisa.components import offload, sidecar
from lisa.components.sidecar import SlurmJob
from lisa.console import Console
from lisa.paths import REPO
from lisa.settings import Settings
from lisa.testing import suite
from lisa.testing.expect import Outcome, Pod, evaluate
from lisa.testing.report import RunFolder
from lisa.testing.runner import TestRun


class FakeLogin:
    def run(self, command, timeout=None):
        return Result(0, "sbatch=/usr/bin/sbatch\nsqueue=/usr/bin/squeue\nscancel=/usr/bin/scancel\n"
                         "sinfo=/usr/bin/sinfo\narch=x86_64\n", "")


class FakeCluster:
    server = ("10.0.0.1", 6443)

    def get(self, api_version, kind, name, namespace=None):
        return {"spec": {"clusterIP": "10.96.0.9"}} if kind == "Service" else None


def context(tmp_path, mirror: bool):
    text = (REPO / "settings/testbed.env.example").read_text() + f"IMAGE_MIRROR={'on' if mirror else 'off'}\n"
    (tmp_path / "s.env").write_text(text + f"LISA_HOME={tmp_path}/home\n")
    s = Settings.load(tmp_path / "s.env")
    console = Console()
    return SimpleNamespace(settings=s, login=FakeLogin(), cluster=FakeCluster(), console=console, say=console.say)


def test_the_sidecars_files_with_images_built_beforehand(tmp_path):
    files = sidecar.rendered(context(tmp_path, mirror=False))
    config = yaml.safe_load(files["SlurmConfig.yaml"])
    root = "/projects/EEHPC-DEV-2026D02-075/jcosta-trial"
    assert config["ImagePrefix"] == f"{root}/images/"
    assert config["SbatchPath"] == f"{root}/sidecar/subpath-fix/sbatch"
    assert config["SqueuePath"] == "/usr/bin/squeue"
    assert config["SingularityDefaultOptions"] == ["--no-eval", "--contain"]
    assert f"ExecStart={root}/sidecar/interlink-sidecar-slurm-0.6.3_Linux_x86_64" in files["lisa-sidecar.service"]
    env = files["hpc.env"]
    assert "IMAGE_MIRROR=off" in env and "GS_SECRET_KEY" not in env and "admin123" not in env
    assert "PROBE_URLS='http://192.168.104.4:9000/minio/health/live https://10.0.0.1:6443/version" in env


def test_the_sidecars_files_with_the_image_mirror(tmp_path):
    config = yaml.safe_load(sidecar.rendered(context(tmp_path, mirror=True))["SlurmConfig.yaml"])
    assert config["ImagePrefix"] == "docker://127.77.0.1:5000/"
    assert config["SingularityDefaultOptions"] == ["--no-eval", "--contain", "--no-https"]


def test_offload_with_and_without_the_mirror(tmp_path):
    root = "/projects/EEHPC-DEV-2026D02-075/jcosta-trial"
    plain = offload.defaults(context(tmp_path, mirror=False))["spec"]["podMetadata"]["annotations"]
    assert plain == {"slurm-job.vk.io/flags": "--account=testbed --partition=arm",
                     "slurm-job.vk.io/pre-exec": f"source {root}/tunnel/pre-exec.sh"}
    mirror = offload.defaults(context(tmp_path, mirror=True))["spec"]["podMetadata"]["annotations"]
    assert mirror["slurm-job.vk.io/flags"] == "--account=testbed --partition=arm --exclusive"
    # Nothing that would make interLink start a shadow pod per pod.
    assert not [k for k in {**plain, **mirror} if k.startswith("interlink.eu/")]


def test_the_tunnel_binds_a_socket_per_forward_from_the_cluster(tmp_path):
    from lisa.components import tunnel
    s = context(tmp_path, mirror=True).settings
    config, deployment = tunnel.manifests(s)
    pod = deployment["spec"]["template"]
    (c,) = pod["spec"]["containers"]
    env = {e["name"]: e["value"] for e in c["env"]}
    assert env == {"LOGIN": "lisa@192.168.104.3", "SOCKETS": "/projects/EEHPC-DEV-2026D02-075/jcosta-trial/tunnel",
                   "FORWARDS": "9000:global-storage.lisa-jcosta.svc.cluster.local:9000 "
                               "6443:kubernetes.default.svc.cluster.local:443 "
                               "5000:image-mirror.lisa-jcosta.svc.cluster.local:5000"}
    assert deployment["metadata"]["namespace"] == "interlink-jcosta"         # where its credentials are
    assert (deployment["spec"]["replicas"], deployment["spec"]["strategy"]) == (1, {"type": "Recreate"})
    assert c["image"] == "ghcr.io/interlink-hq/interlink/ssh-tunnel:0.6.3"
    assert config["data"]["tunnel.sh"].startswith("#!/bin/sh")
    # A change of what it forwards restarts it.
    stamp = pod["metadata"]["annotations"]["lisa-runner/configuration"]
    other = tunnel.manifests(context(tmp_path, mirror=False).settings)[1]
    assert other["spec"]["template"]["metadata"]["annotations"]["lisa-runner/configuration"] != stamp


def test_the_jobs_end_of_the_tunnel(tmp_path):
    from lisa.components import tunnel
    ctx = context(tmp_path, mirror=False)
    ctx.settings.home.state.mkdir(parents=True)
    ctx.settings.home.known_hosts.write_text("192.168.104.3 ssh-ed25519 AAAAC3Nza\n")
    files = sidecar.rendered(ctx)
    env = dict(line.split("=", 1) for line in files["tunnel.env"].splitlines() if not line.startswith("#"))
    assert env["LISA_LOGIN"] == env["LISA_HOST_KEY_ALIAS"] == "192.168.104.3"
    assert env["LISA_PORTS"] == "'9000 6443'"
    assert env["LISA_BIND"] == "''"                                    # each job derives its own
    assert env["LISA_CHECK"] == "kubernetes.default.svc.cluster.local:6443"
    assert "global-storage.lisa-jcosta global-storage kubernetes.default.svc.cluster.local" in env["LISA_ALIASES"]
    assert files["known_hosts"] == "192.168.104.3 ssh-ed25519 AAAAC3Nza\n"
    assert "HPC_LOGIN_INTERNAL=192.168.104.3" in files["hpc.env"]
    with_mirror = tunnel.job_env(context(tmp_path, mirror=True).settings)
    assert "LISA_BIND=127.77.0.1" in with_mirror and "LISA_PORTS='9000 6443 5000'" in with_mirror


def test_the_report_shows_what_each_check_expected_and_got(tmp_path):
    ctx = context(tmp_path, mirror=False)
    t = suite.select(suite.load_all(), ["00"])[0]
    pod = Pod("native-00-abc", "uid", "interlink-jcosta", SlurmJob("481", "arm", "cn", "COMPLETED"), 2)
    outcome = Outcome("Succeeded", {}, [pod], "interlink-jcosta", "arm",
                      read={"tests/00/result.txt": "HELLO FROM THE GLOBAL STORAGE\n"}.get)
    good = TestRun(t, "native-00-abc", {"status": {"phase": "Succeeded"}}, 75, [pod], evaluate(t.expect, outcome))
    bad = replace(good, checks=evaluate(t.expect, replace(outcome, read={}.get)), diag="interLink's state")
    out = RunFolder(ctx, tmp_path / "results")
    out.add(good)
    out.add(bad)
    report = (out.path / "report.md").read_text()
    assert "1 of 2 tests passed" in report
    assert '| PASS | output tests/00/result.txt | contains "HELLO FROM THE GLOBAL STORAGE" | ' \
           '"HELLO FROM THE GLOBAL STORAGE" |' in report
    assert "| **FAIL** | output tests/00/result.txt |" in report and "no such object" in report
    assert "| native-00-abc | 481 | arm | cn | COMPLETED | 2 s |" in report
    where = (out.path / "where.tsv").read_text().splitlines()[1].split("\t")
    assert where == ["TC00", "native-00-abc", "interlink-jcosta", "481", "arm", "cn", "COMPLETED", "2"]
    assert (out.path / "TC00" / "diag.txt").read_text() == "interLink's state"


def test_how_long_each_job_waited_for_the_tunnel_is_read_from_its_log():
    from lisa.testing.runner import tunnel_seconds
    assert tunnel_seconds("== p / init\nlisa: tunnel ready after 2s (127.4.5.6, through ln01)\n") == 2
    assert tunnel_seconds("interLink: reverse tunnel ready after 68s\n") == 68     # the per-pod tunnel's
    assert tunnel_seconds("(no log: Not Found)\n") is None


def test_the_mirror_reaches_ecr_and_the_private_registry(tmp_path):
    from lisa.components import image_mirror
    ctx = context(tmp_path, mirror=True)
    docs = {d["kind"]: d for d in image_mirror.manifests(ctx.settings)}
    rules = json.loads(docs["ConfigMap"]["data"]["config.json"])["extensions"]["sync"]["registries"]
    where = {r["urls"][0]: r["content"][0].get("destination") for r in rules}
    assert where["https://public.ecr.aws"] == "/public.ecr.aws"
    assert where["https://gitlab.esa.int:4567"] == "/gitlab.esa.int"
    assert rules[-1]["content"][0] == {"prefix": "**"}          # bare names last, from Docker Hub
    assert docs["Secret"]["stringData"] == {"credentials.json": "{}"}


def test_the_mirror_logs_in_with_the_token_and_restarts_when_it_changes(tmp_path):
    from lisa.components import image_mirror
    without = image_mirror.manifests(context(tmp_path, mirror=True).settings)
    env = tmp_path / "s.env"
    env.write_text(env.read_text() + "MIRROR_PRIVATE_USER=jcosta\nMIRROR_PRIVATE_TOKEN=glpat-example\n")
    s = Settings.load(env)
    docs = {d["kind"]: d for d in image_mirror.manifests(s)}
    assert json.loads(docs["Secret"]["stringData"]["credentials.json"]) == {
        "gitlab.esa.int:4567": {"username": "jcosta", "password": "glpat-example"}}
    stamp = lambda ds: next(d for d in ds if d["kind"] == "Deployment")[  # noqa: E731
        "spec"]["template"]["metadata"]["annotations"]["lisa-runner/configuration"]
    assert stamp(without) != stamp(list(docs.values()))


def test_with_the_mirror_every_job_asks_for_its_whole_node_memory(tmp_path):
    """Singularity converts images inside the job; Slurm would kill it at the pod's memory limit."""
    active = "\nEnvironment=SBATCH_MEM_PER_NODE=0\n"
    assert active in sidecar.rendered(context(tmp_path, mirror=True))["lisa-sidecar.service"]
    assert active not in sidecar.rendered(context(tmp_path, mirror=False))["lisa-sidecar.service"]


def test_pods_still_running_after_the_test_are_deleted(tmp_path):
    """Their Slurm jobs would otherwise hold their nodes: a pod whose main never started survives Argo's
    stop, though the workflow is then Failed (TC13 and TC20 on the testbed)."""
    from lisa.testing import runner
    pods = [{"metadata": {"name": "done"}, "status": {"phase": "Succeeded"}},
            {"metadata": {"name": "hung"}, "status": {"phase": "Running"}},
            {"metadata": {"name": "queued"}, "status": {"phase": "Pending"}}]
    assert [p["metadata"]["name"] for p in runner.stuck(pods)] == ["hung", "queued"]
    ctx = context(tmp_path, mirror=True)
    deleted = []
    ctx.cluster.delete = lambda api, kind, name, ns=None: deleted.append((kind, name))
    t = suite.select(suite.load_all(), ["13"])[0]
    r = TestRun(t, "native-13-x", {"status": {"phase": "Failed"}}, diag="state\n")
    runner._release(ctx, r, runner.stuck(pods))
    assert deleted == [("Pod", "hung"), ("Pod", "queued")]
    assert "the workflow is Failed but these pods were still running: deleted (hung, queued)" in r.diag


def test_the_artifact_repository_has_cnes_keys(tmp_path):
    from lisa.components import artifacts
    ctx = context(tmp_path, mirror=True)
    configmap, secret = artifacts.manifests(ctx)
    assert configmap["metadata"]["labels"]["workflows.argoproj.io/configmap-type"] == "Parameter"
    assert configmap["metadata"]["annotations"]["workflows.argoproj.io/default-artifact-repository"] == "localstorage"
    d = configmap["data"]
    endpoint = "global-storage.lisa-jcosta.svc.cluster.local:9000"
    assert yaml.safe_load(d["localstorage"])["s3"]["endpoint"] == endpoint
    assert (d["localstorage-s3-bucket"], d["localstorage-s3-endpoint"], d["localstorage-s3-protocol"]) == \
        ("argo-artifacts", endpoint, "http://")
    assert d["localstorage-globalstoragecache-s3-bucket"] == "argo-artifacts-globalstoragecache"
    assert (d["globalstorage-s3-endpoint"], d["globalstorage-s3-bucket-prefix"]) == (endpoint, "globalstorage-")
    assert d["localstorage-s3-secretname"] == d["globalstorage-s3-secretname"] == secret["metadata"]["name"]


def test_cnes_templates_move_to_our_namespace(tmp_path):
    from lisa import LisaError
    from lisa.components import cnes
    (tmp_path / "cnes").mkdir()
    f = tmp_path / "cnes" / "CommonTemplates.yaml"
    f.write_text("apiVersion: argoproj.io/v1alpha1\nkind: WorkflowTemplate\nmetadata:\n"
                 "  name: common-templates\n  generateName: common-templates-\n  namespace: argo-ddpc-systeam\n"
                 "spec: {templates: []}\n---\nkind: ConfigMap\nmetadata: {name: other}\n")
    env = tmp_path / "s.env"
    ctx = context(tmp_path, mirror=True)
    env.write_text(env.read_text() + f"CNES_DIR={tmp_path}/cnes\nMIRROR_PRIVATE_TOKEN=x\n")
    ctx.settings = Settings.load(env)
    (t,) = cnes.templates(ctx, ("CommonTemplates.yaml",))
    assert [x["metadata"]["name"] for x in cnes.templates(ctx)] == ["common-templates"]   # all files
    # Only the namespace changes: their metadata otherwise as in their file, their spec untouched.
    assert t["metadata"] == {"name": "common-templates", "generateName": "common-templates-",
                             "namespace": "lisa-jcosta"}
    assert t["spec"] == {"templates": []}
    assert cnes.available(ctx.settings)
    assert not cnes.available(context(tmp_path, mirror=True).settings)    # no registry token
    with pytest.raises(LisaError, match="stress-pipeline.yaml"):          # says which file is missing
        cnes.templates(ctx, ("CommonTemplates.yaml", "stress-pipeline.yaml"))


def test_stress_inputs_are_cnes_bytes(tmp_path):
    """The first MiB of CNES's stream (numpy's legacy generator, seed 42427); every input starts with it,
    and the generator returns the file's SHA-256. Checked once against their own script: idefix.h5 and
    asterix.h5 byte-identical (CHANGELOG, 25 Nov 2026)."""
    import hashlib

    from lisa.components import cnes
    sha = cnes.generate(tmp_path / "x.h5", 1 << 20)
    data = (tmp_path / "x.h5").read_bytes()
    assert len(data) == 1 << 20 and sha == hashlib.sha256(data).hexdigest()
    assert cnes.generate(tmp_path / "y.h5", 1 << 20) == sha          # the same bytes every time
    assert max(data) == 254                                            # randint(0, 255): 255 never occurs


def test_the_report_gives_argos_reason_when_a_workflow_fails(tmp_path):
    """TC21's first run ended in Error after 5 s with no pod: the reason is Argo's message."""
    ctx = context(tmp_path, mirror=True)
    t = suite.select(suite.load_all(), ["21"])[0]
    wf = {"status": {"phase": "Error", "message": "workflowtemplates.argoproj.io \"stress-pipeline\" not found"}}
    r = TestRun(t, "native-21-x", wf, 5, [], [])
    out = RunFolder(ctx, tmp_path / "results")
    out.add(r)
    report = (out.path / "report.md").read_text()
    assert 'Argo\'s message: workflowtemplates.argoproj.io "stress-pipeline" not found' in report
    assert TestRun(t, "y", {"status": {"phase": "Succeeded", "message": "x"}}).message == ""


def test_progress_shows_each_step_with_its_slurm_job():
    from lisa.commands.inspect import progress_lines
    wf = {"metadata": {"name": "native-21-x"}, "status": {"phase": "Running", "progress": "6/10", "nodes": {
        "a": {"type": "Pod", "name": "native-21-x.ingestion[0].compute-references", "displayName": "compute-references",
              "phase": "Succeeded", "startedAt": "2026-11-25T16:40:00Z", "finishedAt": "2026-11-25T16:42:05Z"},
        "b": {"type": "Pod", "name": "native-21-x.iterate-stress.stress(0:0)", "displayName": "stress(0:0)",
              "phase": "Pending"},
        "c": {"type": "DAG", "name": "native-21-x", "displayName": "native-21-x"}}}}
    pods = [{"metadata": {"uid": "u1", "annotations": {
        "workflows.argoproj.io/node-name": "native-21-x.ingestion[0].compute-references"}}}]
    lines = progress_lines(wf, pods, {"u1": SlurmJob("2271070", "normal-x86", "cnx081", "COMPLETED")})
    assert lines[0] == "native-21-x  Running  6/10"
    assert "16:40:00     2m05s  Succeeded  compute-references  (Slurm 2271070 COMPLETED on cnx081)" in lines[1]
    assert lines[2].endswith("stress(0:0)  (no Slurm job yet)") and "..." in lines[2]
    assert len(lines) == 3                    # only pods, not the DAG


def test_bench_moves_every_byte_through_each_connection():
    """With a local shell standing in for ssh: n connections at once, each sending and receiving its share."""
    from lisa.commands.inspect import ssh_streams
    for n in (1, 4):
        up, down = ssh_streams(["sh", "-c"], 64, n)
        assert up > 0 and down > 0
    with pytest.raises(Exception, match="ssh failed while sending to the login node"):
        ssh_streams(["sh", "-c", "exit 3"], 8, 2)          # the far end fails: said, not taken as a rate


def test_bench_says_whether_one_connection_or_the_link_is_the_limit():
    from lisa.commands.inspect import verdict
    assert "the limit is the link" in verdict((98.0, 97.0), (101.0, 99.0), 4)          # as one connection
    assert "per connection" in verdict((98.0, 97.0), (310.0, 280.0), 4)
    assert "3.2 times one to the login node" in verdict((98.0, 97.0), (310.0, 280.0), 4)
