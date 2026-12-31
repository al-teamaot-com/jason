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


def forwarding_baseline(before):
    """Stable full readback: only generated timestamps/counters are volatile."""
    fields = {"filter", "raw", "host_nft", "pilot_nft", "docker_user"}
    require(isinstance(before, dict) and set(before) == fields
            and all(type(before[name]) is bytes and 0 < len(before[name]) <= 1_000_000
                    for name in fields), "EXACT_FULL_PROTECTED_BASELINE")
    def xtables(raw):
        try:
            lines = raw.decode("ascii").splitlines()
        except UnicodeDecodeError:
            raise ValueError("EXACT_XTABLES_SNAPSHOT") from None
        stable = []
        for line in lines:
            if line.startswith("# Generated by iptables-save ") or line.startswith("# Completed on "):
                continue
            line = re.sub(r"^(:[^ ]+ [^ ]+ )\[\d+:\d+\]$", r"\g<1>[0:0]", line)
            line = re.sub(r"^\[\d+:\d+\] (-A )", r"[0:0] \1", line)
            stable.append(line)
        return ("\n".join(stable)+"\n").encode("ascii")
    def nft(raw):
        def unique(pairs):
            result = dict(pairs)
            require(len(result) == len(pairs), "DUPLICATE_NFT_SNAPSHOT_FIELD")
            return result
        doc = json.loads(raw, object_pairs_hook=unique)
        require(isinstance(doc,dict) and set(doc)=={"nftables"} and isinstance(doc["nftables"],list),
                "EXACT_NFT_JSON_SNAPSHOT")
        def normalize(value):
            if isinstance(value,list):
                return [normalize(item) for item in value]
            if isinstance(value,dict):
                result={key:normalize(item) for key,item in value.items()}
                counter=result.get("counter")
                if isinstance(counter,dict) and {"packets","bytes"}.issubset(counter):
                    require(all(type(counter[key]) is int and counter[key]>=0 for key in ("packets","bytes")),
                            "EXACT_NFT_COUNTER")
                    counter.update(packets=0,bytes=0)
                return result
            return value
        return install.canonical(normalize(doc))
    return {"filter":xtables(before["filter"]),"raw":xtables(before["raw"]),
            "host_nft":nft(before["host_nft"]),"pilot_nft":nft(before["pilot_nft"]),
            "docker_user":before["docker_user"]}


def _forwarding_amendment(*, overlay, uplink, relay, https, dns, review):
    """Pure reviewed exact DOCKER-USER tuples; never apply or authorize rules.

    This runs only after the connected-review canonical endpoint/interface
    checks. The administrator must independently prove the full live ruleset
    and tuple traversal under the existing locks before any exact amendment.
    """
    require(isinstance(review, dict) and set(review) == {
            "before", "reviewed_sha256", "transaction_nonce"}, "EXACT_FORWARDING_REVIEW")
    before, pins = forwarding_baseline(review["before"]), review["reviewed_sha256"]
    require(isinstance(pins, dict) and set(pins) == set(before)
            and all(install.hash_bytes(before[name]) == pins[name] for name in before),
            "EXACT_FULL_PROTECTED_BASELINE")
    nonce = review["transaction_nonce"]
    require(isinstance(nonce, str) and re.fullmatch(r"[a-f0-9]{16,32}", nonce),
            "EXACT_FORWARD_TRANSACTION_NONCE")
    require(before["docker_user"] == b"-N DOCKER-USER\n", "EXACT_EMPTY_DOCKER_USER_CHAIN")
    try:
        lines = before["filter"].decode("ascii").splitlines()
    except UnicodeDecodeError:
        raise ValueError("EXACT_FILTER_TABLE_OBSERVATION") from None
    require(lines.count("*filter") == lines.count("COMMIT") == 1
            and sum(line.startswith("*") for line in lines) == 1
            and any(re.fullmatch(r":FORWARD DROP \[\d+:\d+\]", line) for line in lines)
            and any(re.fullmatch(r":DOCKER-USER - \[\d+:\d+\]", line) for line in lines)
            and any(re.fullmatch(r":DOCKER-FORWARD - \[\d+:\d+\]", line) for line in lines),
            "EXACT_FILTER_TABLE_OBSERVATION")
    rule_lines = [re.sub(r"^\[\d+:\d+\] -A ", "-A ", line) for line in lines]
    require(not any(line.startswith("-A DOCKER-USER ") for line in rule_lines)
            and [line for line in rule_lines if line.startswith("-A FORWARD ")] ==
                ["-A FORWARD -j DOCKER-USER", "-A FORWARD -j DOCKER-FORWARD"],
            "EXACT_FORWARD_CHAIN_TRAVERSAL")
    tuples = [(overlay, HOST_LINK, relay, PEER, "tcp", 18000)]
    tuples += [(HOST_LINK, uplink, PEER, address, "tcp", 443) for address in https]
    tuples += [(HOST_LINK, uplink, PEER, address, proto, 53)
               for address in dns for proto in ("tcp", "udp")]
    rules = []
    for number, (ingress, egress, source, dest, proto, port) in enumerate(tuples):
        for suffix, first, second, src, dst, key, state, direction in (
                ("orig", ingress, egress, source, dest, "--dport", "NEW,ESTABLISHED", "ORIGINAL"),
                ("reply", egress, ingress, dest, source, "--sport", "ESTABLISHED", "REPLY")):
            rules.append(["-i", first, "-o", second, "-s", src+"/32", "-d", dst+"/32",
                "-p", proto, "-m", proto, key, str(port), "-m", "conntrack",
                "--ctstate", state, "--ctdir", direction, "-m", "comment", "--comment",
                f"jason-graph-{nonce}-{number:02d}-{suffix}", "-j", "ACCEPT"])
    require(len(rules) == len({tuple(row) for row in rules}) and len(rules) <= 78,
            "EXACT_BOUNDED_FORWARD_TUPLES")
    return dict(chain="DOCKER-USER", rules=rules, reverse=list(reversed(rules)),
        protected_before_sha256=dict(pins), transaction_nonce=nonce,
        baseline_format="canonical-xtables-nft-json-v1",
        baseline_readbacks={"filter":["/usr/sbin/iptables-save","-t","filter"],
            "raw":["/usr/sbin/iptables-save","-t","raw"],
            "docker_user":["/usr/sbin/iptables","-w","5","-S","DOCKER-USER"],
            "host_nft":["/usr/sbin/nft","-j","list","ruleset"],
            "pilot_nft":[IP,"netns","exec",NS,"/usr/sbin/nft","-j","list","ruleset"]},
        requires_authenticated_owner=True, requires_separate_administrator_prep=True,
        prerequisites=["fresh-exact-full-filter-raw-host-and-pilot-nft-readback",
            "independent-original-and-reply-tuple-traversal-no-explicit-relevant-denial",
            "verify-guard-first-and-compare-full-originals-under-existing-locks",
            "after-each-step-readback-all-owned-rules-and-unrelated-originals",
            "on-interruption-delete-only-exact-owned-prefix-reversed-and-verify-full-baseline"],
        execute=False, provider_mutations_allowed=False, production_docker_change_allowed=False)


# This is an administrator-led *review*, not a launch or a provider client.
# Never infer trust from a private address. The caller must separately pin
# the effective relay, local OpenBao mapping and DNS answers in the decision.
def connected_review(engine, *, relay, gateway, overlay, relay_dev, uplink, bao, bao_bridge,
                     resolvers, microsoft, certificate, image, prior_acl,
                     generation, valid_from, valid_until, window_start, openbao_transport=None, forwarding_review=None):
    from datetime import datetime, timedelta
    from ipaddress import IPv4Address
    from tools import provider_secret_provision as secrets

    def address(x):
        require(isinstance(x, str) and str(IPv4Address(x)) == x, "CANONICAL_IPV4")
        return IPv4Address(x)

    def public(xs):
        require(type(xs) is list and 1 <= len(xs) <= 64 and len(set(xs)) == len(xs),
                "EXACT_PUBLIC_ADDRESSES")
        require(all(address(x).is_global and not address(x).is_multicast
                    and not address(x).is_reserved for x in xs), "PUBLIC_UNICAST_ONLY")
        return sorted(xs)

    require(isinstance(engine, EngineDeployment), "ENGINE_PLAN")
    require(len({overlay, uplink, bao_bridge, HOST_LINK, PEER_LINK}) == 5
            and all(re.fullmatch(r"zt[a-z0-9]{8}", device) for device in (overlay, relay_dev))
            and re.fullmatch(r"en[a-z0-9]{1,13}", uplink)
            and re.fullmatch(r"br-[a-f0-9]{12}", bao_bridge), "REVIEWED_INTERFACES")
    require(len({relay, gateway, bao}) == 3 and all(
        address(x) in IPv4Network("10.0.0.0/8") for x in (relay, gateway))
        and address(relay) in IPv4Network(gateway + "/24", strict=False)
        and not any(x.endswith((".0", ".255")) for x in (gateway, relay))
        and address(bao) in IPv4Network("172.16.0.0/12")
        and address(bao) not in SUBNET and address(bao) not in BRIDGE, "PRIVATE_PEERS")
    require(re.fullmatch(r"[0-9A-F]{40}", certificate) and certificate != "0"*40
            and re.fullmatch(r"sha256:[0-9a-f]{64}", image) and image != "sha256:"+"0"*64,
            "CERTIFICATE_AND_IMAGE")
    require(generation == "sha1:" + certificate and all(
        isinstance(t, datetime) and t.utcoffset() == timedelta(0)
        for t in (valid_from, valid_until, window_start)) and
        valid_from <= window_start and window_start + timedelta(hours=1) < valid_until,
        "CERTIFICATE_WINDOW_OR_GENERATION")
    pilot.microsoft_hosts(microsoft)
    dns = public(resolvers)
    require(len(dns) <= 3, "RESOLVER_LIMIT")
    ms = microsoft
    https = sorted(set().union(*ms.values()))
    require(not set(dns).intersection(https), "DISTINCT_DESTINATIONS")

    def group(addrs):
        return "{ " + ", ".join(addrs) + " }"

    # Conntrack before DNAT and after masquerading. No default, no reverse
    # initiation from a provider and no arbitrary peer/host traffic.
    require(openbao_transport in (None, pilot.BAO_RELAY_PROFILE), "EXACT_OPENBAO_TRANSPORT")
    require(forwarding_review is None or openbao_transport == pilot.BAO_RELAY_PROFILE,
            "FORWARD_AMENDMENT_RELAY_ONLY")
    services = [(group(https), "tcp", 443, uplink), (group(dns), "udp", 53, uplink),
                (group(dns), "tcp", 53, uplink)]
    if openbao_transport is None:
        services.insert(1, (bao, "tcp", 8200, bao_bridge))
    ingress = group([HOST, relay])
    incoming = [f'ip saddr {ingress} ip daddr {PEER} tcp dport 18000 ct direction original ct state new,established accept']
    outgoing = [f'ip saddr {PEER} ip daddr {ingress} tcp sport 18000 ct direction reply ct state established accept']
    forward = [f'iifname "{overlay}" oifname "{HOST_LINK}" ip saddr {relay} ip daddr {PEER} tcp dport 18000 ct direction original ct state new,established accept',
               f'iifname "{HOST_LINK}" oifname "{overlay}" ip saddr {PEER} ip daddr {relay} tcp sport 18000 ct direction reply ct state established accept']
    nat = []
    for ips, proto, port, iface in services:
        request = f'ip saddr {PEER} ip daddr {ips} {proto} dport {port}'
        reply = f'ip saddr {ips} ip daddr {PEER} {proto} sport {port}'
        outgoing.append(request + " ct direction original ct state new,established accept")
        incoming.append(reply + " ct direction reply ct state established accept")
        forward.append(f'iifname "{HOST_LINK}" oifname "{iface}" ' + outgoing[-1])
        forward.append(f'iifname "{iface}" oifname "{HOST_LINK}" ' + incoming[-1])
        if iface == uplink:
            nat.append(f'iifname "{HOST_LINK}" oifname "{iface}" {request} masquerade')

    def rules(name, hook, priority, rows, prefix="", kind="filter"):
        return (f" chain {name} {{\n  type {kind} hook {hook} priority {priority}; policy accept;\n"
                + "".join(f"  {prefix}{row}\n" for row in rows) + " }\n")

    namespace = ("delete table inet jason_graph_probe\ncreate table inet jason_graph_connected\n"
        "table inet jason_graph_connected {\n"
        + rules("inbound", "prerouting", -150, incoming + ["drop"], f'iifname "{PEER_LINK}" ')
        + rules("outbound", "postrouting", 150, outgoing + ["drop"], f'oifname "{PEER_LINK}" ')
        + "}\n")
    host = ("create table inet jason_graph_connected\ntable inet jason_graph_connected {\n"
        + rules("transit", "forward", -10, forward + [
            f'iifname "{HOST_LINK}" drop', f'oifname "{HOST_LINK}" drop'])
        + rules("local", "input", -10, [
            f'iifname "{HOST_LINK}" ip saddr {PEER} ip daddr {HOST} tcp sport 18000 ct direction reply ct state established accept',
            f'iifname "{HOST_LINK}" drop'])
        + rules("out", "postrouting", 99, nat, kind="nat") + "}\n")
    provider = "microsoft_graph_group_read_preprod"
    spec = secrets.PROVIDERS[provider]
    require(spec.get("environment") == "preproduction" and spec.get("create_only_secret") is True
            and spec["credential_dir"] == RUNTIME_ROOT / "openbao/microsoft-graph-group-read"
            and spec["secret_path"] == "secret/data/connectors/microsoft-graph/preproduction/group-read"
            and spec["role_name"] == spec["policy_name"] == "jason-microsoft-graph-preprod-group-read"
            and secrets.credential_permissions(provider) == (0, 0, 0o700, 0o600), "ISOLATED_PROFILE")
    acl = secrets.provider_policy_text(provider)
    require(prior_acl in ("absent", install.hash_bytes(acl.encode())), "CONFLICTING_ACL")
    routes = [[IP, "-n", NS, "route", "add", dest+"/32", "via", HOST, "dev", PEER_LINK]
              for dest in sorted([relay, *([bao] if openbao_transport is None else []), *dns, *https])]
    result = dict(engine_probe_stage_sha256=engine.digest, image=image, microsoft_ipv4=ms, resolvers=dns,
        host_nft=host, namespace_nft=namespace, routes=routes,
        relay_source=relay, relay_route=[IP, "route", "add", PEER+"/32", "via", gateway,
                                         "dev", relay_dev, "src", relay],
        origin=pilot.PILOT_ORIGIN, upstream=f"http://{PEER}:18000",
        openbao_url=f"http://{bao}:8200", provider=provider, role=spec["role_name"],
        acl=acl, prior_acl=prior_acl, certificate_thumbprint=certificate,
        generation=generation, valid_from=valid_from.isoformat(), valid_until=valid_until.isoformat(),
        window_start=window_start.isoformat(),
        on_failed_create=["verify-originally-absent-role-and-owned-issuance",
                          "revoke-owned-accessor-and-deactivate-new-role-without-kv-deletion",
                          "compare-acl-and-remove-only-if-new" if prior_acl == "absent" else "verify-unchanged-acl"],
        create_only=True, source=str(spec["credential_dir"]), projection=str(pilot.GRAPH_PROJECTION),
        readonly_files={"role-id": "role_id", "secret-id": "secret_id"},
        target_uid_gid=[1000, 1000], directory_mode="0700", file_mode="0600",
        secret_id_seconds=3600, token_seconds=300, token_uses=2, default_policy=False,
        launch=False, admin_login=False, production_docker=False, grant=False,
        rollback=["close-relay-and-verify-503", "retire-only-owned-projection-and-role",
                  "remove-exact-relay-and-namespace-routes", "restore-probe-rules-atomically",
                  "remove-original-host-table", "verify-original-engine-teardown"])
    if openbao_transport is not None:
        result.update(openbao_transport=openbao_transport, openbao_url=pilot.BAO_RELAY_ORIGIN)
    if forwarding_review is not None:
        result["forwarding_amendment"] = _forwarding_amendment(overlay=overlay, uplink=uplink,
            relay=relay, https=https, dns=dns, review=forwarding_review)
    return result
