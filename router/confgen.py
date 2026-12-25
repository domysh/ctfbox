#!/usr/bin/env python3
"""Generates every WireGuard configuration of a CTFBox deployment.

On a single machine this produces exactly what it always did: one server
interface, the player profiles, the admin profiles and one profile per vulnbox.

When more than one node takes part in the game the same run also produces, for
each VPN node, its own server interface (serving only the teams assigned to it),
a mesh interface linking the nodes together, and one profile per remote checker
node so that distributed checkers can reach the vulnboxes.
"""

from typing import List, Optional
from dataclasses import dataclass, field
import os
import secrets
import shutil
import subprocess
import json


@dataclass
class Team:
    id: int
    nop: bool = False


@dataclass
class Node:
    name: str
    roles: List[str] = field(default_factory=list)
    address: str = ""
    public_address: str = ""
    # Overrides the global port. Two VPN nodes sharing a host cannot both
    # publish the same one.
    wireguard_port: Optional[int] = None
    # Teams whose tunnels terminate here.
    teams: List[int] = field(default_factory=list)
    # Teams whose vulnbox runs here. Independent from `teams`: several VM nodes
    # can hang off a single VPN node.
    vm_teams: List[int] = field(default_factory=list)

    def runs_router(self) -> bool:
        return "vpn" in self.roles or "router" in self.roles


@dataclass
class Config:
    teams: List[Team]
    server_addr: str
    wireguard_port: int
    wireguard_profiles: int
    external_servers: bool
    nodes: List[Node]


MESH_PORT_OFFSET = 1
MESH_NET = "10.10.240"
CHECKER_NET = "10.10.1"
# The organizers' own profiles. Hardcoded on the game server too
# (adminVPNNetwork in gameserver/src/admin_api.go): being in this subnet is
# what proves you are an organizer, so the two must agree.
ADMIN_NET = "10.80.253"

generated_pins = set()


def generate_pin() -> str:
    """Generate a random 6-digit pin, different from every other one."""
    while True:
        pin = f"{secrets.randbelow(10**6):06}"
        if pin not in generated_pins:
            generated_pins.add(pin)
            return pin


def generate_keypair():
    """Generate a WireGuard private and public key pair."""
    private_key = subprocess.check_output(["wg", "genkey"]).decode("utf-8").strip()
    public_key = (
        subprocess.check_output(["wg", "pubkey"], input=private_key.encode())
        .decode("utf-8")
        .strip()
    )
    return private_key, public_key


def generate_preshared_key():
    """Generate a WireGuard preshared key."""
    return subprocess.check_output(["wg", "genpsk"]).decode("utf-8").strip()


def parse_nodes(raw: str) -> List[Node]:
    return [
        Node(
            name=entry["name"],
            roles=entry["roles"],
            address=entry.get("address", ""),
            public_address=entry.get("public_address") or entry.get("address", ""),
            wireguard_port=entry.get("wireguard_port"),
            teams=entry.get("teams") or [],
            vm_teams=entry.get("vm_teams") or [],
        )
        for entry in json.loads(raw or "[]")
    ]


def env_ids(name: str) -> List[int]:
    return [int(part) for part in os.environ.get(name, "").split(",") if part.strip()]


def load_config_from_env() -> Config:
    """Load configuration from environment variables."""
    nop_teams = env_ids("NOP_TEAMS")
    return Config(
        teams=[Team(id=team_id, nop=team_id in nop_teams) for team_id in env_ids("TEAM_IDS")],
        server_addr=os.environ.get("PUBLIC_IP", ""),
        wireguard_port=int(os.environ.get("PUBLIC_PORT", "51820")),
        wireguard_profiles=int(os.environ.get("CONFIG_PER_TEAM", "1")),
        external_servers=os.environ.get("EXTERNAL_SERVERS", "0") == "1",
        nodes=parse_nodes(os.environ.get("NODES", "")),
    )


def node_endpoint(node: Node, config: Config) -> str:
    """Where players and vulnboxes dial a node: its public address."""
    return node.public_address or node.address or config.server_addr


def node_port(node: Node, config: Config) -> int:
    """The public port of a node's WireGuard interface."""
    return node.wireguard_port or config.wireguard_port


# Names that only resolve from inside a container. They are the right endpoint
# for a vulnbox or a checker (which run in containers, with the matching
# `extra_hosts` entry) but never for a profile a human imports on their laptop.
CONTAINER_ONLY_HOSTS = {
    "host.docker.internal",
    "host.containers.internal",
    "gateway.docker.internal",
}


def admin_endpoint(node: Node, config: Config) -> str:
    """Where an organizer dials a node, from their own machine.

    Same as :func:`node_endpoint`, except that a container-only alias is
    rewritten to the loopback address. An all-in-one deployment (the
    simulation, above all) advertises `host.docker.internal` so that the
    containers reach each other through the host gateway, but an admin profile
    is always imported on the host, where that name does not resolve and the
    published port is on 127.0.0.1.

    Only the admin profiles get this treatment: the player and vulnbox
    profiles of such a deployment are consumed by containers, which do need
    the alias.
    """
    endpoint = node_endpoint(node, config)
    if endpoint in CONTAINER_ONLY_HOSTS:
        return "127.0.0.1"
    return endpoint


def mesh_endpoint(node: Node, config: Config) -> str:
    """Where the other nodes dial a node.

    The mesh is infrastructure talking to infrastructure, so it prefers the
    internal address: on a private network between the machines that is both
    faster and one less thing to expose. The public address is only the
    fallback for a node that has no internal address at all.
    """
    return node.address or node.public_address or config.server_addr


def generate_wg_server_interface(private_key, address="10.10.252.252/32", port=51820):
    return f"""[Interface]
Address = {address}
ListenPort = {port}
PrivateKey = {private_key}
MTU = 1280
"""


def generate_server_peer(client_pub, preshared_key, allowed_ips, endpoint=None, keepalive=False):
    peer = f"""
[Peer]
PublicKey = {client_pub}
PresharedKey = {preshared_key}
AllowedIPs = {allowed_ips}
"""
    if endpoint:
        peer += f"Endpoint = {endpoint}\n"
    if keepalive:
        peer += "PersistentKeepalive = 25\n"
    return peer


def generate_client_config(
    client_priv, client_ip, server_pub, preshared_key, server_addr, server_port,
    allowed_ips="10.10.0.0/24, 10.60.0.0/16, 10.80.0.0/16",
):
    return f"""[Interface]
PrivateKey = {client_priv}
Address = {client_ip}/32
MTU = 1280

[Peer]
PublicKey = {server_pub}
PresharedKey = {preshared_key}
AllowedIPs = {allowed_ips}
Endpoint = {server_addr}:{server_port}
PersistentKeepalive = 5
"""


def write(path: str, content: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as handle:
        handle.write(content)


def generate_mesh(config: Config, mesh_nodes: List[Node], entry_node: Node) -> None:
    """Links the VPN nodes so that a player attached to node A can reach a
    vulnbox hosted on node B.

    Cryptokey routing is the only routing table WireGuard has: an address that
    appears in no peer's AllowedIPs simply has nowhere to go, and the packet is
    dropped without a word. So every subnet that lives behind a node has to be
    listed on the peers pointing at it - the teams it terminates, and, on the
    entry node, the organizers' and the checkers' own subnets.
    """
    if len(mesh_nodes) < 2:
        return

    keys = {}
    for index, node in enumerate(mesh_nodes, start=1):
        private_key, public_key = generate_keypair()
        keys[node.name] = {
            "private": private_key,
            "public": public_key,
            "ip": f"{MESH_NET}.{index}",
        }

    def mesh_port_of(node: Node) -> int:
        return node_port(node, config) + MESH_PORT_OFFSET

    psk_matrix = {}
    for i, first in enumerate(mesh_nodes):
        for second in mesh_nodes[i + 1:]:
            psk_matrix[(first.name, second.name)] = generate_preshared_key()

    def psk(a: str, b: str) -> str:
        return psk_matrix.get((a, b)) or psk_matrix[(b, a)]

    for node in mesh_nodes:
        own = keys[node.name]
        content = generate_wg_server_interface(
            own["private"], address=f"{own['ip']}/24", port=mesh_port_of(node)
        )
        for peer in mesh_nodes:
            if peer.name == node.name:
                continue
            peer_keys = keys[peer.name]
            routes = [f"{peer_keys['ip']}/32"]
            if "control" in peer.roles:
                # The game server lives on the control node and everybody
                # addresses it as 10.10.0.1. The player profiles only allow
                # 10.10.0.0/24, so that is exactly what has to cross the mesh -
                # and it does not overlap the mesh addresses themselves.
                routes.append("10.10.0.0/24")
            if peer.name == entry_node.name:
                # The admin and the checker profiles are all issued for the
                # entry node, so their addresses live behind it. Without these
                # the request reaches the game server and the answer has no way
                # back: the organizer sees a tunnel that is up and a network
                # that does not respond.
                routes.append(f"{ADMIN_NET}.0/24")
                routes.append(f"{CHECKER_NET}.0/24")
            for team in sorted(peer.teams):
                routes.append(f"10.60.{team}.0/24")
                routes.append(f"10.80.{team}.0/24")
            endpoint = mesh_endpoint(peer, config)
            content += generate_server_peer(
                peer_keys["public"],
                psk(node.name, peer.name),
                ", ".join(routes),
                endpoint=f"{endpoint}:{mesh_port_of(peer)}" if endpoint else None,
                keepalive=True,
            )
        write(f"configs/nodes/{node.name}/wgmesh.conf", content)

    print(f"Generated mesh configuration for {len(mesh_nodes)} nodes.")


def generate_checker_profiles(
    config: Config, server_public_key: str, entry_node: Node
) -> List[str]:
    """One VPN profile per remote checker node, so that a checker running
    anywhere can reach every vulnbox."""
    peers = []
    checker_nodes = [
        n for n in config.nodes if "checker" in n.roles and "control" not in n.roles
    ]
    for index, node in enumerate(checker_nodes, start=1):
        private_key, public_key = generate_keypair()
        preshared_key = generate_preshared_key()
        client_ip = f"{CHECKER_NET}.{index}"
        peers.append(generate_server_peer(public_key, preshared_key, f"{client_ip}/32"))
        write(
            f"configs/checkers/checker-{node.name}.conf",
            generate_client_config(
                private_key,
                client_ip,
                server_public_key,
                preshared_key,
                node_endpoint(entry_node, config),
                node_port(entry_node, config),
                allowed_ips="10.10.0.0/16, 10.60.0.0/16",
            ),
        )
    if checker_nodes:
        print(f"Generated {len(checker_nodes)} checker node profiles.")
    return peers


def generate(config: Config) -> None:
    # One server interface per node running a router. `router` is the role of a
    # node that runs one without terminating any player tunnel - the control
    # node, most of the time. A single machine declares no node at all.
    vpn_nodes = [node for node in config.nodes if node.runs_router()] or [
        Node(name="main", roles=["vpn"], public_address=config.server_addr)
    ]

    # Where a person or a checker dials in. A node that only carries a router
    # for the game server is a poor entry point: it terminates no tunnel and may
    # not even be meant to face anybody. Prefer a real vpn node and fall back to
    # whatever runs a router.
    entry_node = next((node for node in vpn_nodes if "vpn" in node.roles), vpn_nodes[0])

    # run.py decides which node terminates a team; with no vpn node to choose
    # from there is nothing to decide and everybody goes through the entry node.
    node_of = {team_id: node for node in vpn_nodes for team_id in node.teams}
    for team in config.teams:
        if team.id not in node_of:
            node_of[team.id] = entry_node
            entry_node.teams.append(team.id)

    server_keys = {node.name: generate_keypair() for node in vpn_nodes}
    # Peers are collected per node: a player only exists on the node that
    # terminates its tunnel.
    peers = {node.name: "" for node in vpn_nodes}

    def add_client(path: str, client_ip: str, node: Node, endpoint: str, port: int) -> None:
        """A profile on disk and the matching peer on the node it dials."""
        private_key, public_key = generate_keypair()
        preshared_key = generate_preshared_key()
        peers[node.name] += generate_server_peer(public_key, preshared_key, f"{client_ip}/32")
        server_public_key = server_keys[node.name][1]
        write(path, generate_client_config(
            private_key, client_ip, server_public_key, preshared_key, endpoint, port
        ))

    for team in config.teams:
        if team.nop:
            continue
        node = node_of[team.id]
        pins_config = []
        for profile_id in range(1, config.wireguard_profiles + 1):
            client_ip = f"10.80.{team.id}.{profile_id}"
            add_client(
                f"configs/team{team.id}/team{team.id}-{profile_id}.conf",
                client_ip, node, node_endpoint(node, config), node_port(node, config),
            )
            pins_config.append(
                {
                    "team_id": team.id,
                    "profile_id": profile_id,
                    "pin": generate_pin(),
                    "client_ip": client_ip,
                    "node": node.name,
                }
            )
        write(f"configs/team{team.id}/pins.json", json.dumps(pins_config, indent=4))

    # The organizers' profiles exist only on the node they dial. The same
    # address behind two nodes would leave the rest of the cluster with two ways
    # back and no way to choose, which is worse than one way in.
    for profile_id in range(1, config.wireguard_profiles + 1):
        add_client(
            f"configs/admins/admin-{profile_id}.conf",
            f"{ADMIN_NET}.{profile_id}", entry_node,
            admin_endpoint(entry_node, config), node_port(entry_node, config),
        )

    # Vulnbox tunnels: each VM dials the node that terminates its tunnel, which
    # is not necessarily the one it runs on.
    vm_node_of = {team_id: node.name for node in config.nodes for team_id in node.vm_teams}
    for team in config.teams:
        node = node_of[team.id]
        # `router` is the container name of the local router, so it can only be
        # used when the vulnbox runs on the very machine that terminates its
        # tunnel. Everything else dials the VPN node over the internet.
        colocated = vm_node_of.get(team.id, node.name) == node.name
        if colocated and not config.external_servers:
            endpoint, port = "router", 51820
        else:
            endpoint, port = node_endpoint(node, config), node_port(node, config)
        add_client(
            f"configs/servers/server-{team.id}.conf", f"10.60.{team.id}.1",
            node, endpoint, port,
        )

    # The checker profiles dial the entry node, so that is where their peers
    # have to live.
    peers[entry_node.name] += "".join(
        generate_checker_profiles(config, server_keys[entry_node.name][1], entry_node)
    )

    for node in vpn_nodes:
        content = generate_wg_server_interface(server_keys[node.name][0])
        write(f"configs/nodes/{node.name}/wg0.conf", content + peers[node.name])
    generate_mesh(config, vpn_nodes, entry_node)

    # The local node uses configs/wg0.conf directly; the other nodes get their
    # directory shipped by `run.py node sync`. wg0.conf comes last: its presence
    # is what says that the generation went through.
    local_node = os.environ.get("NODE_NAME", "")
    if local_node not in server_keys:
        local_node = vpn_nodes[0].name
    for name in ("wgmesh.conf", "wg0.conf"):
        path = f"configs/nodes/{local_node}/{name}"
        if os.path.exists(path):
            shutil.copyfile(path, f"configs/{name}")


def main():
    if os.path.exists("configs/wg0.conf"):
        print("Configuration already generated. Exiting.")
        return
    # Leftovers of a run that did not get to the end
    shutil.rmtree("configs", ignore_errors=True)
    generate(load_config_from_env())
    print("WireGuard configurations successfully generated in configs directory.")


if __name__ == "__main__":
    main()
