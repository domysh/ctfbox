#!/usr/bin/env python3
from __future__ import annotations
import argparse
import sys
import os
import subprocess
import json
import secrets
import shutil
import shlex
import base64
import functools
import glob
import zlib
import hashlib
import platform
from collections import Counter
from dataclasses import dataclass, field, asdict, fields
from datetime import datetime
from typing import List, Optional, Dict, Any

try:
    import readline  # For allow any size of input 0_0 Strange python

    readline.set_history_length(0)
except Exception:
    pass

pref = "\033["
reset = f"{pref}0m"


def known_fields(cls, data: Dict[str, Any]) -> Dict[str, Any]:
    """Drops the keys a dataclass does not have: config.json is also written by
    the game server and by the web editor, a field only they know about must not
    crash us."""
    known = {f.name for f in fields(cls)}
    return {key: value for key, value in data.items() if key in known}


@dataclass
class Team:
    id: int
    name: str
    token: str
    nop: bool = False
    image: str = ""


ALL_ROLES = ["control", "vpn", "vm", "checker"]

# Incus can run a team box either as a system container (fast, shares the host
# kernel) or as a real virtual machine (its own kernel, stronger isolation, but
# it needs KVM on the host).
INCUS_MODES = ["incus", "incus-vm"]
VM_MODES = INCUS_MODES + ["privileged", "none"]


def uses_incus(config: "Config") -> bool:
    return config.vm_mode in INCUS_MODES


def incus_instance_type(config: "Config") -> str:
    return "virtual-machine" if config.vm_mode == "incus-vm" else "container"


@dataclass
class Node:
    """One machine of the deployment.

    A configuration without nodes describes a single all-in-one machine, which
    is what `./run.py start` has always produced; declaring nodes splits the
    same game over several machines.
    """

    name: str
    roles: List[str] = field(default_factory=lambda: list(ALL_ROLES))
    address: str = ""
    public_address: str = ""
    ssh: str = ""
    path: str = "~/ctfbox"
    # Deploy this node on the machine running the command, as its own compose
    # project. It is how several nodes can share one host, which is what the
    # bundled simulation does; on a real cluster you want `ssh` instead.
    local: bool = False
    # Overrides the global wireguard_port. Only needed when two VPN nodes share
    # a host and cannot both publish the same port.
    wireguard_port: Optional[int] = None
    weight: int = 1
    checker_concurrency: int = 0
    # Explicit team pinning. `teams` applies to every assignment the node takes
    # part in; `vm_teams` overrides it for the vulnbox placement only, so that
    # tunnels and VMs can be spread differently.
    teams: List[int] = field(default_factory=list)
    vm_teams: List[int] = field(default_factory=list)

    def has_role(self, role: str) -> bool:
        return role in self.roles


@dataclass
class Config:
    gameserver_token: str = ""
    server_addr: str = ""
    wireguard_port: int = 51000
    wireguard_profiles: int = 10
    dns: str = "1.1.1.1"
    tick_time: int = 120
    flag_expire_ticks: int = 5
    initial_service_score: int = 5000
    max_flags_per_request: int = 3000
    submission_timeout: float = 0.03
    network_limit_bandwidth: str = "50mbit"
    max_vm_cpus: str = "1"
    max_vm_mem: str = "2G"
    teams: List[Team] = field(default_factory=list)
    vm_mode: str = "incus"
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    scoreboard_freeze_time: Optional[str] = None
    max_disk_size: Optional[str] = None
    gameserver_exposed_port: Optional[str] = None
    credential_server: Optional[str] = None
    debug: bool = False
    grace_time: int = 0
    checker_concurrency: int = 0
    checker_timeout: int = 30
    traffic_monitor: bool = True
    # Full packet capture on the routers. Off by default: it records the
    # players' real traffic, which is a deliberate decision and costs disk.
    pcap: bool = False
    # Size of the capture ring on every router, in MB. The oldest files are
    # dropped when it is reached, so the disk usage is bounded whatever happens.
    pcap_max_size: int = 512
    # Where the checkers live, relative to this file. Handy to run a game with a
    # different set of services without touching the repository.
    checkers_dir: str = "./gameserver/checkers"
    nodes: List[Node] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> Config:
        values = known_fields(cls, data)
        values["teams"] = [
            Team(**known_fields(Team, team)) for team in data.get("teams") or []
        ]
        values["nodes"] = [
            Node(**known_fields(Node, node)) for node in data.get("nodes") or []
        ]
        return cls(**values)

    @classmethod
    def from_json_file(cls, filepath: str) -> Config:
        with open(filepath, "r") as f:
            return cls.from_dict(json.load(f))

    def save_to_file(self, filepath: str) -> None:
        with open(filepath, "w") as f:
            json.dump(asdict(self), f, indent=4)


def dir_sha_hash(path: str) -> str:
    if not os.path.isdir(path):
        return ""
    digests = {}
    for root, _, files in os.walk(path):
        for name in files:
            file_path = os.path.join(root, name)
            with open(file_path, "rb") as f:
                digests[file_path] = hashlib.sha256(f.read()).hexdigest()
    listing = ":".join(f"{name}:{digests[name]}" for name in sorted(digests))
    return hashlib.sha256(listing.encode()).hexdigest()


class g:
    name = "CTFBox"
    # Overridable so that a second game (the bundled simulation, a staging run)
    # can share the machine with a real one: it namespaces the compose project,
    # the container names and the volumes.
    # Note: the prebuilt VM image name is also derived from it and is hardcoded
    # in vm/Dockerfile, so a non default project cannot build VM images.
    project_name = os.environ.get("CTFBOX_PROJECT", "ctfbox")
    composefile = f".{project_name}-compose.yml"
    container_name = f"{project_name}-gameserver"
    # Overridable so that a second game (the bundled simulation, a staging run)
    # can live next to a real one without ever touching its config.
    config_file = os.environ.get("CTFBOX_CONFIG", "config.json")
    prebuild_image = f"{project_name}-prebuilder"
    prebuilded_container = f"{project_name}-prebuilded"
    prebuilt_image = (
        f"{project_name}-vm-base"  # this is dynamic here, but it needs to be
    )
    # manually changed in the FROM in vm/Dockerfile
    # and in the .gitignore
    secrets_dir = f".{project_name}-secrets-tmp"
    # Generated WireGuard material. Namespaced with the project so that a second
    # game on the same machine can never overwrite the profiles of a running
    # one: those hold private keys that exist nowhere else.
    configs_dir = (
        "./router/configs"
        if project_name == "ctfbox"
        else f"./router/configs-{project_name}"
    )
    # What the generated files were built from. Namespaced for the same reason:
    # sharing it would make one game regenerate the keys of the other.
    deploy_info = (
        ".deploy_info" if project_name == "ctfbox" else f".{project_name}-deploy_info"
    )


def is_linux():
    return (
        "linux" in sys.platform and "microsoft-standard" not in platform.uname().release
    )


# Terminal colors


class colors:
    red = "31m"
    green = "32m"
    yellow = "33m"
    white = "37m"


def compose_value(value: Any) -> Any:
    """Compose expands $VARIABLES in every string: ours are all literal."""
    if isinstance(value, dict):
        return {key: compose_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [compose_value(item) for item in value]
    if isinstance(value, str):
        return value.replace("$", "$$")
    return value


def puts(text, *args, color=colors.white, is_bold=False, **kwargs):
    print(f"{pref}{1 if is_bold else 0};{color}{text}{reset}", *args, **kwargs)


def die(text: str) -> None:
    puts(text, color=colors.red)
    sys.exit(1)


def cmd_check(program, get_output=False, print_output=False):
    if get_output:
        return subprocess.getoutput(program)
    output = None if print_output else subprocess.DEVNULL
    return subprocess.call(program, stdout=output, stderr=output, shell=True) == 0


def gen_args():
    # Main parser
    parser = argparse.ArgumentParser(description=f"{g.name} Manager")

    subcommands = parser.add_subparsers(
        dest="command", help="Command to execute", required=True
    )

    # Compose Command
    parser_compose = subcommands.add_parser("compose", help="Run docker compose command")
    parser_compose.add_argument(
        "compose_args",
        nargs=argparse.REMAINDER,
        help="Arguments to pass to docker compose",
        default=[],
    )

    # Start Command
    parser_start = subcommands.add_parser(
        "start",
        help=f"Start {g.name} (every node of the cluster, if the config declares any)",
    )
    parser_start.add_argument(
        "--config-only", "-C", action="store_true", help="Only generate config file"
    )

    # Stop Command
    subcommands.add_parser(
        "stop", help=f"Stop {g.name} (every node of the cluster)"
    )
    # Wg config gen command
    subcommands.add_parser(
        "wg-gen", help="Generate wireguard configs if not exists or config changed"
    )

    # Restart Command
    parser_restart = subcommands.add_parser("restart", help=f"Restart {g.name} (every node)")
    parser_restart.add_argument(
        "--logs",
        required=False,
        action="store_true",
        help=f"Show {g.name} logs",
        default=False,
    )

    # Clear Command
    parser_clear = subcommands.add_parser("clear", help="Clear data")
    parser_clear.add_argument(
        "--all", "-A", action="store_true", help="Clear everything"
    )
    parser_clear.add_argument(
        "--config", "-c", action="store_true", help="Clear config file"
    )
    parser_clear.add_argument(
        "--team-vms", "-T", action="store_true", help="Clear all VMs related data"
    )
    parser_clear.add_argument(
        "--wireguard", "-W", action="store_true", help="Clear wireguard data"
    )
    parser_clear.add_argument(
        "--checkers-data", "-C", action="store_true", help="Clear checkers data"
    )
    parser_clear.add_argument(
        "--gameserver-data", "-G", action="store_true", help="Clear gameserver data"
    )

    subcommands.add_parser("listvms", help="List team VMs")

    parser_resetvm = subcommands.add_parser(
        "resetvm",
        help="Reset a team VM to the state it started the game in",
    )
    parser_resetvm.add_argument(
        "team_id",
        type=int,
        nargs="+",
        help="ID of the team(s) whose VM to reset (use listvms to see the IDs)",
    )
    parser_resetvm.add_argument(
        "--yes", "-y", action="store_true", help="Do not ask for confirmation"
    )

    parser_vmshell = subcommands.add_parser("vmshell", help="Open a shell in the specified team VM")
    parser_vmshell.add_argument(
        "team_id",
        type=int,
        help="ID of the team whose VM to access (use listvms to see the IDs)",
    )
    parser_vmshell.add_argument(
        "vmshell_args",
        nargs=argparse.REMAINDER,
        help="Arguments to pass to exec command for team vms",
        default=[],
    )

    # Status Command
    subcommands.add_parser("status", help="Show status")

    # Distributed deployment commands
    parser_node = subcommands.add_parser(
        "node", help="Manage the nodes of a distributed deployment"
    )
    parser_node.add_argument(
        "node_action",
        choices=["list", "sync", "up", "down", "logs", "ps", "exec", "compose-file"],
        help="Action to run on the node(s)",
    )
    parser_node.add_argument(
        "node_name",
        nargs="?",
        default=None,
        help="Node name, or 'all' to act on every node",
    )
    parser_node.add_argument(
        "node_args",
        nargs=argparse.REMAINDER,
        default=[],
        help="Arguments for the 'exec' action (passed to docker compose)",
    )

    subcommands.add_parser(
        "deploy", help="Deploy the whole cluster: control node first, then the others"
    )

    return parser.parse_args(sys.argv[1:] or ["start"])


def get_deploy_info() -> dict:
    if not os.path.isfile(g.deploy_info):
        return {}
    with open(g.deploy_info) as f:
        return json.load(f)


def set_deploy_info(data: dict):
    with_changes = {**get_deploy_info(), **data}
    with open(g.deploy_info, "w") as f:
        json.dump(with_changes, f, indent=4)


@functools.cache
def compose_binary() -> List[str]:
    """The docker compose command of this machine, after checking it works."""
    if not cmd_check("docker --version"):
        die("docker not found! please install docker!")
    if not cmd_check("docker ps"):
        die("Cannot use docker, the user hasn't the permission or docker isn't running")
    if cmd_check("docker compose version"):
        return ["docker", "compose"]
    if cmd_check("docker-compose version"):
        return ["docker-compose"]
    die("docker compose not found! please install docker compose!")


def composecmd(*args: str, file=None, project=None, check=True) -> bool:
    """Runs docker compose. A failure ends run.py unless `check` is off."""
    command = [
        *compose_binary(),
        "-p", project or g.project_name,
        "-f", file or g.composefile,
        *args,
    ]
    succeeded = subprocess.call(command) == 0
    if check and not succeeded:
        sys.exit(1)
    return succeeded


def check_already_running():
    return g.container_name in cmd_check(
        f'docker ps --filter "name=^{g.container_name}$"', get_output=True
    )


def require_running():
    if not check_already_running():
        die(f"{g.name} is not running!")


def prebuilt_exists():
    return cmd_check(f"docker image inspect {g.prebuilt_image}")


def volume_exists(name: str) -> bool:
    return cmd_check(f"docker volume inspect {g.project_name}_{name}")


def remove_volume(name: str) -> bool:
    return cmd_check(f"docker volume rm -f {g.project_name}_{name}")


def invalid_vm_mode():
    puts(
        "Invalid vm mode, please use one of: " + ", ".join(VM_MODES),
        color=colors.red,
    )
    puts(
        "  incus      - team boxes are Incus system containers (default)\n"
        "  incus-vm   - team boxes are real Incus virtual machines (needs KVM)\n"
        "  privileged - team boxes are privileged Docker containers\n"
        "  none       - CTFBox runs no team box at all",
        color=colors.yellow,
    )


# ---------------------------------------------------------------------------
# Cluster topology
# ---------------------------------------------------------------------------


def effective_nodes(config: Config) -> List[Node]:
    """The nodes taking part in the game.

    With no `nodes` in config.json this returns a single machine holding every
    role, which is exactly the classic single host deployment.
    """
    if not config.nodes:
        return [
            Node(
                name="main",
                roles=list(ALL_ROLES),
                address=config.server_addr,
                public_address=config.server_addr,
            )
        ]
    nodes = config.nodes
    for node in nodes:
        node.roles = node.roles or list(ALL_ROLES)
        node.public_address = node.public_address or node.address
    if not any(node.has_role("control") for node in nodes):
        nodes[0].roles = list(nodes[0].roles) + ["control"]
    # The control node always runs a router, whether or not it terminates
    # player tunnels: the game server drives the network through the unix
    # socket that router shares with it, and the exposed scoreboard port is
    # published by it. The `router` role is the one that means "runs a router
    # but takes no team tunnels", so adding it never moves a team.
    for node in nodes:
        if node.has_role("control") and not (
            node.has_role("vpn") or node.has_role("router")
        ):
            node.roles = list(node.roles) + ["router"]
    return nodes


def control_node(config: Config) -> Node:
    nodes = effective_nodes(config)
    for node in nodes:
        if node.has_role("control"):
            return node
    return nodes[0]


def is_control_node(config: Config, node: Node) -> bool:
    return node.name == control_node(config).name


def runs_router(node: Node) -> bool:
    return node.has_role("vpn") or node.has_role("router")


def get_node(config: Config, name: str) -> Node:
    for node in effective_nodes(config):
        if node.name == name:
            return node
    puts(f"Unknown node '{name}'", color=colors.red)
    puts(
        "Known nodes: " + ", ".join(n.name for n in effective_nodes(config)),
        color=colors.yellow,
    )
    sys.exit(1)


def assign_teams(config: Config, role: str) -> Dict[str, List[int]]:
    """Spreads the teams over the nodes holding `role`.

    Explicit pins in the configuration win, the rest is a weighted round robin
    so that a bigger machine takes a bigger share of the load. A team is always
    assigned once: for the vulnboxes a `vm_teams` pin beats a `teams` one,
    otherwise the first node that claims the team keeps it.
    """
    nodes = [node for node in effective_nodes(config) if node.has_role(role)]
    if not nodes:
        return {}

    assignment: Dict[str, List[int]] = {node.name: [] for node in nodes}
    unassigned = [team.id for team in config.teams]

    def pin(node: Node, teams: List[int]) -> None:
        for team_id in teams:
            if team_id in unassigned:
                unassigned.remove(team_id)
                assignment[node.name].append(team_id)

    if role == "vm":
        for node in nodes:
            pin(node, node.vm_teams)
    for node in nodes:
        if role != "vm" or not node.vm_teams:
            pin(node, node.teams)

    slots = [node.name for node in nodes for _ in range(max(node.weight, 1))]
    for index, team_id in enumerate(unassigned):
        assignment[slots[index % len(slots)]].append(team_id)
    return assignment


def validate_topology(config: Config) -> List[str]:
    """Returns the problems found in the `nodes` section, as human readable
    warnings. A single machine deployment never produces any."""
    nodes = effective_nodes(config)
    warnings: List[str] = []

    controls = [node.name for node in nodes if node.has_role("control")]
    if len(controls) > 1:
        warnings.append(
            f"{len(controls)} nodes declare the 'control' role ({', '.join(controls)}): "
            "exactly one node owns the database and the game server."
        )

    for name, count in Counter(node.name for node in nodes).items():
        if count > 1:
            warnings.append(f"Duplicated node name '{name}'.")

    for node in nodes:
        if not node.has_role("control") and not node.ssh and not node.local:
            warnings.append(
                f"Node '{node.name}' is never deployed: it has no 'ssh' target and is "
                'not marked "local": true, so `deploy` skips it and nothing of it ever '
                f"runs. Add an ssh target, mark it local if it shares this machine, or "
                f"run './run.py node up {node.name}' on that machine yourself."
            )
        if not node.address and not node.public_address:
            warnings.append(
                f"Node '{node.name}' has no address"
                + (
                    ": the players, the vulnboxes and the other nodes would not know "
                    "where to connect."
                    if runs_router(node)
                    else "."
                )
            )
        elif node.ssh and "@" not in node.ssh and not node.address:
            warnings.append(
                f"Node '{node.name}' gives ssh as a bare username: it will connect to "
                f"'{ssh_target(node)}', falling back to the public address because the "
                "node has no internal address."
            )

    local_ports: Dict[int, List[str]] = {}
    for node in nodes:
        if not is_control_node(config, node) and not node.local:
            continue  # a node on its own machine owns its ports
        if runs_router(node):
            port = node_wireguard_port(config, node)
            local_ports.setdefault(port, []).append(node.name)
            if is_multinode(config):  # the node to node mesh
                local_ports.setdefault(port + 1, []).append(node.name)
    clashes = {
        tuple(names): port
        for port, names in reversed(local_ports.items())
        if len(names) > 1
    }
    for owners, port in clashes.items():
        warnings.append(
            f"Nodes {', '.join(owners)} share this machine and all want UDP {port}: "
            "only one of them can bind it. Every node takes its 'wireguard_port' and "
            "the one after it, so keep them at least 2 apart."
        )

    unknown_roles = {
        role
        for node in nodes
        for role in node.roles
        if role not in ALL_ROLES and role != "router"
    }
    if unknown_roles:
        warnings.append(
            f"Unknown roles {sorted(unknown_roles)}: valid roles are {ALL_ROLES}."
        )
    return warnings


def print_topology_warnings(config: Config) -> None:
    for warning in validate_topology(config):
        puts(f"WARNING: {warning}", color=colors.yellow)


# 10.80.253.0/24 belongs to the organizers and 10.60.253.253 to the router, so
# the teams stop right before them.
MAX_TEAM_ID = 252
MAX_WIREGUARD_PROFILES = 252


def require_valid(config: Config) -> None:
    """Refuses a configuration that would generate overlapping networks."""
    problems = [
        f"Team id {team_id} is used {count} times"
        for team_id, count in Counter(team.id for team in config.teams).items()
        if count > 1
    ]
    problems += [
        f"Team id {team.id} is out of range: ids go from 0 to {MAX_TEAM_ID}"
        for team in config.teams
        if not 0 <= team.id <= MAX_TEAM_ID
    ]
    if not 1 <= config.wireguard_profiles <= MAX_WIREGUARD_PROFILES:
        problems.append(f"wireguard_profiles must be between 1 and {MAX_WIREGUARD_PROFILES}")
    if problems:
        die(f"{g.config_file} cannot work:\n  " + "\n  ".join(problems))
    if config.vm_mode not in VM_MODES:
        invalid_vm_mode()
        sys.exit(1)
    print_topology_warnings(config)


def teams_of_node(config: Config, node: Node, role: str) -> List[Team]:
    assigned = assign_teams(config, role).get(node.name, [])
    return [team for team in config.teams if team.id in assigned]


def nodes_payload(config: Config) -> str:
    """The topology handed to the router container so that confgen.py can build
    the per node WireGuard configurations.

    Both assignments travel with it: which node terminates a team's tunnels
    (`teams`) and which node hosts its vulnbox (`vm_teams`). They are
    independent on purpose - several VM nodes may hang off a single VPN node.
    """
    vpn_assignment = assign_teams(config, "vpn")
    vm_assignment = assign_teams(config, "vm")
    payload = []
    for node in effective_nodes(config):
        payload.append(
            {
                "name": node.name,
                "roles": node.roles,
                "address": node.address,
                "public_address": node.public_address or node.address,
                "wireguard_port": node_wireguard_port(config, node),
                "weight": node.weight,
                "teams": sorted(vpn_assignment.get(node.name, [])),
                "vm_teams": sorted(vm_assignment.get(node.name, [])),
            }
        )
    return json.dumps(payload, separators=(",", ":"))


def compose_file_for(node: Node, config: Config) -> str:
    if is_control_node(config, node):
        return g.composefile
    return f".{g.project_name}-compose.{node.name}.yml"


# Inside the game network the game server always answers on this address. The
# cluster API (:8082) is never published on any host: a remote node reaches it
# through the tunnels, which is also what keeps it out of reach of the players.
GAMESERVER_GAME_IP = "10.10.0.1"


def control_url(config: Config, node: Node) -> str:
    """How a node reaches the control node.

    On the control node itself that is plain Docker DNS. Everywhere else it goes
    over WireGuard: the node to node mesh for a router, the checker profile for
    a checker node. Using the node's public address instead would need port 8082
    open on the internet, which is exactly what should not happen.
    """
    if is_control_node(config, node):
        return "http://gameserver"
    return f"http://{GAMESERVER_GAME_IP}"


def is_multinode(config: Config) -> bool:
    return len(effective_nodes(config)) > 1


def write_compose(
    config: Config,
    node: Optional[Node] = None,
    incus_unless_stopped: bool = True,
) -> str:
    target = node or control_node(config)
    is_control = is_control_node(config, target)
    multinode = is_multinode(config)

    vm_teams = teams_of_node(config, target, "vm")
    docker_teams = vm_teams if config.vm_mode == "privileged" else []
    spawn_incus = uses_incus(config) and bool(vm_teams)
    wireguard_port = node_wireguard_port(config, target)

    cleanup_secrets()
    if docker_teams:
        os.makedirs(g.secrets_dir)
        for team in docker_teams:
            with open(f"{g.secrets_dir}/token_{team.id}", "w") as f:
                f.write(team.token)

    router_service = {
        "hostname": "router",
        "dns": [config.dns],
        "build": "./router",
        "cap_add": [
            "NET_ADMIN",
            "SYS_MODULE",
            "SYS_ADMIN",
        ],
        "sysctls": [
            "net.ipv4.ip_forward=1",
            "net.ipv4.tcp_timestamps=0",
            "net.ipv4.conf.all.rp_filter=1",
            "net.ipv6.conf.all.forwarding=0",
        ],
        "environment": {
            # Who owns the profiles the router generates. Only the control node
            # does that: the files of the others arrive with the right owner.
            **(
                {
                    "PUID": os.getuid() if is_linux() else 0,
                    "PGID": os.getgid() if is_linux() else 0,
                }
                if is_control
                else {}
            ),
            "RATE_NET": config.network_limit_bandwidth,
            "TEAM_IDS": ",".join(str(team.id) for team in config.teams),
            "NOP_TEAMS": ",".join(str(team.id) for team in config.teams if team.nop),
            "CONFIG_PER_TEAM": config.wireguard_profiles,
            "PUBLIC_IP": config.server_addr,
            "PUBLIC_PORT": config.wireguard_port,
            "EXTERNAL_SERVERS": "1" if config.vm_mode == "none" else "0",
            "NODE_NAME": target.name,
            "NODES": nodes_payload(config) if config.nodes else "",
            "GAMESERVER_TOKEN": config.gameserver_token,
            "CONTROL_ADDR": control_url(config, target),
            "TRAFFIC_MONITOR": "1" if config.traffic_monitor else "0",
            "PCAP": "1" if config.pcap else "0",
            "PCAP_MAX_SIZE": config.pcap_max_size,
        },
        "volumes": [
            # `unixsk` is a named volume: SELinux relabel flags like :z are a
            # bind mount option, and compose warns about them here.
            "unixsk:/unixsk",
            # A remote node receives its own interface as `configs/wg0.conf`; a
            # node sharing this machine with the control node reads it straight
            # out of its own directory, so the two do not overwrite each other.
            f"{router_configs_dir(config, target)}:/app/configs:z",
            *(["pcap-data:/pcap"] if config.pcap else []),
        ],
        "restart": "unless-stopped",
        # Lets a node dial another node that lives on the same machine, which is
        # how the bundled simulation runs three of them side by side.
        "extra_hosts": ["host.docker.internal:host-gateway"],
        "networks": {
            "internalnet": {"priority": 10},
            "externalnet": {"priority": 1},
            **{f"vm-team{team.id}": {} for team in docker_teams},
        },
        "ports": [
            f"{wireguard_port}:51820/udp",
            *([f"{wireguard_port + 1}:{wireguard_port + 1}/udp"] if multinode else []),
            *(
                [f"{config.gameserver_exposed_port}:80"]
                if config.gameserver_exposed_port and is_control
                else []
            ),
        ],
    }

    gameserver_service = {
        "hostname": "gameserver",
        "dns": [config.dns],
        "build": "./gameserver",
        "restart": "unless-stopped",
        "init": True,  # reaps what the checkers leave behind
        "container_name": g.container_name,
        "cap_add": ["NET_ADMIN"],
        "environment": {
            "CTFBOX_NODE": target.name,
            "CTFBOX_ROLE": "control",
            "NODES": nodes_payload(config),
            **(
                {"CTFBOX_CONCURRENCY": target.checker_concurrency}
                if target.checker_concurrency
                else {}
            ),
        },
        # The game server talks to the router over a unix socket as soon as it
        # starts, so it waits for the router to be ready (a control node always
        # runs one); the database is awaited in code instead.
        "depends_on": {
            "router": {"condition": "service_healthy"},
            "database": {"condition": "service_started"},
        },
        "networks": ["internalnet", "databasenet"],
        "volumes": [
            f"{config.checkers_dir}:/app/checkers:z",
            "unixsk:/unixsk",
            f"./{g.config_file}:/app/config.json:z",
        ],
    }

    # A dedicated checker node: a WireGuard sidecar puts it inside the game
    # network, the game server binary runs in worker mode next to it.
    checker_services = {
        "checkervpn": {
            "build": "./checkervpn",
            "restart": "unless-stopped",
            "cap_add": ["NET_ADMIN", "SYS_MODULE"],
            "sysctls": ["net.ipv4.conf.all.src_valid_mark=1"],
            "dns": [config.dns],
            # Same reason as the router: it has to be able to dial a node that
            # shares the machine with it.
            "extra_hosts": ["host.docker.internal:host-gateway"],
            "volumes": [
                f"{g.configs_dir}/checkers/checker-{target.name}.conf:/config/checker.conf:ro",
            ],
            "networks": ["externalnet"],
        },
        "checker": {
            "build": "./gameserver",
            "restart": "unless-stopped",
            "init": True,
            "depends_on": ["checkervpn"],
            "network_mode": "service:checkervpn",
            "environment": {
                "CTFBOX_ROLE": "worker",
                "CTFBOX_NODE": target.name,
                "CTFBOX_CONTROL": control_url(config, target),
                "CTFBOX_CONCURRENCY": target.checker_concurrency or config.checker_concurrency,
            },
            "volumes": [
                f"{config.checkers_dir}:/app/checkers:z",
                f"./{g.config_file}:/app/config.json:ro",
            ],
        },
    }

    services: Dict[str, Any] = {}
    if runs_router(target):
        services["router"] = router_service
    if is_control:
        services["database"] = {
            "hostname": f"{g.project_name}-database",
            "dns": [config.dns],
            "image": "postgres:17",
            "restart": "unless-stopped",
            "environment": {
                "POSTGRES_USER": "user",
                "POSTGRES_PASSWORD": "pass",
                "POSTGRES_DB": "db",
            },
            "volumes": ["db-data:/var/lib/postgresql/data"],
            # Shared with the game server only: the credentials are not a secret,
            # and the team boxes can reach whatever is on the other networks.
            "networks": ["databasenet"],
        }
        services["gameserver"] = gameserver_service
        if config.credential_server:
            services["credentials"] = {
                "hostname": "credentials",
                "dns": [config.dns],
                "build": "./credentials",
                "restart": "unless-stopped",
                "ports": [f"{config.credential_server}:4040"],
                "depends_on": ["router"],
                "networks": ["internalnet"],
                "volumes": [
                    f"./{g.config_file}:/app/config.json:ro",
                    f"{g.configs_dir}:/app/router/configs:ro",
                ],
            }
    if target.has_role("checker") and not is_control:
        services.update(checker_services)
    if spawn_incus:
        services["incus"] = {
            "hostname": "incus",
            "dns": [config.dns],
            "build": "./incus",
            # `externalnet` keeps the priority it always had, so the default
            # route of the container does not move; `internalnet` is only there
            # so the game server can ask this node to reset one box.
            "networks": {
                "externalnet": {"priority": 10},
                "internalnet": {"priority": 1},
            },
            "stop_signal": "SIGWINCH",
            **({"restart": "unless-stopped"} if incus_unless_stopped else {}),
            "pid": "host",
            "cgroup": "host",
            "environment": {
                "NODE_TEAMS": ",".join(str(team.id) for team in vm_teams),
                "NODE_NAME": target.name,
                "INCUS_INSTANCE_TYPE": incus_instance_type(config),
                "GAMESERVER_TOKEN": config.gameserver_token,
            },
            "security_opt": [
                "seccomp=unconfined",
                "apparmor=unconfined",
                "label=disable",
            ],
            "sysctls": [
                "net.ipv4.ip_forward=1",
            ],
            "volumes": [
                f"./{g.config_file}:/config.json:ro",
                f"{g.configs_dir}:/router/configs:ro",
                "./vm:/vmdata:ro",
                "/dev:/dev:z",
                "/sys/fs/cgroup:/sys/fs/cgroup:z",
                "/lib/modules:/lib/modules:ro",
                "incus-data:/var/lib/incus",
            ],
            "privileged": True,
            "ulimits": {"nofile": {"soft": 1048576, "hard": 1048576}},
        }
    for team in docker_teams:
        services[f"team{team.id}"] = {
            "hostname": f"team{team.id}",
            "dns": [config.dns],
            "build": {
                "context": "./",
                "dockerfile": "./vm/Dockerfile",
                "secrets": [f"token_team_{team.id}"],
                "args": {
                    "TEAM_ID": team.id,
                    "TEAM_NAME": team.name,
                },
            },
            **({"storage_opt": {"size": config.max_disk_size}} if config.max_disk_size else {}),
            "privileged": True,
            "restart": "unless-stopped",
            **({"depends_on": ["router"]} if runs_router(target) else {}),
            "networks": [f"vm-team{team.id}"],
            "deploy": {
                "resources": {
                    "limits": {
                        "cpus": str(config.max_vm_cpus),
                        "memory": config.max_vm_mem,
                    }
                }
            },
        }

    compose = {
        "services": services,
        "secrets": {
            f"token_team_{team.id}": {"file": f"{g.secrets_dir}/token_{team.id}"}
            for team in docker_teams
        },
        "volumes": {
            "unixsk": {},
            "db-data": {},
            "incus-data": {},
            **({"pcap-data": {}} if config.pcap else {}),
        },
        "networks": {
            "externalnet": {},
            "internalnet": {},
            "databasenet": {},
            **{f"vm-team{team.id}": {} for team in docker_teams},
        },
    }
    compose_path = compose_file_for(target, config)
    with open(compose_path, "w") as f:
        # JSON is valid YAML, and it needs no quoting rules of our own.
        json.dump(compose_value(compose), f, indent=2)
    return compose_path


def remove_file(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def remove_game_volumes() -> None:
    remove_volume("db-data")
    remove_volume("pcap-data")


def remove_checkers_data() -> None:
    checkers_dir = read_config().checkers_dir if config_exists() else Config.checkers_dir
    for path in glob.glob(f"{checkers_dir}/*/flag_ids"):
        shutil.rmtree(path, ignore_errors=True)


CLEANERS = {
    "game": ("database and packet captures", remove_game_volumes),
    "wireguard": (
        f"wireguard configs ({g.configs_dir})",
        lambda: shutil.rmtree(g.configs_dir, ignore_errors=True),
    ),
    "checkers": ("checkers data", remove_checkers_data),
    "config": (g.config_file, lambda: remove_file(g.config_file)),
    "prebuilded": (
        "prebuilded container",
        lambda: cmd_check(f"docker container rm {g.prebuilded_container}"),
    ),
    "prebuilder": (
        "prebuilder image",
        lambda: cmd_check(f"docker image rm {g.prebuild_image}"),
    ),
    "prebuilt": (
        "prebuilt image",
        lambda: cmd_check(f"docker image rm {g.prebuilt_image}"),
    ),
    "incus": ("incus data", lambda: remove_volume("incus-data")),
}
VM_DATA = ("prebuilded", "prebuilder", "prebuilt", "incus")


def clear_data(*what: str) -> None:
    for name in what:
        label, remove = CLEANERS[name]
        puts(f"Removing {label}", color=colors.yellow)
        remove()


def generate_teams_array(number_of_teams: int, enable_nop_team: bool) -> List[Team]:
    teams = [
        Team(id=i, name=f"Team {i}", token=secrets.token_hex(32))
        for i in range(number_of_teams + enable_nop_team)
    ]
    if enable_nop_team:
        teams[0].name = "Nop Team"
        teams[0].nop = True
    return teams


def get_input(prompt: str, default=None, default_prompt: str | None = None):
    return input(f"{prompt} (default={default_prompt or default}): ").strip() or default


def ask_required(prompt: str) -> str:
    while True:
        value = input(f"{prompt} (REQUIRED, no default): ").strip()
        if value:
            return value


def ask_number(prompt: str, default, minimum=0, maximum=None):
    """Asks until it gets a number of the same type as the default."""
    if maximum is not None:
        prompt += f", >= {minimum} and <= {maximum}"
    while True:
        try:
            value = type(default)(get_input(prompt, default))
        except ValueError:
            puts("That is not a valid number", color=colors.red)
            continue
        if value >= minimum and (maximum is None or value <= maximum):
            return value
        puts("That number is out of range", color=colors.red)


def ask_yes(prompt: str, default: str) -> bool:
    return get_input(prompt, default).lower().startswith("y")


def ask_time(prompt: str) -> Optional[str]:
    """Asks for a moment in the only format the game server reads: RFC 3339."""
    while True:
        value = get_input(f"{prompt}, e.g. 2025-06-01T09:00:00+02:00")
        if value is None:
            return None
        try:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            puts("That is not a valid date", color=colors.red)
            continue
        if moment.tzinfo is not None:
            return moment.isoformat(timespec="seconds")
        puts("The time zone is missing (+02:00, or Z for UTC)", color=colors.red)


def config_from_editor() -> Config:
    puts("Open the web editor at: https://ctfbox.domy.sh/editor", color=colors.green)
    puts(
        "Configure your settings and then click 'Copy Compressed Config'",
        color=colors.green,
    )
    puts("Paste the base64 compressed config below:", color=colors.yellow)
    try:
        raw = zlib.decompress(base64.b64decode(input().strip()))
        return Config.from_dict(json.loads(raw))
    except (ValueError, TypeError, zlib.error) as e:
        die(
            f"Error decoding configuration: {e}\n"
            "Please try again with valid base64 compressed config"
        )


def config_input() -> Config:
    if ask_yes("Do you want to use the web editor?", "yes"):
        return config_from_editor()

    c = Config()
    number_of_teams = ask_number("Number of teams", 4, 0, 249)
    enable_nop_team = ask_yes("Enable NOP team?", "yes")
    c.teams = generate_teams_array(number_of_teams, enable_nop_team)

    c.wireguard_port = ask_number("Wireguard port", c.wireguard_port, 1, 65535)
    c.wireguard_profiles = ask_number(
        "Number of wireguard profiles for each team",
        c.wireguard_profiles, 1, MAX_WIREGUARD_PROFILES,
    )
    c.server_addr = ask_required("Server address")
    c.dns = get_input("DNS", c.dns)

    puts(
        "VM modes: incus (system containers), incus-vm (real virtual machines, "
        "needs KVM on the host), privileged (Docker), none",
        color=colors.yellow,
    )
    while True:
        c.vm_mode = get_input("VM mode (" + "/".join(VM_MODES) + ")", "incus").lower()
        if c.vm_mode in VM_MODES:
            break
        invalid_vm_mode()

    if c.vm_mode != "none":
        c.max_vm_cpus = get_input("Max VM CPUs", c.max_vm_cpus)
        c.max_vm_mem = get_input("Max VM Memory", c.max_vm_mem)
        if uses_incus(c) or ask_yes("Enable disk limit? (REQUIRES XFS FILESYSTEM!)", "yes"):
            c.max_disk_size = get_input("Max VM disk size", "30G")

    c.start_time = ask_time("Start time")
    c.end_time = ask_time("End time")
    c.grace_time = ask_number(
        "Grace time in seconds (before start_time - grace time the router is frozen)",
        c.grace_time,
    )
    c.tick_time = ask_number("Tick time in seconds", c.tick_time, 1)
    c.flag_expire_ticks = ask_number(
        "Number of ticks after which each flag expires", c.flag_expire_ticks, 1
    )
    c.initial_service_score = ask_number("Initial service score", c.initial_service_score)
    c.max_flags_per_request = ask_number("Max flags per request", c.max_flags_per_request)
    c.submission_timeout = ask_number("Submission timeout", c.submission_timeout)
    c.network_limit_bandwidth = get_input(
        "Network limit bandwidth", c.network_limit_bandwidth
    )

    if ask_yes("Expose externally the gameserver scoreboard?", "no"):
        c.gameserver_exposed_port = get_input(
            "Insert which port or ip:port to expose the gameserver scoreboard on",
            "127.0.0.1:8888",
        )
    if ask_yes("Enable credential service?", "no"):
        c.credential_server = get_input(
            "Insert the port to expose the credential server", "127.0.0.1:4040"
        )

    c.gameserver_token = get_input(
        "Gameserver token",
        default=secrets.token_hex(32),
        default_prompt="randomly generated",
    )
    c.scoreboard_freeze_time = ask_time(
        "Scoreboard freeze time (empty = never freeze: after it the ranking stops "
        "updating but the SLA keeps moving)"
    )
    c.checker_timeout = ask_number("Checker timeout in seconds", c.checker_timeout, 1)
    c.checker_concurrency = ask_number(
        "Checker concurrency (0 = automatic, based on the CPUs)", c.checker_concurrency
    )
    c.traffic_monitor = ask_yes("Enable per team traffic monitoring?", "yes")
    return c


def config_exists():
    return os.path.isfile(g.config_file)


def read_config() -> Config:
    if not config_exists():
        die(f"Config file not found! please run {sys.argv[0]} start -C")
    return Config.from_json_file(g.config_file)


def cleanup_secrets():
    shutil.rmtree(g.secrets_dir, ignore_errors=True)


def vpn_config_hash(config: Config):
    data = [f"teamid={team.id}&nop={'1' if team.nop else '0'}" for team in config.teams]
    data.append(f"wg_profiles={config.wireguard_profiles}")
    data.append(f"wg_port={config.wireguard_port}")
    data.append(f"server_addr={config.server_addr}")
    # Only whether the boxes dial in from outside matters here, so switching
    # between Incus containers and Incus VMs leaves the player profiles alone.
    data.append(f"vm_mode={'incus' if uses_incus(config) else config.vm_mode}")
    # The topology changes which node terminates which tunnel, so it has to
    # invalidate the generated WireGuard profiles too. Left out entirely on a
    # single machine, so that existing deployments keep their profiles.
    if config.nodes:
        data.append(f"nodes={nodes_payload(config)}")
    return hashlib.sha256("::".join(sorted(data)).encode()).hexdigest()


def server_config_hash():
    return dir_sha_hash(f"{g.configs_dir}/servers")


def router_generate_configs(config: Config, down_after_gen: bool = True):
    current_hash = vpn_config_hash(config)
    generated = (
        os.path.isfile(f"{g.configs_dir}/wg0.conf")
        and get_deploy_info().get("vpn_config_hash") == current_hash
    )
    if generated:
        puts("Wireguard configs already generated!")
        if down_after_gen:
            return
    else:
        if check_already_running():
            die(f"Can't generate configs if {g.project_name} is already running!")
        clear_data("wireguard")
        puts("Generating wireguard configuration", color=colors.yellow)
        composecmd("down", "router", "--remove-orphans")
    composecmd("up", "router", "-d", "--build", "--remove-orphans", "--wait")
    set_deploy_info({"vpn_config_hash": current_hash})
    if down_after_gen:
        composecmd("down", "router", "--remove-orphans")


def build_docker_base() -> None:
    puts("Building the prebuilder image", color=colors.yellow)
    if not cmd_check(
        f"docker build -t {g.prebuild_image} -f ./vm/Dockerfile.prebuilder ./vm/",
        print_output=True,
    ):
        die("Error building prebuilder image")
    puts("Executing prebuilder to create VMs' base image", color=colors.yellow)
    try:
        built = cmd_check(
            f"docker run -it --privileged --name {g.prebuilded_container} {g.prebuild_image}",
            print_output=True,
        )
    finally:
        cmd_check(f"docker kill {g.prebuilded_container}")
    if not built:
        die("Error building prebuilt image")
    puts(
        "Saving base VM container as image to be used to build the CTF services\n"
        "(this action can take a while and produces no output)",
        color=colors.yellow,
    )
    if not cmd_check(
        f"docker commit {g.prebuilded_container} {g.prebuilt_image}:latest",
        print_output=True,
    ):
        die("Error committing prebuilt image")
    clear_data("prebuilded")


def buildvms(config: Config) -> None:
    if config.vm_mode == "none":
        puts("VM 'none' mode selected, skipping VM image build", color=colors.yellow)
        return
    built_from = {
        "vm_dir_hash": dir_sha_hash("./vm"),
        "vm_mode_build": config.vm_mode,
        "vm_router_hash": server_config_hash(),
    }
    info = get_deploy_info()
    changed = {key for key, value in built_from.items() if info.get(key) != value}

    if config.vm_mode == "privileged":
        # The profile of a box is only copied in when compose builds its image,
        # so new ones do not make the base image stale.
        if not prebuilt_exists() or changed - {"vm_router_hash"}:
            puts("Need to build the team VM image", color=colors.yellow)
            clear_data(*VM_DATA)
            build_docker_base()
    elif not volume_exists("incus-data") or changed:
        puts("Building the incus VMs", color=colors.yellow)
        clear_data(*VM_DATA)
        write_compose(config, incus_unless_stopped=False)
        composecmd(
            "up", "incus", "--build", "--remove-orphans", "--exit-code-from", "incus"
        )
        write_compose(config)
    else:
        puts("Incus VMs already exist, skipping build", color=colors.yellow)
    set_deploy_info(built_from)


# ---------------------------------------------------------------------------
# Remote nodes
# ---------------------------------------------------------------------------

# Never shipped, and never deleted on the other side either: what each machine
# generates on its own, and the private keys of the whole game.
RSYNC_EXCLUDES = [
    ".git",
    ".venv",
    "node_modules",
    "dist",
    ".next",
    "__pycache__",
    "flag_ids",
    "/demo",
    "/editor",
    "/_site",
    "/graphify-out",
    "/router/configs*",
    "/.*-secrets-tmp",
    "/.*-compose*.yml",
    "/.*deploy_info",
]


def router_configs_dir(config: Config, node: Node) -> str:
    """The directory a node's router reads its WireGuard interface from."""
    if node.local and not is_control_node(config, node):
        return f"{g.configs_dir}/nodes/{node.name}"
    return g.configs_dir


def node_wireguard_port(config: Config, node: Node) -> int:
    return node.wireguard_port or config.wireguard_port


def node_project(config: Config, node: Node) -> str:
    """The docker compose project of a node.

    Each node gets its own so that several of them can live on one host without
    fighting over container names; the control node keeps the bare project name
    so that existing deployments are untouched.
    """
    if is_control_node(config, node):
        return g.project_name
    return f"{g.project_name}-{node.name}"


def ssh_target(node: Node) -> str:
    """The ssh destination of a node.

    Writing only a username is enough: the host defaults to the node's internal
    address, which is the address the rest of the cluster already uses to reach
    it. A full `user@host` is of course still accepted.
    """
    if not node.ssh:
        return ""
    if "@" in node.ssh:
        return node.ssh
    host = node.address or node.public_address
    return f"{node.ssh}@{host}" if host else node.ssh


def node_is_local(node: Node) -> bool:
    """Whether this node runs on the machine we are driving the deploy from."""
    return node.local or not node.ssh


def is_deployable(config: Config, node: Node) -> bool:
    """Whether run.py knows where a node lives. One that is neither reachable
    over ssh nor marked local belongs to a machine only its owner can reach."""
    return is_control_node(config, node) or node.local or bool(node.ssh)


def deployable_nodes(config: Config) -> List[Node]:
    nodes = []
    for node in effective_nodes(config):
        if is_deployable(config, node):
            nodes.append(node)
        else:
            puts(
                f"Skipping node '{node.name}': it has no ssh target and is not marked "
                f"\"local\". Run '{sys.argv[0]} node up {node.name}' on that machine.",
                color=colors.red,
                is_bold=True,
            )
    return nodes


def run_cmd(*command: str) -> bool:
    return subprocess.call(command) == 0


def node_compose(config: Config, node: Node, *args: str) -> bool:
    """Runs a docker compose command on a node, locally or over ssh."""
    path = compose_file_for(node, config)
    project = node_project(config, node)
    if node_is_local(node):
        return composecmd(*args, file=path, project=project, check=False)
    # node.path stays unquoted, or the remote shell would not expand its ~.
    command = shlex.join(["docker", "compose", "-p", project, "-f", path, *args])
    interactive = args[0] == "exec" and "-T" not in args and sys.stdin.isatty()
    return run_cmd(
        "ssh", *(["-t"] if interactive else []), ssh_target(node),
        f"cd {node.path} && {command}",
    )


def ssh_capture(node: Node, remote_cmd: str) -> Optional[str]:
    """Runs a command on a node and returns its output, or None if it failed."""
    result = subprocess.run(
        ["ssh", ssh_target(node), remote_cmd],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip()


# Docker is the only thing a node has to have installed: everything else the
# deployment needs is carried in containers, rsync included.
RSYNC_IMAGE = f"{g.project_name}-rsync"
RSYNC_DOCKERFILE = "FROM alpine:3\nRUN apk add --no-cache rsync\n"


def check_remote_docker(node: Node) -> bool:
    # Separate "the machine is not there" from "docker is not usable there":
    # they look identical in the output and need completely different fixes.
    if ssh_capture(node, "echo ok") is None:
        puts(
            f"Node '{node.name}' is unreachable: ssh {ssh_target(node)} does not answer.",
            color=colors.red,
            is_bold=True,
        )
        puts(
            "  Is the machine up, is its address still the one in config.json, and does\n"
            "  ssh work without a password from here (ssh-copy-id)?",
            color=colors.yellow,
        )
        return False
    version = ssh_capture(node, "docker version --format '{{.Server.Version}}'")
    if version is None:
        puts(
            f"Node '{node.name}' answers on ssh but cannot run docker.",
            color=colors.red,
        )
        puts(
            "  Install docker there and let the ssh user use it "
            "(usually: usermod -aG docker <user>).",
            color=colors.yellow,
        )
        return False
    puts(f"  docker {version} on {node.name}", color=colors.green)
    return True


def ensure_remote_rsync(node: Node) -> bool:
    """Makes sure the node can run rsync, without installing anything on it.

    rsync has to exist on both ends of a transfer, and asking every machine of a
    deployment to have it is exactly the kind of prerequisite that bites during
    a competition. So the remote side runs it out of a two line image built with
    the docker we already require — the same way on every node, whatever each
    one happens to have installed.
    """
    if ssh_capture(node, f"docker image inspect {RSYNC_IMAGE} >/dev/null 2>&1 && echo ok"):
        return True
    puts(f"  building the rsync helper image on {node.name}", color=colors.yellow)
    result = subprocess.run(
        ["ssh", ssh_target(node), f"docker build -q -t {RSYNC_IMAGE} -"],
        input=RSYNC_DOCKERFILE,
        text=True,
        capture_output=True,
    )
    if result.returncode != 0:
        puts(
            f"Cannot build the rsync helper image on {node.name}: "
            f"{result.stderr.strip()}",
            color=colors.red,
        )
        puts(
            "  The image is a plain `FROM alpine:3` plus `apk add rsync`, so this "
            "almost always\n"
            "  means the node cannot reach a package mirror from inside a build "
            "container:\n"
            "  check its DNS and its outbound access, or preload the image there with\n"
            f"  `docker pull` from a registry you can reach and tag it {RSYNC_IMAGE}.",
            color=colors.yellow,
        )
        return False
    return True


def remote_rsync_path(remote_root: str, user: str) -> str:
    """The rsync command the remote end runs, wrapped in a container.

    The destination is mounted at the very same path it has on the host, so the
    paths rsync exchanges mean the same thing on both sides, and the container
    runs as the ssh user so the files do not end up owned by root.
    """
    return (
        f"docker run --rm -i --user {user} "
        f"-v {shlex.quote(remote_root)}:{shlex.quote(remote_root)} "
        f"{RSYNC_IMAGE} rsync"
    )


def node_sync(config: Config, node: Node) -> bool:
    """Ships the repository and the node specific secrets to a remote node."""
    if node_is_local(node):
        puts(f"Node {node.name} is local, nothing to sync", color=colors.yellow)
        return True
    if not cmd_check("rsync --version"):
        puts(
            "rsync is needed on this machine to deploy the other nodes "
            "(the nodes themselves only need docker)",
            color=colors.red,
        )
        return False

    target = ssh_target(node)
    puts(f"Preparing {node.name} ({target})", color=colors.yellow)
    if not check_remote_docker(node):
        return False

    # Resolve the destination once: `~` means nothing inside a container mount.
    remote_root = ssh_capture(node, f"mkdir -p {node.path} && cd {node.path} && pwd")
    if not remote_root:
        puts(f"Cannot create {node.path} on {node.name}", color=colors.red)
        return False
    remote_user = ssh_capture(node, "echo $(id -u):$(id -g)")
    if not remote_user:
        puts(f"Cannot read the remote user of {node.name}", color=colors.red)
        return False
    if not ensure_remote_rsync(node):
        return False

    rsync = [
        "rsync", "-az",
        f"--rsync-path={remote_rsync_path(remote_root, remote_user)}",
    ]

    def push(sources: List[str], directory: str, *options: str) -> bool:
        sources = [source for source in sources if os.path.isfile(source)]
        return not sources or run_cmd(
            *rsync, *options, *sources, f"{target}:{remote_root}/{directory}"
        )

    puts(f"Syncing sources to {node.name}", color=colors.yellow)
    excludes = [f"--exclude={pattern}" for pattern in RSYNC_EXCLUDES]
    if not run_cmd(*rsync, "--delete", *excludes, "./", f"{target}:{remote_root}/"):
        return False

    # Per node secrets: its own WireGuard server interface, the mesh link, the
    # vulnbox profiles it has to serve and its checker profile.
    node_dir = f"{g.configs_dir}/nodes/{node.name}"
    remote_dir = g.configs_dir.removeprefix("./")
    directories = [f"{remote_root}/{remote_dir}/{name}" for name in ("servers", "checkers")]
    if ssh_capture(node, "mkdir -p " + shlex.join(directories)) is None:
        puts(f"Cannot create {remote_dir} on {node.name}", color=colors.red)
        return False
    boxes = [
        f"{g.configs_dir}/servers/server-{team.id}.conf"
        for team in teams_of_node(config, node, "vm")
    ]
    compose_path = write_compose(config, node=node)
    if not (
        push([f"{node_dir}/wg0.conf", f"{node_dir}/wgmesh.conf"], f"{remote_dir}/")
        and push(
            [f"{g.configs_dir}/checkers/checker-{node.name}.conf"], f"{remote_dir}/checkers/"
        )
        and push(boxes, f"{remote_dir}/servers/")
        and push([compose_path, g.config_file], "", "--relative")
    ):
        return False

    puts(f"Node {node.name} synced", color=colors.green)
    return True


def node_status(config: Config, node: Node) -> None:
    roles = ",".join(node.roles)
    location = ssh_target(node) or "local"
    vm_teams = sorted(assign_teams(config, "vm").get(node.name, []))
    vpn_teams = sorted(assign_teams(config, "vpn").get(node.name, []))
    puts(f"- {node.name} [{roles}] {location}", is_bold=True)
    puts(f"    address: {node.address or '(none)'} public: {node.public_address or '(none)'}")
    if node.has_role("vm"):
        puts(f"    vm teams : {vm_teams if vm_teams else 'none'}")
    if node.has_role("vpn"):
        puts(f"    vpn teams: {vpn_teams if vpn_teams else 'none'}")
    if node.has_role("checker"):
        puts(f"    checker concurrency: {node.checker_concurrency or 'auto'}")
    if not is_control_node(config, node):
        if node.local:
            puts("    deployed by: this machine ('local': true)")
        elif node.ssh:
            puts(f"    deployed by: ssh {ssh_target(node)}")
        else:
            puts(
                f"    deployed by: NOBODY — '{sys.argv[0]} deploy' skips it: give it "
                'an "ssh" target, or "local": true if it shares this machine',
                color=colors.red,
            )


def handle_node_command(args) -> None:
    config = read_config()
    nodes = effective_nodes(config)
    action = args.node_action

    if action == "list":
        puts(f"{g.name} topology ({len(nodes)} node(s))", is_bold=True)
        for node in nodes:
            node_status(config, node)
        print_topology_warnings(config)
        return

    if action == "compose-file":
        for node in nodes:
            puts(f"{node.name}: {write_compose(config, node=node)}", color=colors.green)
        return

    if args.node_name in (None, "all"):
        targets = deployable_nodes(config)
    else:
        targets = [get_node(config, args.node_name)]

    commands = {
        "up": ["up", "-d", "--build", "--remove-orphans"],
        "down": ["down", "--remove-orphans"],
        "logs": ["logs", "--tail", "100"],
        "ps": ["ps"],
        "exec": args.node_args,
    }
    failed = []
    for node in targets:
        if action == "sync":
            succeeded = node_sync(config, node)
        else:
            if node_is_local(node):
                write_compose(config, node=node)
            succeeded = node_compose(config, node, *commands[action])
        if not succeeded:
            failed.append(node.name)
    if failed:
        die(f"'{action}' failed on: {', '.join(failed)}")


def vm_node_of_team(config: Config, team_id: int) -> Optional[Node]:
    """The node whose incus (or docker) hosts a team's box."""
    for name, teams in assign_teams(config, "vm").items():
        if team_id in teams:
            return get_node(config, name)
    return None


def reset_vm(config: Config, team_id: int) -> bool:
    """Puts one team box back to the state it started the game in.

    The work happens on the node that hosts the box, which is not necessarily
    this one: on a distributed deployment the command is forwarded over ssh,
    the same way every other node operation is.
    """
    team = next((team for team in config.teams if team.id == team_id), None)
    if team is None:
        puts(f"No team with id {team_id} in {g.config_file}", color=colors.red)
        return False

    if config.vm_mode == "none":
        puts(
            "vm_mode is 'none': there is no box to reset, the teams bring their own.",
            color=colors.yellow,
        )
        return False

    node = vm_node_of_team(config, team_id)
    if node is None:
        puts(f"No node hosts the box of team {team_id}", color=colors.red)
        return False

    where = f" on node '{node.name}'" if is_multinode(config) else ""
    puts(
        f"Resetting the box of team {team_id} ({team.name}){where}",
        color=colors.yellow,
        is_bold=True,
    )

    if uses_incus(config):
        # -T because this runs unattended as often as not, and a tty would make
        # it fail over ssh.
        command = ["exec", "-T", "incus", "python3", "/customize-vm.py", "reset", str(team_id)]
    elif config.vm_mode == "privileged":
        # No named volumes on a team container, so recreating it from the image
        # is exactly the reset: everything the team changed lived in its
        # writable layer.
        command = ["up", "-d", "--force-recreate", "--no-deps", f"team{team_id}"]
    else:
        puts(f"Unknown vm_mode '{config.vm_mode}'", color=colors.red)
        return False

    if not node_compose(config, node, *command):
        puts(f"Reset of team {team_id} failed", color=colors.red)
        return False
    puts(f"Team {team_id} is back to its original box", color=colors.green)
    return True


def drop_stale_boxes(config: Config, node: Node) -> None:
    """Makes a node build its boxes again when the WireGuard profiles changed.

    The boxes carry the profile they were built with, so after new ones have
    been generated they cannot connect any more.
    """
    if not uses_incus(config) or not teams_of_node(config, node, "vm"):
        return
    key = f"vm_router_hash:{node.name}"
    built_from, current = get_deploy_info().get(key), server_config_hash()
    if built_from and built_from != current:
        puts(f"The VPN profiles changed: rebuilding the boxes of {node.name}", color=colors.yellow)
        node_compose(config, node, "rm", "--stop", "--force", "incus")
        command = f"docker volume rm {node_project(config, node)}_incus-data"
        if node_is_local(node):
            cmd_check(command)
        else:
            ssh_capture(node, command)
    set_deploy_info({key: current})


def deploy_node(config: Config, node: Node) -> bool:
    puts(f"Deploying node '{node.name}'", color=colors.yellow, is_bold=True)
    if node_is_local(node):
        write_compose(config, node=node)
    elif not node_sync(config, node):
        return False
    drop_stale_boxes(config, node)
    return node_compose(config, node, "up", "-d", "--build", "--remove-orphans")


def deploy_cluster(config: Config) -> None:
    """Brings the whole game up: control node first (it owns the database and
    generates every WireGuard profile), then the other nodes, if any."""
    require_valid(config)
    control = control_node(config)
    write_compose(config)
    router_generate_configs(config, down_after_gen=False)
    if teams_of_node(config, control, "vm"):
        buildvms(config)
    composecmd("up", "-d", "--build", "--remove-orphans")

    others = [node for node in effective_nodes(config) if node.name != control.name]
    missing = [
        node.name
        for node in others
        if not is_deployable(config, node) or not deploy_node(config, node)
    ]
    if missing:
        die(
            f"The game is only partly up. Nothing is running on: {', '.join(missing)}. "
            "Their routers, vulnboxes and checkers are missing until you fix them."
        )
    puts(f"{g.name} is up", color=colors.green, is_bold=True)


def compose_everywhere(config: Config, *args: str) -> None:
    """Runs the same compose command on every node of the deployment."""
    failed = []
    for node in deployable_nodes(config):
        if node_is_local(node):
            write_compose(config, node=node)
        if not node_compose(config, node, *args):
            failed.append(node.name)
    if failed:
        die(f"'docker compose {' '.join(args)}' failed on: {', '.join(failed)}")


def start(config_only: bool) -> None:
    if config_only and config_exists():
        die(f"Config file already exists! please edit {g.config_file}")
    if not config_exists():
        config_input().save_to_file(g.config_file)
        puts(
            f"Config file generated!, you can customize it by editing {g.config_file}",
            color=colors.green,
        )
    if config_only:
        return

    if check_already_running():
        puts(f"{g.name} is already running, updating it", color=colors.yellow)
    elif volume_exists("db-data"):
        puts(
            "The database volume already exists, you need to clear it before starting a new game",
            color=colors.red,
        )
        if ask_yes("Do you want to clear it before starting?", "no"):
            clear_data("game", "checkers")
    deploy_cluster(read_config())


def clear(args) -> None:
    if check_already_running():
        die(f"{g.name} is running! please stop it before clearing the data")
    if args.all:
        if not ask_yes("This will clear everything, EVEN THE CONFIG JSON, are you sure?", "no"):
            return
        clear_data("game", "wireguard", "checkers", *VM_DATA, "config")
    else:
        what = [
            *(["checkers"] if args.checkers_data else []),
            *(["game"] if args.gameserver_data else []),
            *(["wireguard"] if args.wireguard else []),
            *(VM_DATA if args.team_vms else []),
            *(["config"] if args.config else []),
        ]
        # On its own it resets the game and keeps what is slow to rebuild.
        clear_data(*(what or ("game", "wireguard", "checkers", "prebuilder", "incus")))
    puts("Whatever you specified has been cleared!", color=colors.green, is_bold=True)


def reset_boxes(args) -> None:
    config = read_config()
    require_running()
    write_compose(config)
    wanted = sorted(set(args.team_id))
    names = ", ".join(
        f"{team.id} ({team.name})" for team in config.teams if team.id in wanted
    ) or ", ".join(map(str, wanted))
    puts(
        "Resetting a box wipes everything the team did to it: "
        "patches, tools and exploits included.",
        color=colors.yellow,
    )
    if not args.yes and not ask_yes(f"Reset the box of team {names}?", "no"):
        puts("Nothing was reset", color=colors.yellow)
        return
    if not all([reset_vm(config, team_id) for team_id in wanted]):
        sys.exit(1)


def vm_shell(args) -> None:
    config = read_config()
    require_running()
    node = vm_node_of_team(config, args.team_id)
    if config.vm_mode == "none" or node is None:
        die(f"CTFBox runs no box for team {args.team_id}")
    if config.vm_mode == "privileged":
        command = ["exec", f"team{args.team_id}"]
    else:
        command = ["exec", "incus", "incus", "exec", f"vm{args.team_id}", "--"]
    if node_is_local(node):
        write_compose(config, node=node)
    node_compose(config, node, *command, *(args.vmshell_args or ["/bin/bash"]))


def status() -> None:
    running = check_already_running()
    puts(
        f"{g.name} is {'running' if running else 'not running'}!",
        color=colors.green if running else colors.yellow,
    )
    if config_exists():
        config = read_config()
        if is_multinode(config):
            nodes = effective_nodes(config)
            puts(f"Distributed deployment with {len(nodes)} nodes:", is_bold=True)
            for node in nodes:
                node_status(config, node)


def list_vms() -> None:
    config = read_config()
    if config.vm_mode == "none":
        puts("VM 'none' mode selected, no VMs to list", color=colors.yellow)
        return
    for team in config.teams:
        node = vm_node_of_team(config, team.id)
        location = f" (node {node.name})" if is_multinode(config) and node else ""
        puts(f"Team {team.id} - {team.name}{location}")


def main(args):
    match args.command:
        case "start":
            start(args.config_only)
        case "deploy":
            deploy_cluster(read_config())
        case "wg-gen":
            config = read_config()
            require_valid(config)
            write_compose(config)
            router_generate_configs(config)
        case "compose":
            write_compose(read_config())
            composecmd(*args.compose_args)
        case "resetvm":
            reset_boxes(args)
        case "vmshell":
            vm_shell(args)
        case "restart":
            config = read_config()
            require_running()
            compose_everywhere(config, "restart")
            if args.logs:
                composecmd("logs", "-f")
        case "stop":
            # Without a config --remove-orphans still deletes what is running.
            config = read_config() if config_exists() else Config()
            compose_everywhere(config, "down", "--remove-orphans")
        case "clear":
            clear(args)
        case "node":
            handle_node_command(args)
        case "status":
            status()
        case "listvms":
            list_vms()


if __name__ == "__main__":
    os.chdir(os.path.dirname(os.path.realpath(__file__)))
    try:
        main(gen_args())
    except KeyboardInterrupt:
        print()
        sys.exit(130)
    finally:
        cleanup_secrets()
