# shellcheck shell=bash
# The shared tunnel, its end in every job. Not run on its own: Argo's workflowDefaults give every pod the
# annotation slurm-job.vk.io/pre-exec: "source <HPC_PROJECT_ROOT>/tunnel/pre-exec.sh", and interLink's Slurm
# plugin writes that line into the pod's job script, before its containers. So it runs in the job script's
# own shell, as the job's user, on the node that runs the batch script. hpc.sh install puts it in
# HPC_PROJECT_ROOT/tunnel, with tunnel.env (filled in by lisa), relay.py, the jobs' SSH key and the login
# node's host keys. The tunnel's sockets are there too: the cluster's end of the tunnel binds them on the
# login node, one per forward, with ssh -R (runner/cluster/tunnel/).
#
# It does what interLink 0.6.3's reverse-tunnel pre-exec does (shadow_ssh_reverse.go, reversePreExec), with
# its relay and its /etc/hosts mapping; only what fills the pod's sockets differs. There, a shadow pod per
# job reached the job through 'srun --overlap' and bound them with ssh -R, so every byte went through
# Slurm's I/O forwarding. Here, the job connects to the login node itself, over the HPC system's own network:
#   1. a loopback address for the pod: derived from its UID (Slurm's job name), or MIRROR_BIND with the
#      image mirror (tunnel.env, LISA_BIND);
#   2. the forwarded names mapped to that address in the containers' /etc/hosts;
#   3. one ssh to the login node, with -L from a Unix socket in the pod's private folder to the tunnel's
#      socket on the login node, for every forward; started again if it drops;
#   4. interLink's relay on the loopback address, accepting only this user, in front of those sockets;
#   5. the job waits until the Kubernetes API answers through the whole path, then goes on.
# Variables are prefixed lisa_ so as not to touch the job script's own.

lisa_t=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd) || exit 1
# shellcheck source=/dev/null
. "$lisa_t/tunnel.env" || { echo "lisa: cannot read $lisa_t/tunnel.env" >&2; exit 1; }
lisa_d=${INTERLINK_SOCKET_DIR:-}
[ -n "$lisa_d" ] && [ -d "$lisa_d" ] \
  || { echo "lisa: the tunnel needs the pod's private socket folder (the plugin's SocketDirRoot)" >&2; exit 1; }
lisa_t0=$(date +%s)

# 1. The pod's loopback address. Two pods on one node must not share it, so it comes from the pod's UID
#    (the plugin names the job after it), as interLink's does, unless it is fixed (the image mirror).
if [ -n "${LISA_BIND:-}" ]; then
  lisa_bind=$LISA_BIND
else
  lisa_h=$(printf '%s' "${SLURM_JOB_NAME:-${SLURM_JOB_ID:-$$}}" | cksum | cut -d' ' -f1)
  lisa_bind="127.$((1 + (lisa_h >> 16) % 254)).$(((lisa_h >> 8) & 255)).$((1 + (lisa_h & 255) % 254))"
fi

# 2. The names, in a hosts file of the job's own, bound over /etc/hosts in every container (node-local, so
#    ranks on other nodes do not resolve the names to an address nobody holds there). Apptainer reads
#    SINGULARITY_BIND only while APPTAINER_BIND is unset, so the job's own binds are carried over.
lisa_hosts=$(mktemp "${TMPDIR:-/tmp}/lisa-hosts.XXXXXX") || exit 1
{ cat /etc/hosts; echo "$lisa_bind $LISA_ALIASES"; } >"$lisa_hosts"
lisa_ab=${APPTAINER_BIND:-${SINGULARITY_BIND:-}}
export SINGULARITY_BIND="${SINGULARITY_BIND:+$SINGULARITY_BIND,}$lisa_hosts:/etc/hosts"
export APPTAINER_BIND="${lisa_ab:+$lisa_ab,}$lisa_hosts:/etc/hosts"

# What starts below ends with the job: this runs before the plugin's own EXIT trap (which removes the pod's
# folder), not instead of it. The plugin runs job.sh as a child, which waits for its own containers only.
lisa_ssh=
lisa_relay=
lisa_prev=
lisa_take() { lisa_prev=$3; }
lisa_trap=$(trap -p EXIT)
[ -n "$lisa_trap" ] && eval "lisa_take $lisa_trap"
[ -n "$lisa_prev" ] || lisa_prev='rm -rf "$INTERLINK_SOCKET_DIR"'
trap 'kill $lisa_ssh $lisa_relay 2>/dev/null; rm -f "$lisa_hosts"; '"$lisa_prev" EXIT

# 3. The ssh to the login node. The jobs' key may only forward (authorized_keys: restrict,port-forwarding,
#    command="/bin/false", from= the compute nodes); the login node's host keys are those pinned on the
#    Kubernetes side, under its name (HostKeyAlias), whatever address the compute nodes use for it.
lisa_fwd=()
lisa_rel=()
for lisa_p in $LISA_PORTS; do
  lisa_fwd+=(-L "$lisa_d/rev-$lisa_p.sock:$lisa_t/$lisa_p.sock")
  lisa_rel+=("$lisa_p=$lisa_d/rev-$lisa_p.sock")
done
(
  trap 'kill $lisa_c 2>/dev/null; exit 0' TERM
  while [ -d "$lisa_d" ]; do
    ssh -F /dev/null -n -N -T -o BatchMode=yes -o ExitOnForwardFailure=yes \
      -o StreamLocalBindUnlink=yes -o StreamLocalBindMask=0177 -o ConnectTimeout=20 \
      -o ServerAliveInterval=15 -o ServerAliveCountMax=4 -o StrictHostKeyChecking=yes \
      -o UserKnownHostsFile="$lisa_t/known_hosts" -o HostKeyAlias="$LISA_HOST_KEY_ALIAS" \
      -o IdentitiesOnly=yes -o PreferredAuthentications=publickey -i "$lisa_t/job_key" \
      "${lisa_fwd[@]}" "$LISA_USER@$LISA_LOGIN" &
    lisa_c=$!
    wait "$lisa_c"
    sleep 3
  done
) &
lisa_ssh=$!
disown "$lisa_ssh"      # so that the shell does not report it as Terminated when the trap stops it

# 4. interLink's relay, run from the pod's folder: it writes rev-relay.ready next to itself, and ends with
#    the job's shell or when that folder goes away.
cp "$lisa_t/relay.py" "$lisa_d/rev-relay.py" || exit 1
"${LISA_PYTHON:-python3}" -I "$lisa_d/rev-relay.py" "$lisa_bind" "${lisa_rel[@]}" &
lisa_relay=$!
disown "$lisa_relay"

# 5. Ready when every socket and the relay are there and the Kubernetes API answers through the relay, the
#    ssh, the login node and the tunnel (any HTTP status: it only has to be reached). Without curl on the
#    node, the sockets and the relay have to do.
lisa_ready() {
  local p c
  for p in $LISA_PORTS; do [ -S "$lisa_d/rev-$p.sock" ] || return 1; done
  [ -e "$lisa_d/rev-relay.ready" ] || return 1
  [ -n "${LISA_CHECK:-}" ] && command -v curl >/dev/null 2>&1 || return 0
  c=$(curl -sk -m 5 -o /dev/null -w '%{http_code}' --resolve "${LISA_CHECK%:*}:${LISA_CHECK##*:}:$lisa_bind" \
    "https://$LISA_CHECK/version" 2>/dev/null)
  [ -n "$c" ] && [ "$c" != 000 ]
}
until lisa_ready; do
  kill -0 "$lisa_relay" 2>/dev/null || { echo "lisa: the relay stopped, see above" >&2; exit 1; }
  if [ $(($(date +%s) - lisa_t0)) -ge "${LISA_WAIT:-300}" ]; then
    echo "lisa: the tunnel did not answer within ${LISA_WAIT:-300}s ($LISA_USER@$LISA_LOGIN, sockets in $lisa_t;" \
      "is the tunnel up on the Kubernetes side? make status)" >&2
    exit 1
  fi
  sleep 1
done
echo "lisa: tunnel ready after $(($(date +%s) - lisa_t0))s ($lisa_bind, through $LISA_LOGIN)"
