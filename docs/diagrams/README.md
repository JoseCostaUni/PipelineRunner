# Diagrams

Drawn in [Excalidraw](https://excalidraw.com), to edit by hand. Each one is kept twice:

- `<name>.excalidraw`: the scene, the source (JSON, so its changes show in a diff);
- `<name>.png`: the picture for documents and slides, **with the scene embedded**: dropping the PNG on
  excalidraw.com opens it for editing too.

To change one: open it at excalidraw.com (*Open*, or drag the file in), edit, then *Save to disk* (the
`.excalidraw`) and *Export image* as PNG with *Embed scene* on and scale 2x (the `.png`). Keep both in step.

| Diagram | Shows | Used in |
|---|---|---|
| `architecture` | what runs where: Ulisses, the internet, Deucalion's login node, a compute node and its shared file system; the shared tunnel (one `ssh -R` from the cluster to sockets on the login node, each job's `ssh -L` to them over Deucalion's network, interLink's relay in the job). Redrawn on 30 Nov 2026: no shadow pod, no `srun --overlap`, no sshd in the job | [architecture](../architecture.md) |
| `data-lifecycle` | CNES's data lifecycle as it runs today (transfer rates of 30 Nov 2026), and the proposal for large data, with why: the link's ceiling | [open problems](../open-problems.md) |
| `tc21-time` | TC21 pod by pod, to one scale: with a tunnel per pod (`20261125-165404`, 26m52s) and with the shared tunnel (`20261130-160109`, 13m43s) | [results](../results.md) |

The numbers in `tc21-time` come from each run's `TC21/workflow.json` (each pod's start and end) and
`TC21/logs.txt` ("reverse tunnel ready after N s" or "lisa: tunnel ready after N s", and the transfers' own
logs).

**The logos and icons** in `architecture` are images embedded in the scene:
- the Kubernetes, Argo, interLink and zot logos from CNCF's artwork (github.com/cncf/artwork);
- the pod icon from Kubernetes' icon set (github.com/kubernetes/community, `icons/`, CC BY 4.0);
- the Slurm logo from Wikimedia Commons;
- MinIO, Docker, GitHub, GitLab and Python from Simple Icons (CC0);
- the generic icons (server, CPU, folder, terminal, cloud...) from Lucide (ISC licence).

The logos are their owners' trademarks, shown here only to name the software.
