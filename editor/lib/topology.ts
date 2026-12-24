import { ALL_ROLES, Config, Node, defaultNode, runsRouter } from "./config";

/**
 * The topology helpers below mirror `effective_nodes`, `assign_teams` and
 * `validate_topology` in run.py, so that what the editor previews is exactly
 * what the deployment will do.
 */

export const effectiveNodes = (config: Config): Node[] => {
    if (config.nodes.length === 0) {
        return [
            {
                ...defaultNode(0),
                name: "main",
                address: config.server_addr,
                public_address: config.server_addr,
            },
        ];
    }
    const nodes = config.nodes.map((node) => ({
        ...node,
        roles: node.roles.length > 0 ? [...node.roles] : [...ALL_ROLES],
        public_address: node.public_address || node.address,
    }));
    if (!nodes.some((node) => node.roles.includes("control")))
        nodes[0].roles.push("control");
    // The game server drives the network through the router next to it, so the
    // control node runs one even when it terminates no tunnel.
    for (const { roles } of nodes)
        if (
            roles.includes("control") &&
            !roles.includes("vpn") &&
            !roles.includes("router")
        )
            roles.push("router");
    return nodes;
};

const controlNode = (nodes: Node[]): Node =>
    nodes.find((node) => node.roles.includes("control")) ?? nodes[0];

/** Weighted round robin with the pinned teams first, as in run.py. */
export const assignTeams = (
    config: Config,
    role: "vpn" | "vm",
): Record<string, number[]> => {
    const nodes = effectiveNodes(config).filter((node) =>
        node.roles.includes(role),
    );
    const assignment: Record<string, number[]> = {};
    for (const node of nodes) assignment[node.name] = [];
    if (nodes.length === 0) return assignment;

    const unassigned = new Set(config.teams.map((team) => team.id));
    const pin = (node: Node, teams: number[]) => {
        for (const id of teams)
            if (unassigned.delete(id)) assignment[node.name].push(id);
    };
    if (role === "vm") for (const node of nodes) pin(node, node.vm_teams);
    for (const node of nodes)
        if (role !== "vm" || node.vm_teams.length === 0) pin(node, node.teams);

    const slots = nodes.flatMap((node) =>
        Array<string>(Math.max(node.weight, 1)).fill(node.name),
    );
    [...unassigned].forEach((id, index) =>
        assignment[slots[index % slots.length]].push(id),
    );
    return assignment;
};

/** The UDP ports more than one node of this machine wants for itself. */
const portClashes = (config: Config, nodes: Node[]): string[] => {
    const control = controlNode(nodes);
    const owners = new Map<number, string[]>();
    for (const node of nodes) {
        if (node !== control && !node.local) continue;
        if (!runsRouter(node.roles)) continue;
        const port = node.wireguard_port ?? config.wireguard_port;
        const ports = nodes.length > 1 ? [port, port + 1] : [port];
        for (const wanted of ports)
            owners.set(wanted, [...(owners.get(wanted) ?? []), node.name]);
    }
    const clashes = new Map<string, number>();
    for (const [port, names] of owners)
        if (names.length > 1 && !clashes.has(names.join(", ")))
            clashes.set(names.join(", "), port);
    return [...clashes].map(
        ([names, port]) =>
            `Nodes ${names} share this machine and all want UDP ${port}: only one of them can bind it. Every node takes its 'wireguard_port' and the one after it, so keep them at least 2 apart.`,
    );
};

export const validateTopology = (config: Config): string[] => {
    const nodes = effectiveNodes(config);
    const warnings: string[] = [];

    const controls = nodes
        .filter((node) => node.roles.includes("control"))
        .map((node) => node.name);
    if (controls.length > 1) {
        warnings.push(
            `${controls.length} nodes declare the 'control' role (${controls.join(", ")}): exactly one node owns the database and the game server.`,
        );
    }

    const names = nodes.map((node) => node.name);
    for (const name of new Set(names))
        if (names.indexOf(name) !== names.lastIndexOf(name))
            warnings.push(`Duplicated node name '${name}'.`);

    for (const node of nodes) {
        if (!node.name.trim()) warnings.push("A node has an empty name.");
        if (!node.roles.includes("control") && !node.ssh && !node.local) {
            warnings.push(
                `Node '${node.name}' is never deployed: it has no 'ssh' target and is not marked "local", so \`deploy\` skips it. Add an ssh target, mark it local if it shares the control node's machine, or run './run.py node up ${node.name}' on that machine yourself.`,
            );
        }
        if (!node.address && !node.public_address) {
            warnings.push(
                `Node '${node.name}' has no address${runsRouter(node.roles) ? ": the players, the vulnboxes and the other nodes would not know where to connect." : "."}`,
            );
        } else if (node.ssh && !node.ssh.includes("@") && !node.address) {
            warnings.push(
                `Node '${node.name}' gives ssh as a bare username: it will connect to '${node.ssh}@${node.public_address}', falling back to the public address because the node has no internal address.`,
            );
        }
    }
    warnings.push(...portClashes(config, nodes));

    const unknown = nodes
        .flatMap((node) => node.roles)
        .filter((role) => role !== "router" && !ALL_ROLES.includes(role as never));
    if (unknown.length > 0) {
        warnings.push(
            `Unknown roles ${JSON.stringify([...new Set(unknown)].sort())}: valid roles are ${JSON.stringify(ALL_ROLES)}.`,
        );
    }

    if (config.teams.length > 0) {
        if (!nodes.some((node) => node.roles.includes("vpn")))
            warnings.push(
                "No node has the 'vpn' role: every tunnel ends up on the control node.",
            );
        if (
            config.vm_mode !== "none" &&
            !nodes.some((node) => node.roles.includes("vm"))
        )
            warnings.push(
                "No node has the 'vm' role: nothing would host the vulnboxes.",
            );
    }
    return warnings;
};

/** The team ids that cannot work, in the words shown next to the table. */
export const teamProblems = (config: Config): string | null => {
    const ids = config.teams.map((team) => team.id);
    const repeated = ids.filter((id, index) => ids.indexOf(id) !== index);
    return repeated.length > 0
        ? `Every team needs an id of its own: ${[...new Set(repeated)].join(", ")} is used more than once.`
        : null;
};

export type NodeSummary = {
    node: Node;
    vpnTeams: number[];
    vmTeams: number[];
};

export const topologySummary = (config: Config): NodeSummary[] => {
    const vpn = assignTeams(config, "vpn");
    const vm = assignTeams(config, "vm");
    const sorted = (ids: number[] = []) => [...ids].sort((a, b) => a - b);
    return effectiveNodes(config).map((node) => ({
        node,
        vpnTeams: sorted(vpn[node.name]),
        vmTeams: sorted(vm[node.name]),
    }));
};
