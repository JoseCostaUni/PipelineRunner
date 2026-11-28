# Diagrams

Drawn in [Excalidraw](https://excalidraw.com), to edit by hand. Each one is kept twice:

- `<name>.excalidraw`: the scene, the source (JSON, so its changes show in a diff);
- `<name>.png`: the picture for documents and slides, **with the scene embedded**: dropping the PNG on
  excalidraw.com opens it for editing too.

To change one: open it at excalidraw.com (*Open*, or drag the file in), edit, then *Save to disk* (the
`.excalidraw`) and *Export image* as PNG with *Embed scene* on and scale 2x (the `.png`). Keep both in step.

| Diagram | Shows | Used in |
|---|---|---|
| `architecture` | what runs where: Ulisses, the internet, Deucalion's login node, a compute node and its shared file system; the tunnel through the login node | [architecture](../architecture.md) |
| `data-lifecycle` | CNES's data lifecycle as it runs today, and the proposal for large data | [open problems](../open-problems.md) |
| `tc21-time` | where TC21's 27 minutes went, pod by pod (run `20261125-165404`) | [results](../results.md) |

The numbers in `tc21-time` come from that run's `TC21/workflow.json` (each pod's start and end) and
`TC21/logs.txt` ("reverse tunnel ready after N s", and the transfers' own logs).

**The logos and icons** in `architecture` are images embedded in the scene:
- the Kubernetes, Argo, interLink and zot logos from CNCF's artwork (github.com/cncf/artwork);
- the pod icon from Kubernetes' icon set (github.com/kubernetes/community, `icons/`, CC BY 4.0);
- the Slurm logo from Wikimedia Commons;
- MinIO, Docker, GitHub, GitLab and Python from Simple Icons (CC0);
- the generic icons (server, CPU, folder, terminal, cloud...) from Lucide (ISC licence).

The logos are their owners' trademarks, shown here only to name the software.
