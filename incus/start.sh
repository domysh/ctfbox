#!/usr/bin/env bash

LXCFS_PID=""
UDEVD_PID=""
INCUSD_PID=""

# SIGWINCH is used due to podman usually kills the incusd process before allowing us to properly shut it down
# It's used to catch the signal avoiding to kill the daemons by podman but to trigger the cleanup function only

cleanup() {
  trap - SIGWINCH SIGTERM SIGINT EXIT

  echo "----------------------------------------"
  echo "$(date): CLEANUP TRIGGERED"

  # 1. Gracefully stop all running VMs
  echo "Checking for running VMs..."
  VM_LIST=$(/opt/incus/bin/incus list --format=json status=RUNNING | jq -r '.[].name' 2>/dev/null || true)
  if [ -n "$VM_LIST" ]; then
    echo "Stopping VMs: $VM_LIST"
    /opt/incus/bin/incus stop $VM_LIST --force || true
  else
    echo "No running VMs found."
  fi

  # 2. Graceful Incus shutdown
  echo "Initiating Incus admin shutdown..."
  /opt/incus/bin/incus admin shutdown 2>/dev/null || true

  # 3. Send termination signals
  echo "Sending SIGTERM to daemons..."
  [ -n "$INCUSD_PID" ] && kill -TERM "$INCUSD_PID" 2>/dev/null
  [ -n "$LXCFS_PID" ] && kill -TERM "$LXCFS_PID" 2>/dev/null
  [ -n "$UDEVD_PID" ] && kill -TERM "$UDEVD_PID" 2>/dev/null

  # 4. THE MAGIC BULLET: Wait for them to actually die
  echo "Waiting for daemons to finish shutting down..."
  [ -n "$INCUSD_PID" ] && wait "$INCUSD_PID" 2>/dev/null
  [ -n "$LXCFS_PID" ] && wait "$LXCFS_PID" 2>/dev/null
  [ -n "$UDEVD_PID" ] && wait "$UDEVD_PID" 2>/dev/null
  echo "Daemons have successfully exited."

  # 5. Cleanup mounts
  echo "Cleaning up mounts..."
  fusermount -u /var/lib/incus-lxcfs 2>/dev/null || true
  umount -l /var/lib/incus-lxcfs 2>/dev/null || true

  echo "$(date): CLEANUP COMPLETE"
  exit "$1"
}
# Being asked to stop is not a failure; leaving on our own keeps the exit code,
# which is how run.py learns that the build of the boxes did not work.
trap 'cleanup 0' SIGWINCH SIGTERM SIGINT
trap 'cleanup $?' EXIT

incus_run() {
  echo "Starting daemons..."
  mkdir -p /var/lib/incus-lxcfs
  /opt/incus/bin/lxcfs /var/lib/incus-lxcfs --enable-loadavg --enable-cfs &
  LXCFS_PID=$!
  /usr/lib/systemd/systemd-udevd &
  UDEVD_PID=$!
  /opt/incus/bin/incusd &
  INCUSD_PID=$!

  echo "Waiting for incus to become ready..."
  while ! incus ls >/dev/null 2>&1; do
    sleep 1
  done
  echo "incus is now ready"
}

INSTANCE_TYPE="${INCUS_INSTANCE_TYPE:-container}"

# Real virtual machines need hardware acceleration: without /dev/kvm incus would
# fall back to a software emulated CPU, which is far too slow to run a game.
if [ "$INSTANCE_TYPE" = "virtual-machine" ] && [ ! -e /dev/kvm ]; then
  echo "[ERROR] vm_mode 'incus-vm' needs KVM, but /dev/kvm is not available in this container." >&2
  echo "[ERROR] This usually means the host is not Linux (Docker Desktop, WSL without nested virt)," >&2
  echo "[ERROR] or that the CPU virtualization extensions are disabled in the BIOS." >&2
  echo "[ERROR] Use vm_mode 'incus' to run the team boxes as system containers instead." >&2
  exit 1
fi
echo "Team boxes will run as: $INSTANCE_TYPE"

# Ensure IP forwarding is enabled for the bridge
sysctl -w net.ipv4.ip_forward=1 2>/dev/null || true

echo "Applying network rules..."
# The boxes belong to the players, who are root in there: they get the internet
# and the router's WireGuard port, not the containers next to this one.
iptables -N BOX_GUARD
iptables -I FORWARD -s 10.10.100.0/24 -j BOX_GUARD
for subnet in $(ip -4 route show scope link | awk '$1 !~ /^10\.10\.100\./ {print $1}'); do
  iptables -A BOX_GUARD -d "$subnet" -j DROP
done
iptables -A INPUT -s 10.10.100.0/24 -p tcp --dport 8091 -j DROP  # agent.py
iptables -t nat -N ROUTER_DNAT
iptables -t nat -A PREROUTING -d 10.10.100.1/32 -p udp --dport 51820 -j ROUTER_DNAT
iptables -t nat -N ROUTER_SNAT
iptables -t nat -A POSTROUTING -p udp --dport 51820 -j ROUTER_SNAT

# The boxes dial 10.10.100.1, which stands for the router. Its address changes
# when the container is created again, and it may not be up yet: keep looking.
# On a node without a router there is nothing to find and nothing to forward.
follow_router() {
  local current="" found
  while true; do
    found=$(dig +short router A | head -n 1)
    if [ -n "$found" ] && [ "$found" != "$current" ]; then
      echo "The router is at $found"
      [ -n "$current" ] && iptables -D BOX_GUARD -d "$current" -p udp --dport 51820 -j ACCEPT
      iptables -I BOX_GUARD -d "$found" -p udp --dport 51820 -j ACCEPT
      iptables -t nat -F ROUTER_DNAT
      iptables -t nat -A ROUTER_DNAT -p udp -j DNAT --to-destination "$found:51820"
      iptables -t nat -F ROUTER_SNAT
      iptables -t nat -A ROUTER_SNAT -d "$found" -j MASQUERADE
      # The tunnels never go quiet, so their old mapping would never expire.
      conntrack -D -p udp --orig-dst 10.10.100.1 --dport 51820 &> /dev/null
      current="$found"
    fi
    sleep 15
  done
}
follow_router &

if [[ ! -f /var/lib/incus/ready ]]; then
  rm -rf /var/lib/incus/*
  incus_run
  incus admin init --preseed < /incus.yml || exit 1
  python3 customize-vm.py || exit 1
  touch /var/lib/incus/ready
else
  incus_run
  python3 customize-vm.py start || exit 1
  # Lets the control room reset a single box without an ssh session. It only
  # answers the game server, on the internal network, with the cluster token.
  python3 /agent.py &
  sleep infinity & wait $!
fi