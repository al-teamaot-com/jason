"""Isolated partner scope and exact administrator-led deployment inputs.

No host execution, grant, or change to the signed launcher's authority.
"""
from dataclasses import dataclass, field
from ipaddress import IPv4Network
import json
from pathlib import Path
import re

from tools import owner_objective_current_install_plan as install
from tools import partner_preprod_native_launch as pilot
from tools.owner_objective_root_breaker_timer_release import exact_native_desired_pin_after
from tools.partner_preprod_native_launch import (
    CALLBACK, RUNTIME_ROOT, CONTAINER, NETWORK, POLICY_DIR, SECRET_ROOT,
    check, require, _origin, _uuid, prepare_scope, prepare_runtime_launch,
    prepare_executor_path_extension,
)

UNIT = "jason-graph-engine.service"
UNIT_PATH = Path("/run/systemd/system") / UNIT
NS = pilot.ENGINE_NETWORK.name
HOST_LINK, PEER_LINK = "jgprobe0", "jgpeer0"
IP = "/usr/bin/ip"
SYSTEM = "/usr/bin/systemctl"
HOST, PEER, POOL = "172.30.81.1", "172.30.81.2", "172.30.82.0/24"
SUBNET = IPv4Network(HOST + "/30", strict=False)
BRIDGE = IPv4Network(POOL)
ARTIFACTS = {"daemon.json": pilot.ENGINE_CONFIG_SHA256, UNIT: pilot.ENGINE_UNIT_SHA256}


def _policy_pair(before, binding):
    """Only the single optional system unit and its one dependent pin."""
    def unique(pairs):
        require(len(pairs) == len(dict(pairs)), "DUPLICATE_POLICY_KEY")
        return dict(pairs)

    for raw in (before, binding):
        require(type(raw) is bytes and 0 < len(raw) <= 131072, "BOUNDED_ROOT_POLICY")
        require(isinstance(json.loads(raw, object_pairs_hook=unique), dict), "ROOT_POLICY_OBJECT")
    doc = json.loads(before)
    for key in ("required_system_units", "allowed_system_units"):
        names = doc.get(key)
        require(type(names) is list and all(type(x) is str and x for x in names)
                and len(set(names)) == len(names) and UNIT not in names, "UNIT_CONFLICT")
    doc["allowed_system_units"] = sorted([*doc["allowed_system_units"], UNIT])
    after = (json.dumps(doc, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()
    pinned = exact_native_desired_pin_after(binding, before, after)
    return (install.FileChange(install.HOST_POLICY, 0, 0o600, before, after),
            install.FileChange(install.NATIVE_POLICY, 0, 0o600, binding, pinned))


def check_routes(rows):
    """Read all IPv4 routing tables. External reservations are a separate gate."""
    require(type(rows) is list and rows, "ROUTE_OBSERVATION_REQUIRED")
    for row in rows:
        require(type(row) is dict and isinstance(row.get("dst"), str), "ROUTE_ROW")
        if row["dst"] == "default":
            continue
        route = IPv4Network(row["dst"], strict=True)
        require(not route.overlaps(SUBNET) and not route.overlaps(BRIDGE), "ADDRESS_CONFLICT")


# Rules live only in the fresh network namespace. Before Docker DNAT, admit
# the single local probe tuple. Block peer-initiated host access (even from a
# forwarded container), spoofed sources from off-link and all veth IPv6.
PROBE_RULES = f"""table inet jason_graph_probe {{
 chain inbound {{
  type filter hook prerouting priority -150; policy accept;
  iifname "{PEER_LINK}" ip saddr {HOST} ip daddr {PEER} tcp dport 18000 ct state new,established accept
  iifname "{PEER_LINK}" drop
 }}
 chain outbound {{
  type filter hook postrouting priority 150; policy accept;
  oifname "{PEER_LINK}" ip saddr {PEER} ip daddr {HOST} tcp sport 18000 ct state established ct direction reply accept
  oifname "{PEER_LINK}" drop
 }}
}}
""".encode()


def private_link():
    """Fixed ordered argv. Never set global forwarding, DNS or host filters."""
    ns = (IP, "-n", NS)
    return (
        (IP, "netns", "add", NS),
        ns + ("link", "set", "lo", "up"),
        (IP, "netns", "exec", NS, "/usr/sbin/nft", "-f", "-"),
        (IP, "link", "add", HOST_LINK, "type", "veth", "peer", "name", PEER_LINK, "netns", NS),
        (IP, "link", "set", "dev", HOST_LINK, "addrgenmode", "none"),
        ns + ("link", "set", "dev", PEER_LINK, "addrgenmode", "none"),
        (IP, "addr", "add", HOST + "/30", "dev", HOST_LINK),
        ns + ("addr", "add", PEER + "/30", "dev", PEER_LINK),
        ns + ("link", "set", PEER_LINK, "up"),
        (IP, "link", "set", HOST_LINK, "up"),
    )


def verify_bridge(row):
    actual = pilot.network_fingerprint(row)
    require([pool["Subnet"] for pool in row["IPAM"]["Config"]] == [POOL]
            and row.get("EnableIPv6") is False, "UNEXPECTED_ENGINE_POOL")
    return actual


def link_identity(host, peer, namespace_inode):
    """Retain observed kernel identities rather than relying on interface names."""
    require(type(namespace_inode) is int and namespace_inode > 0, "NAMESPACE_IDENTITY")
    for link, other, name in ((host, peer, HOST_LINK), (peer, host, PEER_LINK)):
        require(link["ifname"] == name and link["linkinfo"]["info_kind"] == "veth"
                and type(link["ifindex"]) is int and link["ifindex"] > 0
                and link["link_index"] == other["ifindex"]
                and re.fullmatch(r"[a-f0-9]{2}(:[a-f0-9]{2}){5}", link["address"]),
                "PRIVATE_LINK_IDENTITY")
    return install.hash_bytes(install.canonical([namespace_inode, host["ifindex"], host["address"],
                                               peer["ifindex"], peer["address"]]))


def teardown(*, original, engine_pin, bridge, link_pin, containers):
    """Render inverses only for the unchanged, empty, recorded installation."""
    require(type(containers) is list and not containers, "ENGINE_IN_USE")
    require(all(isinstance(v, str) and re.fullmatch("[a-f0-9]{64}", v)
                for v in (engine_pin, link_pin)), "EXACT_IDENTITIES")
    require(original == (engine_pin, verify_bridge(bridge), link_pin), "ENGINE_REPLACED")
    return (pilot.ENGINE_PREFIX + ("network", "rm", bridge["Id"]),
            (SYSTEM, "stop", UNIT), (IP, "link", "delete", HOST_LINK),
            (IP, "netns", "delete", NS))


@dataclass(frozen=True)
class EngineDeployment:
    candidate: str
    reviewed: str
    rollback: str
    files: tuple[install.FileChange, ...] = field(repr=False)

    def scope(self):
        return dict(
            procedure="PMv3.1 administrator-led maintenance", source_sha=self.candidate,
            reviewed_sha=self.reviewed, rollback_sha=self.rollback,
            files=[f.scope() for f in self.files],
            directories=[str(pilot.ENGINE_HOME), str(pilot.ENGINE_HOME / "data")],
            directory_mode="0o700", require_absent=[str(UNIT_PATH), str(pilot.ENGINE_HOME),
                str(pilot.ENGINE_NETWORK), str(pilot.ENGINE_SOCKET.parent), HOST_LINK, PEER_LINK],
            private_link=[list(row) for row in private_link()],
            namespace_filter_sha256=install.hash_bytes(PROBE_RULES),
            probe=f"{HOST} -> {PEER}:18000", subnet=str(SUBNET),
            start=[[SYSTEM, "daemon-reload"], [SYSTEM, "start", UNIT]],
            bridge=[*pilot.ENGINE_PREFIX, "network", "create", "--driver", "bridge",
                    "--subnet", POOL, NETWORK],
            teardown_order=["verify-original-empty-engine-bridge-and-namespace",
                            "remove-exact-bridge-by-id", "stop-exact-unit",
                            "remove-original-link-and-namespace", "remove-exact-unit-and-reload",
                            "restore-config-and-private-storage", "restore-both-policy-images",
                            "verify-protected-peers-fresh-drift-and-breaker"],
            max_runtime_seconds=3600, cleanup_reserve_seconds=240,
            requires_authenticated_owner=True, requires_shared_release_locks=True,
            requires_reserved_networks=True, requires_independent_review=True,
            production_docker=False, host_firewall=False, default_route=False,
            relay=False, credentials=False, launch=False, provider_access=False)

    @property
    def digest(self):
        return install.hash_bytes(install.canonical(self.scope()))

    def restore(self, observed):
        """Exact CAS inverses in reverse order. Never delete changed files."""
        require(set(observed) == {f.path for f in self.files}, "INCOMPLETE_READBACK")
        for item in self.files:
            require(observed[item.path] in (item.before, item.after), "CHANGED_TARGET")
        return tuple((f.path, f.after, f.before, f.mode) for f in reversed(self.files)
                     if observed[f.path] == f.after)


def prepare_engine_deployment(*, candidate, reviewed, rollback, desired, binding,
                              artifacts, routes, occupied):
    """Render fixed FileChanges for existing write_root under the release lock.

    The authenticated review covers this digest plus the original protected
    source, host observations and approval expiry. No script, CLI or grant.
    """
    refs = (candidate, reviewed, rollback)
    require(all(isinstance(s, str) and re.fullmatch(r"[0-9a-f]{40}", s) and s != "0"*40
                for s in refs) and len(set(refs)) == 3, "EXACT_REVISIONS")
    require(type(occupied) is list and not occupied, "OCCUPIED_ENGINE_RESOURCES")
    check_routes(routes)
    require(set(artifacts) == set(ARTIFACTS) and all(
        type(artifacts[k]) is bytes and install.hash_bytes(artifacts[k]) == fingerprint
        for k, fingerprint in ARTIFACTS.items()), "EXACT_ENGINE_ARTIFACTS")
    files = _policy_pair(desired, binding) + (
        install.FileChange(pilot.ENGINE_CONFIG, 0, 0o400, None, artifacts["daemon.json"]),
        install.FileChange(UNIT_PATH, 0, 0o644, None, artifacts[UNIT]))
    return EngineDeployment(candidate, reviewed, rollback, files)
