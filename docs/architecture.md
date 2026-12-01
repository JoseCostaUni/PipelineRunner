# Architecture: plain Argo workflows on HPC compute nodes without network

![What runs where](diagrams/architecture.png)

## 1. The problem

On Deucalion the login nodes reach the internet, but the compute nodes of the production partitions
(`normal-x86`, `normal-arm`, `large-arm`, GPU) cannot open any connection outside Deucalion. Deucalion's
staff confirmed this on 19 Nov 2026, and a probe job on `normal-x86` showed it.

- **What an Argo pod needs:** its containers must reach the Global Storage (S3) for their artifacts and
  the Kubernetes API to report back. `init` downloads the inputs, `main` runs the scientist's code, and
  `wait` uploads the outputs and reports.
- **What scientists should write:** ordinary Argo workflows with native artifacts, that would run on any
  Kubernetes cluster, with nothing specific to the HPC side.

## 2. The idea: one shared tunnel through the login node

interLink offloads a Kubernetes pod to Slurm. A virtual kubelet on the Kubernetes side passes the pod to
a plugin on the login node (the "sidecar"), which runs it as a Slurm job with Apptainer. The whole pod
(`init`, `main`, `wait`) is that one job. What it lacks on an offline compute node is a way back into the
cluster, and that is the tunnel.

- **What the tunnel gives:** a job on a compute node opens connections back into the cluster, to the
  Kubernetes API, the Global Storage, or any service it names, through the login node.
- **How:** one SSH connection from the cluster to the login node binds, with `ssh -R`, one Unix socket per
  service there. Every job connects to those sockets itself, with `ssh -L` over the HPC system's own
  network (a compute node reaches the login node, though nothing outside), and puts interLink's relay in
  front of them. Nothing is set up per pod on the Kubernetes side, and no byte goes through Slurm.
- **What the site must allow:** SSH to the login node (interLink needs it anyway), `ssh -R` for the
  account (Deucalion enabled it in Nov 2026; the tunnel only binds Unix sockets with it, but OpenSSH
  checks those against remote forwarding as a whole), `ssh` from the compute nodes to the login node, and
  `python3` on the compute nodes.
- **The result:** Argo's standard executor runs whole on the compute node, as on any Kubernetes node.
  Neither Argo nor interLink is modified: the tunnel is configuration of both (an annotation every pod
  gets from Argo's `workflowDefaults`) plus a Deployment in the cluster.

**What it replaced.** Until 30 Nov 2026 the runner used interLink 0.6.3's own reverse tunnel (PR #577, tag
`per-pod-tunnel`): for every pod a shadow pod logged in to the login node, waited for the job, started a
user-space `sshd` in it with `srun --overlap` and bound the sockets through it. That set-up took 69 to 99 s
in every pod on Deucalion (13 of TC21's 27 minutes), and every byte went through `srun`'s stdin and stdout,
which interLink itself calls "a last resort: lower throughput". The relay and the `/etc/hosts` mapping in
the job are interLink's, unchanged; only what fills the pod's sockets differs. Section 2.4 compares the two.

### 2.1 What runs where

```mermaid
flowchart LR
  subgraph K8S["Ulisses: Kubernetes, as your user"]
    ARGO["Argo controller"]
    VK["interLink virtual kubelet<br/>(virtual node)"]
    API["interLink API"]
    TUN["the tunnel: one Deployment,<br/>one ssh connection"]
    GS[("Global Storage<br/>MinIO, Service global-storage")]
    MIR[("image mirror<br/>(IMAGE_MIRROR=on)")]
    ARGO -- "pods, via workflowDefaults" --> VK --> API
    TUN --> GS
    TUN --> MIR
  end
  subgraph LOGIN["Deucalion login node, as HPC_USER"]
    SC["Slurm plugin 0.6.3 (sidecar)<br/>user service lisa-sidecar"]
    FIX["subpath-fix/sbatch"]
    SOCKS[("tunnel/&lt;port&gt;.sock<br/>one Unix socket per service")]
    SC --> FIX
  end
  subgraph CN["Compute node, no network out of Deucalion"]
    JOB["Slurm job: pre-exec (ssh -L, relay)<br/>init, main, wait (Apptainer)"]
  end
  API -- "ssh -L tunnel" --> SC
  FIX -- "sbatch" --> JOB
  TUN -- "ssh -R, binds the sockets" --> SOCKS
  JOB -- "ssh -L over Deucalion's network" --> SOCKS
```

- **Ulisses:** interLink's API and virtual kubelet, and the SSH tunnel to the sidecar, as three
  processes of yours (`<LISA_HOME>`, default `~/lisa-runner`), each restarted if it exits. They are not
  systemd services, which without root would stop at logout. The tunnel is a Deployment in the virtual
  node's namespace (`lisa-tunnel`), which Kubernetes restarts. Each person has their own virtual node,
  namespace and ports. Argo is installed once.
- **Deucalion:** the Slurm plugin as a user service. Without linger (Deucalion does not allow it), it
  runs while you have a session on the login node, and the SSH tunnel from Ulisses is one. In
  `HPC_PROJECT_ROOT/tunnel/` (private): the tunnel's sockets, the script every job sources, interLink's
  relay, and the key the jobs log in with.
- **The Global Storage:** an S3 endpoint Ulisses reaches, or a MinIO of ours in the cluster
  (`GS_ENDPOINT=cluster`). The jobs reach it through the tunnel either way.

**The tunnel and the relay, what each one is** (the drawing marks them with the pod icon and the Python
logo):
- **The tunnel is a pod:** one Kubernetes pod in the cluster (Deployment `lisa-tunnel`, one replica), whose
  only process is OpenSSH's `ssh -R` to the login node. One for every job, started by `make up`.
  *Before (per-pod tunnel):* also pods, but one per offloaded pod: the shadow pods interLink's virtual
  kubelet made in a namespace of their own.
- **The relay is a Python program, and interLink's:** its `reverse-relay.py` from interLink 0.6.3, vendored
  unchanged as `runner/hpc/tunnel/relay.py`, which each job runs with `python3` on the compute node.
  *Before:* the same program, which interLink's virtual kubelet put in each pod's pre-exec; now our pre-exec
  starts it. What changed is what is behind it: the job's own `ssh -L` to the login node, instead of an
  `sshd` that a shadow pod started in the job with `srun --overlap`.

### 2.2 How one pod runs

```mermaid
sequenceDiagram
  autonumber
  participant A as Argo
  participant V as virtual kubelet + interLink API
  participant P as Slurm plugin (login node)
  participant L as login node's sshd
  participant J as Slurm job (compute node)
  participant T as the tunnel (Ulisses)
  participant G as Global Storage / K8s API
  Note over T,L: once, at 'make up': ssh -R binds tunnel/<port>.sock on the login node
  A->>V: a step's pod (nodeSelector: the virtual node; annotation pre-exec)
  V->>P: create the pod (over the ssh -L tunnel)
  P->>J: sbatch (through the subPath fix): pre-exec, then init, main and wait
  J->>J: hosts file, address 127.a.b.c for the pod's names
  J->>L: ssh -L, the pod's sockets to tunnel/<port>.sock (jobs' key)
  J->>J: interLink's relay on 127.a.b.c, in front of the pod's sockets
  J->>G: the Kubernetes API answers through the whole path
  J->>J: "lisa: tunnel ready after n s"
  J->>G: init downloads the inputs (relay, ssh -L, login node, tunnel)
  J->>J: main runs the scientist's code
  J->>G: wait uploads the outputs, reports to the API
  P->>V: the job's status
  V->>A: the pod's status
```

1. **The whole pod is one Slurm job,** with `init`, `main` and `wait` in it.
2. **Every pod gets the tunnel's end in its job.** Argo's `workflowDefaults` give every pod the Slurm
   plugin's annotation `slurm-job.vk.io/pre-exec: source <HPC_PROJECT_ROOT>/tunnel/pre-exec.sh`, and the
   plugin writes that line into the job script, before the containers
   (`runner/hpc/tunnel/pre-exec.sh`).
3. **A relay holds the pod's names.** The job maps the names the pods reach (the Global Storage's Service
   name, `kubernetes.default.svc.cluster.local`, the mirror, `EXTRA_FORWARDS`) to a loopback address of
   the pod in the containers' `/etc/hosts`, and starts interLink's relay there (`python3`), which accepts
   only the job's user, in front of one Unix socket per service in the pod's private folder (the plugin's
   `SocketDirRoot`). This is what interLink's reverse tunnel did in the job, with its code.
4. **The job connects to the login node.** One `ssh -N -L` from the compute node to the login node, over
   Deucalion's own network, binds the pod's sockets and joins each to the tunnel's socket for that
   service on the login node. It logs in with a key only for the jobs, which may only forward
   (`restrict,port-forwarding,command="/bin/false"` in `authorized_keys`, `from=` the compute nodes), and
   checks the login node's host keys pinned on the Kubernetes side. It is started again if it drops.
5. **The tunnel joins them to the cluster.** Its one SSH connection, made once by a Deployment in the
   cluster, binds those sockets on the login node with `ssh -R`, and dials each service by its name in
   the cluster, as interLink's shadow pods did.
6. **The job waits until the Kubernetes API answers** through all of it (a second or two), then the
   containers start. If the tunnel is not up, the job fails after 5 minutes and says so.

So nothing on the compute node connects outside Deucalion, and no TCP port is opened on the login node:
the sockets there are private to the account (a 0700 folder). What goes through the shared file system
is the plugin's usual bookkeeping: the job script, the containers' settings, their output and exit codes,
and the pod's emptyDirs.

### 2.3 The data path

```mermaid
flowchart LR
  C["container in the job<br/>(init / main / wait)"] -- "name from /etc/hosts" --> R["relay<br/>loopback address"]
  R --> U["Unix socket<br/>(the pod's folder)"] --> S1["ssh -L<br/>in the job"]
  S1 -- "SSH over Deucalion's network" --> L["login node's sshd<br/>tunnel/&lt;port&gt;.sock"]
  L -- "the tunnel's SSH" --> T["the tunnel<br/>on Ulisses"]
  T --> E["the endpoint:<br/>Global Storage, API, mirror, EXTRA_FORWARDS"]
```

Two SSH hops: the compute node to the login node inside Deucalion, and the login node to Ulisses, which
every job shares. `make bench` measures the second on its own, and Slurm's I/O forwarding (the per-pod
tunnel's path) for comparison ([results](results.md)).

### 2.4 Against the per-pod tunnel

| | per-pod tunnel (interLink 0.6.3's, until 30 Nov 2026) | shared tunnel (now) |
|---|---|---|
| Set up | for every pod: a shadow pod, SSH to the login node, `squeue` until the job runs, `srun --overlap`, a user-space `sshd`, `ssh -R` | once: one SSH connection with `ssh -R`; each job one `ssh -L` |
| Set-up time per pod | 69 to 99 s on Deucalion (TC21) | about a second, the time of one SSH login (measured: [results](results.md)) |
| Data between the job and the login node | `srun`'s stdin and stdout (Slurm's I/O forwarding) | SSH over Deucalion's network |
| Data between the login node and Ulisses | one SSH session per pod | one SSH connection for all |
| On the login node, per running pod | an SSH session and an `srun` (of the 150 processes a user may run) | one `sshd` session |
| On the Kubernetes side, per pod | a shadow pod in its own namespace | nothing |
| What the site must allow | `srun --overlap`, `sshd` on the compute nodes | `ssh -R` for the account; `ssh` from the compute nodes to the login node |
| Code of ours in the job | none (interLink's pre-exec) | `pre-exec.sh`, about 70 lines of bash around interLink's relay |

### 2.5 Against Isabel's reverse port forward

Her branch `reverse-port-forward` of
[STAR-PORT/lisa-pipeline-runner](https://github.com/STAR-PORT/lisa-pipeline-runner/tree/reverse-port-forward)
(24 to 27 Nov 2026, read on 1 Dec) has the same core: one SSH connection from the Kubernetes side with
`ssh -R`, and a relay. What differs is where the relay is, and who can reach it.

| | hers | ours (shared tunnel) |
|---|---|---|
| The relay | one, on the login node, listening on its internal address (`10.1.0.2:19001`, `:19002`) | one per job, on the compute node's loopback |
| How a job reaches it | plain TCP over Deucalion's network | its own `ssh -L` to the login node, with a key that may only forward |
| Who else can reach the S3 and the Kubernetes API | anyone on Deucalion's internal network, and any login-node user through the forwards' loopback ports | no one: Unix sockets only our user can open, and a relay that accepts only the job's user |
| Encryption inside Deucalion | none | SSH |
| Set-up per job | none | 1 to 2 s |
| Images | zot on the login node, from Docker Hub over the login node's internet (not through the link) | zot in the cluster, through the tunnel; any registry, with the private one's token kept in the cluster |
| Workflows | every offloaded template carries the node selector, tolerations, Slurm flags, a `podSpecPatch` (host aliases, the API's address and port in `init`, `main` and `wait`) and an artifact repository for the HPC side | unchanged: `workflowDefaults` add all of it; CNES's pipeline runs as it is (TC21) |
| On the login node, besides the plugin | two services (the relay, zot) | none |
| Kubernetes side | root on the host; one user per cluster | no root; a virtual node, namespace and ports per person |
| interLink | 0.6.1, whose plugin reports failed jobs as successful (fixed in 0.6.3) | 0.6.3 |
| Throughput | not measured: one encryption hop fewer, and on Ulisses the same 1 Gbit/s ceiling | 83 MiB/s for Argo's transfers, against a ceiling of about 98 ([results](results.md)) |

So the two perform about the same: the data's ceiling is the Kubernetes side's link for both, and a step's
fixed costs (Slurm, interLink, Argo) are the same. Hers is simpler and its first pull of an image skips the
link; ours keeps the services closed to other users and the workflows unchanged. Her
`sbatch-subpath-fix` is this repository's `runner/hpc/subpath-fix/sbatch`.

## 3. What is configuration, and what is ours

Almost everything is configuration of Argo, interLink and the Slurm plugin. It lives in `runner/`,
filled in from `settings/<site>.env` by `lisa`:

| File | What it sets, and why |
|---|---|
| `runner/cluster/interlink/VirtualKubeletConfig.yaml` | No `Network` block, so interLink makes no shadow pods. The API at `kubernetes.default.svc.cluster.local:6443`, because the job's unprivileged relay cannot bind port 443 |
| `runner/cluster/interlink/InterLinkConfig.yaml` | interLink's API: a Unix socket to the virtual kubelet, the sidecar through the SSH tunnel's local port |
| `runner/cluster/tunnel/` | The tunnel's end in the cluster: a Deployment of one replica (`tunnel.yaml`) running `tunnel.sh`, one `ssh -R` per service as a Unix socket in `HPC_PROJECT_ROOT/tunnel/` on the login node; the SSH key it logs in with (a Secret) and the login node's pinned host keys (a ConfigMap), in `credentials.yaml` |
| `runner/cluster/workflow-defaults.yaml` | Argo's `workflowDefaults` while offload is on: every pod to the virtual node, the Slurm account and partition, and the plugin's `slurm-job.vk.io/pre-exec`, which sources the tunnel's end in the job. This is what keeps the workflows plain Argo |
| `runner/cluster/artifact-repository.yaml` | The Global Storage as the default artifact repository, under its Service name: the tunnel maps names, not IP addresses. In the key layout of CNES's PipelineRunner (their Helm chart), so their pipelines and common templates run unchanged: in their terms, our Global Storage is their LocalStorage, and their GlobalStorage is buckets `GS_GLOBAL_PREFIX*` on the same endpoint |
| `runner/cluster/platform-config-map.yaml` | What CNES's common templates read about the platform: image prefixes (`registry` empty, `registry_sys` the private registry as the image mirror serves it) |
| `runner/cluster/global-storage/` | That Service name, for a Global Storage outside the cluster (at an IP address or a host name). For trials, the tool can run a MinIO of its own under that name (`cli/manifests/minio.yaml`) |
| `runner/cluster/image-mirror.yaml` | The image mirror (section 4) |
| `runner/hpc/SlurmConfig.yaml` | The plugin: `SocketDirRoot`; `CommandPrefix: ""`; `--no-eval` (Apptainer would evaluate every environment value a second time and corrupt `ARGO_TEMPLATE`); `--contain` (a private `/tmp` per container, as in Kubernetes); `ImagePrefix`; a fixed node capacity (`resources.sh`: plugin 0.6.3 reports the free memory it sees, which fell below one pod's request and left pods `Pending`) |
| `runner/hpc/lisa-sidecar.service` | The plugin as a user service |
| `runner/hpc/tunnel/` | The tunnel's end in every job: `pre-exec.sh`, which each job sources (section 2.2), and interLink 0.6.3's relay (`relay.py`, unchanged, Apache 2.0). `hpc.sh install` puts them in `HPC_PROJECT_ROOT/tunnel/` with `tunnel.env` (filled in by `lisa`), the login node's pinned host keys, and the jobs' key, which it authorizes in `~/.ssh/authorized_keys` to forward only |

**Two pieces of code are ours on the HPC side.** The tunnel's end in the jobs (above, section 2.2): about
70 lines of bash, around interLink's relay, doing in each job what interLink's reverse tunnel did with a
shadow pod. And `runner/hpc/subpath-fix/sbatch`, set as the plugin's `sbatch`:
- **The gap:** the plugin ignores `subPath` on emptyDir volumes, and Argo mounts every input artifact
  that way (`input-artifacts`, `subPath: <artifact name>`). Without the fix, `main` finds a folder where
  it expects a file.
- **What it does:** it rewrites those binds in the job script, then calls the real `sbatch`.
- **No configuration avoids it:** Argo's controller hard-codes this mount.
- **The fix belongs in the plugin:** `upstream.patch` next to it, 9 lines with a unit test. The plugin's
  `main` still had the gap on 24 Nov 2026. Once a fix is released, the wrapper is gone.

## 4. Any image: the image mirror

Compute nodes cannot pull images. With `IMAGE_MIRROR=off` (the default), every image a pod names is
built beforehand on the login node (`IMAGES`). With `IMAGE_MIRROR=on`, a workflow names any image:

```mermaid
flowchart LR
  subgraph off["IMAGE_MIRROR=off"]
    L1["login node: hpc.sh images<br/>build + mksquashfs -processors 4"] --> F1[("HPC_PROJECT_ROOT/images")] --> J1["job runs the file"]
  end
  subgraph on["IMAGE_MIRROR=on (experimental)"]
    Z["zot in the cluster<br/>fetches on demand"] -- "tunnel, relay at 127.77.0.1:5000" --> J2["job's Singularity pulls<br/>and converts on the compute node"]
  end
```

- **The mirror:** zot in the cluster, which fetches each image from its registry (Docker Hub, quay.io,
  ghcr.io, public.ecr.aws) and keeps it. Bare names go to Docker Hub, as Kubernetes reads them.
- **One private registry:** ESA's GitLab (`MIRROR_PRIVATE_REGISTRY`, default `gitlab.esa.int:4567`), which
  the mirror logs in to with a token of yours (`read_registry` only) kept in a Secret in the cluster; it
  never reaches the login node. Its images are named without the port (`gitlab.esa.int/<path>:<tag>`),
  because a name behind the mirror's own address cannot hold a second one. CNES's pipelines take their
  image prefixes from their `platform-config-map`, so that is platform configuration too.
- **Reached through the tunnel:** every pod gets a forward to it, and the plugin's `ImagePrefix` is
  `docker://127.77.0.1:5000/` (with `--no-https`).
- **Platform configuration, not the workflow's:** test TC12 names `busybox:1.37` and nothing else.
- **The cost of a fixed address.** Singularity pulls before the container exists, where the tunnel's
  names do not resolve, so every pod's relay takes the same address (`MIRROR_BIND`, in `tunnel.env`). Two
  pods must then not share a node: each asks for a whole node (`--exclusive`). And Slurm must end a
  job's relay with the job (`proctrack/cgroup`); under `proctrack/linuxproc` (the testbed's until 25 Nov
  2026) a finished job's relay held the address for the next job. Deucalion meets both: it uses
  `proctrack/cgroup`, and `normal-x86` gives every job a whole node anyway (`OverSubscribe=EXCLUSIVE`).
- **Each job then takes all of its node's memory.** Singularity converts a new image inside the job, and
  Slurm kills it at the job's memory, which the plugin takes from the pod's limit (TC13 on Deucalion:
  `OUT_OF_MEMORY` at 256Mi). So with the mirror the sidecar runs with `SBATCH_MEM_PER_NODE=0`: the pods'
  limits are requested, no longer enforced. On `normal-x86` the node is the job's anyway.
- **The clean fix is in the plugin:** an image prefix per pod, at that pod's own relay address (which
  every job already derives from its UID). That removes the fixed address and `--exclusive`.
- **Status:** off by default until it has run on Deucalion. On the testbed it passed TC00 and TC12,
  and failed TC05 under `proctrack/linuxproc`; the testbed now uses `proctrack/cgroup`
  ([results](results.md)).

## 5. The tool

`lisa` (`cli/lisa/`, Python) is what puts `runner/` in place and tests it. It is not part of the runner:
it is how we deploy it as one user on a shared cluster (interLink as processes of ours, Argo installed
if missing, and from `cli/manifests/` a MinIO for trials and the tests' namespace), run the acceptance
suite, and collect evidence. A site would deploy `runner/` its own way ([open problems](open-problems.md),
next steps). It is organised so that only the adapters talk to the outside, and the rest reads as what
it does:

```mermaid
flowchart TB
  MAIN["main.py: the commands"] --> CMD["commands/<br/>lifecycle (setup, up, down, restore), inspect (check, bench, status),<br/>test, evidence"]
  CMD --> COMP["components/: one per part of the runner<br/>argo, offload, artifacts, global_storage, image_mirror,<br/>interlink, tunnel, sidecar, cnes"]
  CMD --> TEST["testing/: suite, expect, runner, report"]
  TEST --> COMP
  COMP --> TPL["templates.py: fills in runner/"]
  COMP --> AD["adapters/: kube (Kubernetes API), storage (S3),<br/>hpc (the login node over SSH), web, processes"]
  AD -. "SSH" .-> HPCSH["hpc.sh on the login node"]
```

- **Kubernetes and Argo** through the API (the official Python client), not `kubectl` or `argo`.
- **The Global Storage** through S3 (`boto3`), not `mc`.
- **The login node** over SSH (`paramiko`). It has no Python, so what runs there is `cli/hpc.sh`, in
  bash. Its host keys are pinned on first contact, and every later connection, the tunnel's and the
  jobs' too, is checked against them.
- **Dependencies** are pinned in `uv.lock`, and `uv` brings them without root.

**The tests** (`tests/NN-name/`) are plain Argo workflows, each with an `expect.yaml` saying what it must
produce. Every test is also checked for where it ran: each step pod was on the virtual node and is a
Slurm job in the partition, so no test passes on Argo's word alone. The tool's own tests
(`cli/tests/`, `make unit`) check that each test fails on a run that did not do its work.

## 6. Known limits

- **One SSH connection carries every job's data** between the login node and the cluster. Several pods
  transferring at once share it (one TCP stream, one cipher on each end). If that saturates, more than
  one tunnel can split the jobs between them.
- **The login node is a single point.** The sidecar, the tunnel's sockets and every job's `ssh -L` are on
  one login node (`HPC_LOGIN_HOST`). If it restarts, the tunnel comes back on its own (Kubernetes restarts
  it, and it clears its stale sockets first), but running jobs lose their connections.
- **The SSH key sits in Kubernetes.** The tunnel logs in with a private key kept in a Secret. A key for
  the tunnel only, restricted on the site, would be better. `make restore` deletes the Secret. The jobs'
  own key stays on the site and may only forward.
- **Site requirements:** `ssh -R` for the account (in OpenSSH, `AllowTcpForwarding` must allow remote
  forwards even for the Unix sockets the tunnel binds); `ssh` from the compute nodes to the
  login node, and its sshd reachable there; `python3` (3.6 or newer; Deucalion has 3.6.8) on the compute
  nodes; `curl` there is used if present (the job then checks the whole path before its containers).
- **The 150-process limit.** Each running pod keeps one `sshd` session on the login node, where a user may
  run 150 processes and threads in all, the sidecar and the tunnel included.
- **A workflow that sets its own `slurm-job.vk.io/pre-exec`** replaces the one from `workflowDefaults`, and
  its pods then have no tunnel.
- **HTTPS would need a matching certificate.** The Global Storage is reached through a Service name, so
  over HTTPS its certificate would have to be valid for that name (plain HTTP here).
- **Images:** built beforehand, or the image mirror with its costs (section 4).
- **An image must exist for the compute node's architecture.** Images built beforehand take the login
  node's (x86 on Deucalion); with the mirror, Singularity picks the compute node's platform from the
  image's index. So x86-only images, such as ESA's reference scanner (`linux/amd64` only), run on
  `normal-x86` but not on Deucalion's ARM partitions, nor on the testbed, whose VMs are `aarch64`
  (Apple Silicon).
- **One account per deployment.** All jobs share one Deucalion account, and job folders hold the pods'
  artifact keys and service-account tokens while they run.
- **Argo's `workflowDefaults` are global.** While offload is on, every workflow of that Argo goes to
  Deucalion.
- **The Slurm plugin's 0.6.3 release binary** panics on every pod deletion (a nil pointer that the tag's
  source already guards). The pod is deleted, but an empty job folder stays.
