# Open problems, and what to do next

Where the work stands, for the next working session. Updated 30 Nov 2026. The why of every past change
is in the [CHANGELOG](CHANGELOG.md).

## Where it stands

- **The whole suite passes on Deucalion** with the restructured code: TC00 to TC11 (`20261125-114031`),
  every step a Slurm job on `normal-x86`, an offline partition, from Ulisses, as our own accounts.
- **Any image, through the image mirror, on Deucalion:** TC00, TC05 and TC12 (`20261125-132221`), and
  TC13, an image from ESA's private registry with a token (`20261125-150457`).
- **CNES's stress pipeline runs unchanged on Deucalion,** end to end with 1 GiB (TC21, `20261125-165404`):
  ingest from the GlobalStorage, a stress module, the final output, the dispatch back.
- **Measured on that run** ([results](results.md), "Through the tunnel"): the tunnel takes 69 to 99 s to
  come up in each pod, and carries 42 to 73 MiB/s for a pod's transfers. At 1 GiB the time is the
  per-pod overhead (13 of 27 minutes were tunnels coming up); at hundreds of GB it would be the bandwidth
  (500 GB is 2 to 3.5 hours each time it crosses the tunnel).
- **30 Nov 2026: the shared tunnel on Deucalion.** TC21 passes in 13m43s (`20261130-160109`): the
  tunnel's set-up is 1 to 2 s per pod, and transfers reach 64 to 83 MiB/s. The rest of each step did not
  change (about 50 s per step that is neither data nor work). `make bench`: the link between Ulisses and
  Deucalion carries about 98 MiB/s, through one SSH connection, four, or two login nodes at once: Ulisses's
  only network port is 1 Gbit/s. More tunnels would help only traffic both ways at once (78 to 90 MiB/s
  each way);
  `srun` on its own carries 107 ([results](results.md), "TC21 on Deucalion, per-pod tunnel against shared
  tunnel").

## Next steps, in order

Written on 30 Nov 2026 as plans to implement, from what TC21 and `make bench` measured that day. Every
item is meant for any EuroHPC site, not Deucalion alone: where it depends on the site, it says what to
ask the site for. What each step of TC21 costs today (`20261130-160109`, [results](results.md)):

| Per step (9 in TC21) | Seconds | Where it comes from |
|---|---|---|
| In the job, before any work | about 25 (`touch`: init container 17, main and wait 7) | to find out: item 2 |
| interLink reporting the job's end | 11 to 19 | virtual kubelet polls every 5 s, the plugin answers from a 10 s cache: item 4 |
| Argo between steps | 10 | the workflow controller: item 4 |
| Slurm's queue and start | 2 to 4 | the partition was free; a reservation keeps it so in trials |
| Data through the tunnel | 12 to 33 for 1 GiB | 64 to 83 MiB/s, under a link of about 98 MiB/s: item 5 |
| The module's own writes to its emptyDir | up to 114 for 1 GiB | `/home` (NFS) at 9 to 31 MB/s: item 3 |

![CNES's data lifecycle today, and the proposal](diagrams/data-lifecycle.png)

### 1. Run the bookkeeping steps in the cluster: offload per step

**Why.** Offload is all or nothing: Argo's `workflowDefaults` send every pod to the virtual node. Of
TC21's nine pods only the stress module (template `stress-my-dcc`) and perhaps the output creation
(`create-output-global`) are module work. The ingest (five pods from CNES's `common-templates`:
`compute-references`, `cachecheck`, `cachecopy`, `touch`, `stream`), the iteration counter and the
dispatch only move or check data between two storages that are both in the cluster. Each pays the fixed
cost of an offloaded step (about 40 to 50 s), and the ingest copy and the dispatch also cross the link
twice for nothing (down to the compute node and back). Bastien's own model says it: "Ingest and dispatch
cannot be performed on the compute nodes". Estimate, not measured: TC21 from 13.7 to about 5 minutes.

**Design.** Decide per pod, when it is created, so that CNES's templates stay as they are:
- `workflowDefaults` keep only what is harmless on any node: the Slurm annotations
  (`slurm-job.vk.io/flags`, `slurm-job.vk.io/pre-exec`), which a real kubelet ignores. The `nodeSelector`
  and the toleration move to a mutating admission rule, applied only to the pods that should go to the
  HPC side.
- Which pods: to decide with Bastien, since it becomes the interface between CNES's pipelines and any
  DCC. In order of preference:
  - (a) **opt in, by a label** the pipeline puts on its HPC templates (e.g. `metadata.labels:
    lisa-runner/run-on: hpc`): explicit, one line per module template, and readable by any site. Their
    template is already called `stress-my-dcc`, so they have the notion;
  - (b) **opt out by origin:** pods of templates from `common-templates` stay in the cluster, the rest
    go. No change to their files, but it relies on what Argo puts on a pod: look first (`kubectl get pod
    -o yaml` of a TC21 pod: labels, annotations, `ARGO_TEMPLATE`);
  - (c) by image (system steps use `registry_sys`): fragile, last.
- The mechanism: Kubernetes' own `MutatingAdmissionPolicy` (CEL, no extra controller) if the cluster
  has it (check its API on Ulisses, Kubernetes 1.35, and whether a feature gate is needed); otherwise
  Kyverno (one more controller to install). Scoped to `ARGO_NAMESPACE`, so Gustavo's workflows are not
  touched, which also solves "Argo's `workflowDefaults` are global" (open issues).
- Nothing changes for the pods that stay in the cluster: the artifact repository's endpoint is the
  Global Storage's Service name, which resolves in the cluster as it does through the tunnel.

**Work.**
1. On Ulisses, read a TC21 pod's metadata; write down what (a) and (b) would match.
2. Ask Bastien which rule; propose (a), with the measurements.
3. `runner/cluster/offload-policy.yaml` (new): the policy and its binding, filled in like the other
   templates. `cli/lisa/components/offload.py`: `on` applies it and the reduced `workflowDefaults`,
   `off` removes both; `state` reports both. A setting `OFFLOAD=all|marked` (default `all` until (a) or (b)
   is agreed), so the current behaviour stays available.
4. `make check`: the admission API is there, and we may create policies (cluster-admin).
5. The tests' `where` check becomes per step: `expect.yaml` gets `run-on: {<step>: hpc|cluster}`
   (default `hpc`), and `testing/expect.py` checks a `cluster` step ran on a real node, with no Slurm job.
6. TC22 (new): two steps, one marked; checks each ran where it should, and that the data reached both.
7. TC21's `expect.yaml`: ingest, counter and dispatch on `cluster`, the module on `hpc`.

**Verify.** `make unit`; the testbed: TC22, then the suite (unmarked tests, `OFFLOAD=all`); Deucalion:
TC21 against `20261130-160109` (total, pods on each side, data crossings in the logs).

**Open.** Whether CNES wants ingest and dispatch in the cluster or at the DCC (item 5 moves the
LocalStorage into the HPC site; then they would run where both storages are reachable).

### 2. Find, then cut, the 25 s a step spends in its job before working

**Why.** In TC21 a step that does nothing (`touch`) spent 25 s in its job: its init container 17 s, then
main and wait 7 s. Nine steps: almost 4 minutes.

**Find first** (one evening on Deucalion, then the testbed to check the fix):
1. TC00 with `IMAGE_MIRROR=off` (images as files on the shared FS) against `on` (Singularity resolves
   `docker://127.77.0.1:5000/...` through the tunnel, the image already converted in its cache), same day.
2. A probe job (`hpc.sh bench` grows a part): timed `singularity exec <image> true`, ten times each, for
   the mirror's URI, the cached SIF by path, and an image file on the parallel FS; and the same with
   `--contain` and our binds, as the plugin calls it.
3. The plugin's `job.sh` for TC00, read line by line for waits (`waitFileExist` and the like) and the
   timestamps in its `job.out`.
4. Argo's executor at debug level for one step (its API calls go through the tunnel, one link's round
   trip each).

**Fix, by what is found:**
- **The image lookup:** convert each image once, on the login node, into the images folder, and run
  files by path, whatever `IMAGE_MIRROR` says: the mirror still fetches (any registry, ESA's token in
  the cluster), the login node converts (`hpc.sh images`, already with `mksquashfs -processors 4` for the
  login node's process limit), the jobs never pull. `lisa` lists the images a run needs from the
  workflow and the WorkflowTemplates it names, before submitting. This also removes the fixed relay
  address, `--exclusive` and `SBATCH_MEM_PER_NODE=0` (item 10 then needs nothing), and it works on any
  site with Apptainer.
- **Reading the image:** the images on the parallel FS (item 3).
- **Argo's executor:** little to do; note it.

**Verify.** The probe's numbers before and after; `where.tsv` and `sacct` for TC00 and TC21: the time in
the job for a step that does nothing (aim: under 10 s).

### 3. The runner's folder on the site's parallel file system

**Why.** The job folders, and with them every pod's emptyDirs, are under `HPC_PROJECT_ROOT`, on
Deucalion `/home` (NFS) because `/projects` was full. A step's own write of 1 GiB there ran at 31 MB/s on
25 Nov and 8.9 MB/s on 30 Nov (`create-output-global`: 114 s). The emptyDirs are only used inside the
job, on one node.

**Work.**
1. `make bench` measures it: a job writes and reads 1 GiB under `HPC_PROJECT_ROOT`, in the site's
   scratch, and in the node's local `/tmp` (`hpc.sh bench`).
2. The rule for any site, in `settings/*.env.example` and `docs/operations.md`: `HPC_PROJECT_ROOT` on
   the parallel scratch file system (Lustre or GPFS on EuroHPC machines), never on home. Its limits
   stay: at most 74 characters, private (0700), and the scratch's purge policy (job folders are short-lived;
   the images folder is not: keep it where it is not purged, or rebuild it).
3. On Deucalion: ask António for scratch or a `/projects` allocation (also for item 5).
4. Node-local emptyDirs: read the plugin for an option that puts emptyDirs elsewhere than the job folder
   (`prepare.go`, `mountData`). If there is none, propose one upstream (an `EmptyDirRoot`, e.g. the job's
   `$TMPDIR`), rather than rewriting binds in our `sbatch` wrapper.

**Verify.** `make bench`'s numbers; TC21's `create-output-global` step.

### 4. The fixed costs outside the job: Argo's 10 s, interLink's 5 + 10 s

**Argo.** Between two steps the controller waits 10 s: its `DEFAULT_REQUEUE_TIME` environment variable
(check on the testbed first that it is this, by setting it to 2 s and timing TC09). It is set on the
workflow controller's Deployment in namespace `argo`, so for the whole Argo: on Ulisses only with
Gustavo's agreement (or once item 1 lets us run our own controller). `lisa up` would set it and keep the
previous value, `lisa down` put it back, as `workflowDefaults` are. Gain: about 8 s per step.

**interLink.** A job's end reaches Argo 11 to 19 s late: the virtual kubelet polls the plugin every 5 s
(`statusLoopInterval`, `pkg/virtualkubelet/virtualkubelet.go`) and the plugin answers from a cache kept
10 s (`statusCacheTTL`, `pkg/slurm/status_cache.go`). Both are constants. A PR to each project making
them settings, with our measurements as the reason; the cache protects the site's Slurm from many
`squeue` calls, so propose them as settings with today's defaults, not as new defaults. Gain: up to about
10 s per step, at sites that choose it.

### 5. Keep the data inside the HPC site (a proposal to CNES, not their model)

**Why.** Every stage-in and stage-out crosses between the cluster and the HPC site. The link between
Ulisses and Deucalion carries about 98 MiB/s, through one SSH connection or four (`make bench`, 30 Nov),
and through two login nodes at once (1 Dec): no tunnel design carries more. The cap is Ulisses's only
network port, 1 Gbit/s; a Kubernetes side with a faster card would raise it, but not past what the sites'
links carry. 500 GB is about 85 minutes each time it crosses.

**CNES's position** (meeting of 9 Nov 2026, ESA's minutes "Portugal activities status - Interlink on
EuroHPC"):
- The DCC's LocalStorage is an S3 bucket. Bastien's first proposed improvement was to "deploy a second cloud
  bucket to act as a DCC LocalStorage", with the ingest copying into it from the GlobalStorage.
- Pods only stage data in and out between that LocalStorage and their ephemeral storage (on Deucalion, a
  folder on the shared file system), or stream it. Bastien and Hugo: "Algorithm cannot rely on a shared
  posix filesystem availability."
- Left open: Marco questioned copying the same files to many pods, and Hugo was to schedule a meeting on
  the data lifecycle.

So their model is an S3 LocalStorage, a cloud bucket in Bastien's words, that pods stage data in and out
of. The minutes do not say where that bucket must be: not that it must be the cluster's, nor that it may
not be in the HPC site. Until 1 Dec these documents said CNES's lifecycle puts it next to the compute
nodes ("as in CNES's own data lifecycle"), which was our inference. This item is a proposal to bring to
that meeting, with the measurements: an S3 LocalStorage inside the HPC site keeps their stage-in and
stage-out model, and changes only where the bucket is. If it stays outside, the ceiling stays the link's,
and what raises it is the Kubernetes side's network.

**Design.** A LocalStorage (S3) inside the HPC site, reached by the compute nodes over the site's
network; the tunnel then carries control only (the Kubernetes API, status, logs). For the offloaded steps
the artifact repository's endpoint becomes that S3 (configuration: `runner/cluster/artifact-repository.yaml`,
or a second named repository the offloaded templates use). Ingest and dispatch run where both storages are
reachable: on the HPC side that is the login node (it has internet), or a transfer node where a site has
one. As a requirement any DCC can read: an S3 endpoint its compute nodes reach, theirs or one we run, and
a place for ingest and dispatch.

**Work.** An architecture decision record first, with the measurements (`docs/adr/0001-localstorage.md`).
To ask Deucalion (António):
- an S3 endpoint inside Deucalion the compute nodes reach, or leave to run one (e.g. MinIO on Lustre), and
  where;
- a `/projects` allocation (500 GB and more; `/home` is 25 GiB);
- whether ingest and dispatch may run on the login node at these sizes (there are no transfer nodes).

### 6. Clean the code: fewer files, read top to bottom

**Why.** Isabel's repository is a few numbered scripts per side, each read top to bottom
(`setup/kubernetes/1-kubernetes.sh`, `2-argo.sh`, `3-bridge.sh`, `main.sh`, `cleanup.sh`). Ours grew
into about 30 Python modules in four packages (`adapters/`, `components/`, `commands/`, `testing/`, about
3,300 lines) besides `cli/hpc.sh` (360 lines). The layers made sense while it was growing; they now cost
more to read than they save.

**Target** (to agree before moving anything):
```
cli/lisa/
  settings.py   the settings file, the paths, the forwards           (settings, paths, templates)
  remote.py     what talks to the outside: the Kubernetes API, S3,  (adapters/*, context, console,
                the login node over SSH, our processes               supervise)
  runner.py     setup, up, down, restore: one function per step,     (commands/lifecycle and
                in the order they run                                 components/*)
  inspect.py    check, bench, status, diag, progress                 (as now)
  tests.py      the acceptance suite: load, run, check, report       (testing/*)
  evidence.py   evidence, with the blanking of secrets               (evidence, redact)
  cnes.py       CNES's templates and inputs                          (as now)
  main.py       the command line
```
About eight files. Also: drop what only served the move from older versions (`OLD_HOME`,
`refuse_old_version`, the older settings keys `check` lists), and what item 2 may make unused (the image
mode switch).

**Rules.** No change of behaviour in the same commits; `make unit` passes before and after each move; the
testbed suite once at the end; `runner/` (what a site installs) stays separate from `cli/` (our tool).
Best done before item 1's code, since item 1 changes `offload` and the tests.

### 7. Measure what is still unknown

- The full suite on Deucalion with the shared tunnel.
- Several pods transferring at once through the one SSH connection: TC21 with `nb-parallel-modules: 3`;
  the login node's process count during it (one `sshd` per running pod).
- `obelix.h5` (10 GiB) with one module (about 11 GiB of the 25 GiB quota), in both modes (the per-pod
  tunnel from the tag `per-pod-tunnel`): at that size the data, not the fixed costs, decides.
- TC20 on Deucalion.

### 8. The full suite with the image mirror, then decide whether it becomes the default

Unless item 2 merges the two image modes, which settles it.

### 9. The subPath wrapper upstream

The last piece of our code on the site besides the tunnel's pre-exec. The patch is ready with a unit test
(`runner/hpc/subpath-fix/upstream.patch`); the plugin's `main` still had the gap on 24 Nov 2026, and
nobody had reported it. (a) An issue and a PR on `interlink-hq/interlink-slurm-plugin`, the right end
state, citable in the thesis; (b) the plugin built from tag 0.6.3 with the patch, which removes the
wrapper now but makes us maintain a build. Not now (decided 25 Nov).

### 10. A per-pod image prefix

With the mirror, every pod's relay takes one fixed address, hence `--exclusive` and the `proctrack/cgroup`
requirement. Every job already derives an address of its own from its pod's UID (`pre-exec.sh`), but the
image prefix is fixed before the job runs: the plugin's `slurm-job.vk.io/image-root` would have to be set
per pod to `docker://<that pod's address>:5000/`, by something that knows the UID (interLink's virtual
kubelet, or the admission rule of item 1). Not needed if item 2 converts images on the login node.

### 11. The plugin's DeletePod panic

Reported upstream or built from the tag. The 0.6.3 release binary panics on every pod deletion (a nil
`*JidStruct`), which the tag's source already guards: the binary does not match its tag, and an empty
job folder is left per pod.

### 12. Package the Kubernetes side as a site would deploy it

The runner is `runner/` (README). On Ulisses we put it in place as one user: interLink's API, virtual
kubelet and the SSH tunnel to the sidecar run as our own processes, which stop when Ulisses reboots (the
shared tunnel already runs as a Deployment). A site like CNES would rather install everything that way:
interLink in the cluster as Deployments, the configuration as a Helm chart or Kustomize overlay rendered
from `runner/cluster/`. With cluster-admin this can run on Ulisses too.

### 13. A message bus through the tunnel

Offered, not built: NATS in `ARGO_NAMESPACE`, `EXTRA_FORWARDS="nats.<namespace>.svc.cluster.local:4222"`,
and a test where `main` publishes while it runs. The capability the split executor could not give.

### 14. A pilot job (design study)

One Slurm allocation kept for a workflow, its steps' pods run inside it: Slurm's start, the containers'
start and interLink's reporting paid once per workflow, not per step. It changes interLink's plugin (or
brings back wrappers, which CNES does not want). After items 1 to 4, measure what is left per step to
decide whether it is worth it; a thesis section either way.

## Open issues

- **Bastien's "second improvement" is the split executor.** His May proposal (Argo's `init` and `wait` on
  the login node) is what the tag `split-interlink-0.6.1` did (30 of 30 on the testbed), replaced by the
  reverse tunnel for no wrappers, standard Argo, and stream-in from `main`. Worth showing him, with the
  Deucalion results and the comparison with his data lifecycle.
- **interLink's logs hold secrets.** A pod that takes a secret into its environment (CNES's ingest and
  dispatch) has it logged in plain text by interLink's verbose logging (`~/lisa-runner/log`, private).
  `make evidence` blanks it; lower interLink's log level once trials are over.
- **ESA's names in a public repository.** The repository names ESA GitLab paths, the registry and image
  path, and the key names of CNES's chart (no secrets, none of their code). It must stay public for
  Ulisses to pull it; worth telling CNES.

- **A pod whose image cannot be used does not fail.** When Singularity cannot fetch or convert `main`'s
  image in the job, the pod stays Running: Argo's `wait` container waits for `main`, which never
  started (TC13 on the testbed, 25 Nov). It only ends at the workflow's deadline. Options: an
  `activeDeadlineSeconds` in the offload's `workflowDefaults`, or the plugin reporting a container that
  never started; report it upstream to the Slurm plugin.

- **Shared Argo with Gustavo** (to tackle last). `workflowDefaults` are global, so while our offload is
  on every workflow of that Argo goes to Deucalion. Options: an Argo `instanceID` per person with our own
  controller (the cleanest), a namespaced controller for `lisa-jcosta`, or agreed times. Argo's CRDs are
  cluster-wide: talk to Gustavo first.
- **Identity, RQ4** (to tackle last). All jobs run as one Deucalion account, and job folders hold
  artifact keys and service-account tokens while a pod runs. TC08 (user isolation) is not ported.
- **The SSH key in Kubernetes.** The tunnel logs in with a private key kept in a Secret (no longer copied
  into shadow namespaces). Use a key for this only, restricted in `authorized_keys` as the jobs' key is
  (it may only forward).
- **The thesis split with Gustavo** was left undefined at the 19 Nov meeting. This work is the
  architecture (plain Argo through interLink's reverse tunnel), with a measured comparison against the
  split executor. Agree on it explicitly.
- **Isabel's options document** (19 Nov) says interLink's SSH mode does not solve the return path. It
  predates 0.6.3's reverse tunnel, which does: worth showing Isabel the Deucalion evidence.
- **The Global Storage.** Isabel's MinIO (`68.221.216.246:9000`) was down on 23 Nov. Ours keeps its data
  in an `emptyDir`, lost when the pod restarts: for more than trials it needs a PersistentVolumeClaim, or
  hers.
- **The virtual kubelet's certificate request** is approved by us. Check whether Ulisses gets an
  approver, which would make this unnecessary.
- **Tests in parallel.** They run one after the other. They write to separate key prefixes, so they
  could run at once, but cap the number: each running pod holds an `sshd` session on the login node.
- **ARM partitions** were not tried: images are built on the x86 login nodes, so an ARM run needs ARM
  images built elsewhere (or the mirror) and the plugin's arm64 binary.
- **Housekeeping on Deucalion:** the old copy in `/projects/F202500007HPCVLABUPORTO/jcosta.up` (53 MB),
  the old folders of the bash scripts under `/home/jcosta.up/lisa`, and later `/home/jcosta.up/lisa`
  itself.

## Habits that worked

- **Every change gets a CHANGELOG entry** (newest first): what, why, what it cost, and the evidence (run
  folders, commits, sources).
- **Rehearse on the testbed before Deucalion:** `make testbed-init`, `make testbed-test T="00 11"`,
  `make testbed A=restore`. It runs exactly the Ulisses flow, as a user without root.
- **`make unit` before committing:** the tool's own tests, including that no test can pass on a run that
  did not do its work.
- **Gotchas:** `pkill -f <pattern>` kills your own shell if the pattern is in its command line; on the
  testbed, root cannot write in `lisa`'s NFS home (use `sudo -u lisa`); a Mac that sleeps during a
  testbed run makes the VMs' clocks jump and Munge refuse credentials.
