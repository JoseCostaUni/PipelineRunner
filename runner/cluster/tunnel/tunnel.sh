#!/bin/sh
# The shared tunnel, its end in the cluster: ONE ssh connection to the login node, for every job, that binds
# with -R one Unix socket per forward in HPC_PROJECT_ROOT/tunnel there. Each job connects to those sockets
# over the HPC system's own network (runner/hpc/tunnel/pre-exec.sh), and each connection is dialled from
# here, inside the cluster, so the names are the cluster's (Service names), as interLink's shadow pods
# dialled them. Run by the Deployment in tunnel.yaml (Kubernetes restarts it if it ends); lisa puts this
# file in its ConfigMap.
#
#   tunnel.sh         keep the tunnel up
#   tunnel.sh ready   the readiness probe: the ssh has been up for a few seconds
#
# Environment: LOGIN (user@host), SOCKETS (the folder on the login node), FORWARDS ("listen:host:port ...",
# the socket <listen>.sock connected to host:port). The key and the pinned host keys are mounted from the
# Secret and ConfigMap of credentials.yaml. POSIX sh: the image (interLink's ssh-tunnel) is Debian's.
set -u
if [ "${1:-}" = ready ]; then
  [ -f /tmp/up ] && kill -0 "$(cat /tmp/pid 2>/dev/null)" 2>/dev/null
  exit
fi

opts="-F /dev/null -o BatchMode=yes -o IdentitiesOnly=yes -o PreferredAuthentications=publickey
  -i /lisa/ssh/id_ed25519 -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/lisa/known-hosts/known_hosts
  -o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=3"
# As the container's first process, sh would ignore Kubernetes' TERM and hold on until it is killed 30 s
# later, while its replacement already runs. End the ssh and go. Not the sockets: the replacement may
# already have bound its own under the same names.
pid=
trap 'kill $pid 2>/dev/null; exit 0' TERM INT
rflags=""
socks=""
for f in $FORWARDS; do
  rflags="$rflags -R $SOCKETS/${f%%:*}.sock:${f#*:}"
  socks="$socks $SOCKETS/${f%%:*}.sock"
done

while :; do
  rm -f /tmp/up
  # The login node's sshd leaves a socket behind when a session ends (StreamLocalBindUnlink no, which only
  # the site can change), and -R would then fail on it: remove them first, in a session of their own.
  # shellcheck disable=SC2086
  if ssh $opts "$LOGIN" "mkdir -p $SOCKETS && chmod 700 $SOCKETS && rm -f $socks"; then
    # shellcheck disable=SC2086
    ssh $opts -n -N -T -o ExitOnForwardFailure=yes $rflags "$LOGIN" &
    pid=$!
    echo "$pid" >/tmp/pid
    sleep 3
    if kill -0 "$pid" 2>/dev/null; then
      touch /tmp/up
      echo "$(date -u +%FT%TZ) tunnel up, $LOGIN:$SOCKETS: $FORWARDS"
    fi
    wait "$pid"
    echo "$(date -u +%FT%TZ) tunnel down (ssh ended with status $?); again in 5 s" >&2
  else
    echo "$(date -u +%FT%TZ) could not reach $LOGIN; again in 5 s" >&2
  fi
  sleep 5
done
