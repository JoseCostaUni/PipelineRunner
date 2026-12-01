# Results

The tests are TC00 (one step with an input and an output artifact), Isabel Moutinho's tests TC01 to TC10
rewritten as plain Argo workflows (TC08, user isolation, not ported), TC11 (no internet from inside a
step), TC12 (an image nobody built, with the image mirror) and TC13 (an image from ESA's private
registry, through the mirror with a registry token). Each is checked in Argo and in the Global
Storage, and for where it ran: every step pod a Slurm job in the partition.

The evidence of each run is in its folder (run IDs below): `results/` on the machine that ran it, and
copies under `~/Documents/Dissertation/evidence/`. The CHANGELOG entry of the same date says what each run
was for.

## Runs

| Run | Where | Version | Result |
|---|---|---|---|
| `20261117-011154`, `-022804`, `-024031` | testbed | first trial of interLink 0.6.3 | All tests pass across the three runs, after the experiment's fixes (`evidence/reverse-tunnel-experiment/`) |
| `20261117-215316-reverse` | testbed | bash scripts, both modes | All tests pass in one run, 30 of 30 checks |
| `20261124-011219-reverse` | **Deucalion**, `normal-x86` | bash scripts, both modes | TC00 to TC05 pass (stopped by hand during TC06). Every step a Slurm job on `cnx036`, `cnx043`, `cnx427` or `cnx497`; TC05's three parallel writes ran at the same time on three nodes |
| `20261124-162554-reverse` | testbed, user without root | bash scripts | TC00 and TC11 pass; every container logs `reverse tunnel ready after 68s` (72 s for TC11); TC11 records `internet: blocked` |
| `20261124-172438` | testbed, user without root | bash, 0.6.3 only | TC00 and TC11 pass; the whole flow (`setup`, `check`, `up`, `test`, `evidence`, `restore`) |
| `20261124-204746` | testbed | Python test runner | TC00 3/3, TC02 4/4 (fails on purpose, as expected), TC11 3/3 |
| `20261124-215423` | testbed | image mirror on | TC00 and TC12 pass; TC05 fails: a finished job's relay held the fixed address (`proctrack/linuxproc`) |
| `20261125-010233` | testbed | image mirror off again | TC00 passes |
| `20261125-013956` | **Deucalion**, `normal-x86` | bash scripts (`before-restructure`), mirror off | **All 11 tests pass** (TC00 to TC11; TC12 skipped without the mirror). 22 step pods, every one a Slurm job in `normal-x86`, on `cnx017`, `cnx066`, `cnx067`, `cnx074`, `cnx331`. TC11 passes on a real offline node. Evidence collected (`make evidence`) |
| `20261125-022949` | testbed, user without root | restructured (`cli/lisa`) | TC00 and TC11 pass; then `status`, `evidence`, `check` and `restore` |
| `20261125-114031` | **Deucalion**, `normal-x86` | restructured (`cli/lisa`), mirror off | **All 11 tests pass** (TC12 skipped without the mirror). Every step pod a Slurm job in `normal-x86`, on `cnx019`, `cnx027`, `cnx046`, `cnx061`, `cnx076`, `cnx151`, `cnx395`, `cnx415`, `cnx425`. Times close to the bash version's run above (each test within a minute of it; the queue varies) |
| `20261125-125806` and the run before it | testbed, `proctrack/cgroup` | image mirror on, with a registry token | TC00, **TC05** (failed under `proctrack/linuxproc`) and TC12 pass. TC13 fails on the testbed's architecture: ESA's scanner image was fetched with the token, but exists for `linux/amd64` only, and the testbed's compute node is `aarch64` |
| `20261125-132221` | **Deucalion**, `normal-x86` | image mirror on, with a registry token | **TC00, TC05 and TC12 pass with the mirror** (`cnx019`, `cnx148`, `cnx423`). TC13: ESA's image fetched with the token, then the job ran out of memory converting it (`ReqMem 256M`, `OUT_OF_MEMORY`), and hung until the 30-minute timeout. Fixed in the evening: with the mirror every job asks for its node's whole memory |
| `20261125-150457` | **Deucalion**, `normal-x86` | image mirror on, a registry token, jobs with their node's whole memory | **TC13 passes** (2m50s, `cnx080`): ESA's private scanner image, fetched by the mirror with the token, converted and run on the compute node |
| `20261125-165404` | **Deucalion**, `normal-x86` | CNES's stress pipeline, unchanged (TC21), mirror and token | **TC21 passes** (26m56s): `asterix.h5` (1 GiB, CNES's bytes) through ingest, one stress module, output and dispatch; 9 step pods on `cnx013`, `cnx087`, `cnx395`, `cnx396` |
| `20261130-143421` | testbed, mirror on | per-pod tunnel (baseline, the code of tag `per-pod-tunnel`) | TC00 passes (2m10s). TC05: workflow and every output right (7m51s), but its "where" check fails: one job's record was gone from `squeue` (the testbed keeps no accounting, and with the mirror's `--exclusive` its four jobs ran one after another on the one node). Tunnel set-up per pod: 64, 64, 70, 22, 80 s |
| `20261130-145003` | testbed, mirror on | **shared tunnel** | TC00 (1m20s) and TC05 (2m05s, 6/6) pass. Tunnel set-up: 1 s in each of the 5 pods |
| `20261130-145426` | testbed, mirror on | **shared tunnel** | **12 of 12 pass** (TC00 to TC12 but TC08, TC13): 25 step pods, tunnel ready in 1 or 2 s in each; TC11 still `internet: blocked`. No process, hosts file or socket folder left on the compute node after |
| `20261130-160109` | **Deucalion**, `normal-x86` | **shared tunnel**; CNES's stress pipeline, unchanged (TC21), mirror and token | **TC21 passes in 13m43s** (26m52s with the per-pod tunnel, `20261125-165404`). Tunnel set-up 1 to 2 s in each of the 9 pods (69 to 99 s before); the jobs reach ln01 at 10.12.0.1. Nodes `cnx055`, `cnx122`, `cnx166`, `cnx168`, `cnx230`, `cnx486` |
| `bench-20261130-163551`, `bench-20261130-164855` | **Deucalion** | `make bench`, 1 GiB | Ulisses ↔ ln01 over one SSH connection 99 and 97 MiB/s, and 95 and 94 MiB/s in all through 4 at once: the limit is the link, not one connection. ln01 ↔ a job through `srun` 107 and 106 MiB/s |
| by hand, 1 Dec 2026 (on Ulisses: `time`, 1 GiB of zeros through `ssh -o ControlMaster=no`) | **Deucalion** | 1 GiB | One connection to ln01: 99 MiB/s. One connection, both ways at once: 78 MiB/s each way (156 in all). One connection to ln01 and one to ln02 at once (194.210.49.1 and .2): 105 MiB/s in all, as one. `ControlMaster` is off on Ulisses, so the 4 connections of `make bench` were 4. The cap is not per connection nor per login node, but one every path from Ulisses shares: Ulisses's only physical network port, `eno1`, is 1 Gbit/s, and the cluster has no other node. Two connections, one sending and one receiving at once: 90 MiB/s each way |
| `bench-20261130-145345` | testbed | `make bench`, 256 MiB | Ulisses ↔ login node over SSH: 299 MiB/s up, 388 MiB/s down. Login node ↔ job through `srun --overlap -u`: 246 MiB/s to the job, 84 MiB/s from it (VMs on one Mac: says nothing about Deucalion) |

## Time

**With the shared tunnel (since 30 Nov 2026)** a job connects to the tunnel in 1 to 2 s on the testbed,
before its containers start (`tunnel ready` in `where.tsv`). The same tests on the same testbed an hour
apart:

| | per-pod tunnel (`20261130-143421`) | shared tunnel (`20261130-145003`) |
|---|---|---|
| TC00, one step | 2m10s; tunnel 64 s | 1m20s; tunnel 1 s |
| TC05, three steps then one (one after another here: `--exclusive`, one node) | 7m51s; tunnels 64, 70, 22, 80 s | 2m05s; tunnels 1 s each |

### TC21 on Deucalion, per-pod tunnel against shared tunnel

The same test (1 GiB, nine pods one after the other), `20261125-165404` against `20261130-160109`, each pod's
time split with Argo's record, Slurm's record (`sacct`) and the containers' logs:

| | per-pod tunnel | shared tunnel |
|---|---|---|
| Tunnel set-up, 9 pods | 784 s (69 to 99 s each) | 11 s (1 to 2 s each) |
| The rest of the time in the jobs | 584 s | 570 s |
| A job's end reaching Argo (interLink: 5 s polling, 10 s cache) | 136 s | 131 s |
| Argo between steps (10 s each) | 75 s | 90 s |
| Pod created → Slurm job running | 33 s | 21 s |
| **Total** | **26m52s** | **13m43s** |

What the shared tunnel removed is the set-up; nothing else in a step depended on it. Each step still costs
about 50 s that is neither data nor work: about 25 s in the job even for a step that does nothing (the init
container 17 s), 11 to 19 s for interLink to report the job's end, 10 s of Argo. Transfers got faster
(rclone 51 to 55 → 64 MiB/s; Argo's stage-out 42 → 83 MiB/s; the final output 73 → 83 MiB/s), about a
minute and a half in all, which one step's own write of 1 GiB to its emptyDir on `/home` (NFS) took back
that day (8.9 MB/s against 31 MB/s: 114 s; `output-file-creation` took 187 s in both runs).

**The link is the ceiling for data** (`make bench`): Ulisses ↔ ln01 carries 97 to 99 MiB/s through one SSH
connection and no more through four at once, nor through two login nodes at once (105 MiB/s in all, 1 Dec):
the cap is one that every path from Ulisses shares, not each connection's or each login node's. It is
Ulisses's network card: its only physical port, `eno1`, is 1 Gbit/s, which leaves about 99 MiB/s through
SSH. The ceiling is this deployment's hardware, not the design's (the cluster has no other node). One
connection carrying both directions at once gives each 78 MiB/s; two connections, one each way, give each 90.
ln01 ↔ a job through `srun` carries 106 to 108 MiB/s. Slurm's I/O
forwarding was not slow on its own; the per-pod tunnel put it and the link (and an SSH layer in the job) in
series. Any data that crosses between Ulisses and Deucalion is bounded by about 98 MiB/s: about 85 minutes
for each crossing of 500 GB.

What follows was measured with the per-pod tunnel.

**With the per-pod tunnel (until 30 Nov 2026)** each pod waited for its own tunnel before its containers
started: the shadow pod started, logged in, waited for the job to run and started the `sshd` in it. That
took 68 to 84 s per pod on the testbed.
- **Testbed:** short tests take about 1.5 minutes.
- **Deucalion:** short tests took 2 to 3 minutes, including the queue of `normal-x86`. In the full run
  `20261125-013956`: one-step tests 2m08s to 2m38s; TC05 (three parallel steps, then one) 4m40s; TC06
  (120 s of CPU) 4m17s; TC09 and TC07 (chains of two and three steps) 4m55s and 6m42s; TC10 (five steps)
  10m20s. Steps in sequence add up: each pays its own queue wait and tunnel.

### Through the tunnel, on Deucalion (TC21, run `20261125-165404`)

![TC21 pod by pod: a tunnel per pod (27 minutes), then one shared tunnel (14)](diagrams/tc21-time.png)

One run, 1 GiB at each step, one pod at a time; read from the containers' own logs (Argo's executor,
rclone) and Argo's record of each step:

| Transfer | Who | Time for 1 GiB | Throughput |
|---|---|---|---|
| Ingest: GlobalStorage → LocalStorage cache, read and written through the tunnel at once | rclone (4 threads) | about 20 s | 51 MiB/s |
| Ingest: cache → workspace | rclone | 0 s through the tunnel (copied inside MinIO) | |
| Module stage-in: the input into its container | Argo `init` | at most 51 s, including its own start | at least 20 MiB/s |
| Module stage-out: its output | Argo `wait` | 24.2 s | 42 MiB/s |
| Final output | Argo `wait` | 13.9 s | 73 MiB/s |
| Dispatch: checksum (read) | rclone | 16 s | 64 MiB/s |
| Dispatch: LocalStorage → GlobalStorage, read and written through the tunnel at once | rclone | about 19 s | 55 MiB/s |

**Where the 27 minutes went.** Nine pods, one after the other, each 2 to 3 minutes (the stress module 4m39s):
the tunnel took 69 to 99 s to come up in every pod (about 13 minutes in all), the data about 2.5 minutes in
all; the rest is Slurm starting the jobs, converting each image the first time it is used, and Argo's 10 s
between steps. A step that moves no data (the ingest's cache check) took as long as one that moves 1 GiB.

**What it means.** At 1 GiB the time is the per-pod overhead; at hundreds of GB it would be the bandwidth:
at 40 to 75 MiB/s per pod, 500 GB takes about 2 to 3.5 hours each time it crosses the tunnel, and every
stage-in and stage-out crosses it. Both point to keeping the data inside the HPC site (a LocalStorage next
to the compute nodes; CNES's model is a cloud S3 bucket, so only a proposal to them) and to setting a pod up
once rather than per step ([open problems](open-problems.md)).
Not measured yet: several pods transferring at once (each has its own tunnel), and the time Slurm's queue
adds apart from the tunnel.

## Against the earlier approach: the split executor

Until 24 Nov 2026 the default was the split executor on interLink 0.6.1 (tag `split-interlink-0.6.1`):
`init` and `wait`, the only containers that need the network, ran on the login node, and only `main` in
the Slurm job, coordinating through the shared file system. Three wrappers replaced the plugin's
`sbatch`, `squeue` and `scancel`, and a relay let the login node reach the Kubernetes API. It passed all
tests on the testbed, 30 of 30 checks (`t1-20261018-005325`, `20261117-222712-split`). Why it was dropped
is in the CHANGELOG (24 Nov 2026).

| | split executor (before) | reverse tunnel (now) |
|---|---|---|
| interLink | 0.6.1 | 0.6.3 |
| Code we maintain on the site | 3 wrappers + a relay, tied to 0.6.1's job script | 1 wrapper (subPath), with a patch ready upstream |
| Where `init` and `wait` run | login node | compute node, in the job |
| What the site must allow | SSH to the login node | SSH to the login node, `srun --overlap`, `python3` and `sshd` on the compute nodes |
| Data path | login node ↔ Global Storage | compute node ↔ Slurm ↔ login node ↔ shadow pod ↔ Global Storage |
| Time per short step (testbed) | about 30 s | about 1.5 min, mostly the tunnel |
| `main` reaches services | no | yes, any service named in the forwards |
