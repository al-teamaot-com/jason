"""Configuration-driven eligibility for the existing universal approval service.

A route is not an authority grant. Match only current, authoritative registry
facts. Ambiguous or absent matches fail closed. No provider or capability
names are embedded here, and no new approval store or executor is introduced.
"""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
import hashlib
import json

from kernel.capabilities import CapabilityLifecycle

RISK = {'low': 0, 'medium': 1, 'high': 2, 'critical': 3}
CONTRACT_PREFIX = 'approval-contract-sha256:'
COMMON = {'role_members', 'disabled_principals', 'max_risk',
          'production_allowed', 'request_retention_allowed', 'max_ttl_seconds'}
ROUTE_KEYS = {'id', 'approval_classes', 'risk_levels', 'data_classifications',
              'permission_modes', 'registry_metadata', 'requester_kinds'}
OWNER_SELF_OPTION = {'owner_self_approval'}


def _keys(value, expected, *, optional=frozenset()):
    if not isinstance(value, dict) or not expected <= value.keys() or set(value) - expected - optional:
        raise ValueError('invalid registry approval policy fields')


def _text(value):
    return isinstance(value, str) and 0 < len(value) <= 256 and value == value.strip()


def _list(value, *, choices=None, nullable=False):
    if (not isinstance(value, list) or not 1 <= len(value) <= 128
            or any(not (_text(v) or (nullable and v is None)) for v in value)
            or len(set(value)) != len(value)
            or (choices is not None and not set(value) <= choices)):
        raise ValueError('invalid bounded registry approval selector')
    return set(value)


def validate_document(data):
    _keys(data, {'schema_version', 'policy_version', 'enabled', 'organizations'})
    if not _text(data['policy_version']) or type(data['enabled']) is not bool:
        raise ValueError('explicit versioned approval policy activation required')
    organizations = data['organizations']
    if not isinstance(organizations, dict) or not organizations or len(organizations) > 128:
        raise ValueError('bounded organization policies required')
    for org, policy in organizations.items():
        if not _text(org):
            raise ValueError('invalid approval organization')
        _keys(policy, COMMON | {'class_roles', 'routes', 'service_requesters'}, optional={'valid_until'})
        roles, classes = policy['role_members'], policy['class_roles']
        if (not isinstance(roles, dict) or not roles or len(roles) > 128
                or not isinstance(classes, dict) or not classes or len(classes) > 128):
            raise ValueError('explicit registry approver classes and roles required')
        for key, members in roles.items():
            if not _text(key):
                raise ValueError('invalid approval role')
            _list(members)
        for key, members in classes.items():
            if not _text(key):
                raise ValueError('invalid registry approver class')
            _list(members, choices=set(roles))
        disabled = policy['disabled_principals']
        if disabled != []:
            _list(disabled)
        if (type(policy['max_risk']) is not int or policy['max_risk'] not in range(4)
                or type(policy['production_allowed']) is not bool
                or type(policy['request_retention_allowed']) is not bool
                or type(policy['max_ttl_seconds']) is not int
                or not 60 <= policy['max_ttl_seconds'] <= 86400):
            raise ValueError('invalid registry approval risk, retention or lifetime')
        if 'valid_until' in policy:
            try:
                expires = datetime.fromisoformat(policy['valid_until'].replace('Z','+00:00'))
                if expires.tzinfo is None:
                    raise ValueError('timezone required')
            except (AttributeError, TypeError, ValueError) as exc:
                raise ValueError('invalid registry approval policy expiry') from exc
        routes = policy['routes']
        if not isinstance(routes, list) or not 1 <= len(routes) <= 128:
            raise ValueError('bounded registry approval routes required')
        route_ids = set()
        for route in routes:
            _keys(route, ROUTE_KEYS, optional=OWNER_SELF_OPTION)
            if 'owner_self_approval' in route:
                if type(route['owner_self_approval']) is not bool:
                    raise ValueError('owner self approval must be an explicit boolean')
                if route['owner_self_approval'] and (
                        route['approval_classes'] != ['owner']
                        or route['requester_kinds'] != ['human']):
                    raise ValueError('owner self approval requires a human Owner-only route')
            if not _text(route['id']) or route['id'] in route_ids:
                raise ValueError('duplicate or invalid approval route')
            route_ids.add(route['id'])
            _list(route['approval_classes'], choices=set(classes))
            _list(route['risk_levels'], choices=set(RISK))
            _list(route['data_classifications'])
            _list(route['permission_modes'], choices={'observe', 'execute'})
            _list(route['requester_kinds'], choices={'human', 'service'})
            selectors = route['registry_metadata']
            if not isinstance(selectors, dict) or not 1 <= len(selectors) <= 32:
                raise ValueError('explicit authoritative registry metadata selectors required')
            for field, allowed in selectors.items():
                if not _text(field):
                    raise ValueError('invalid approval metadata selector')
                _list(allowed)
        workloads = policy['service_requesters']
        if not isinstance(workloads, dict) or len(workloads) > 128:
            raise ValueError('invalid workload approval policy')
        for principal, entry in workloads.items():
            _keys(entry, {'microsoft_tenant_id', 'maximum_plan_steps', 'route_ids', 'client_ids'})
            if (not _text(principal) or not _text(entry['microsoft_tenant_id'])
                    or any(c.isspace() for c in entry['microsoft_tenant_id'])
                    or type(entry['maximum_plan_steps']) is not int
                    or not 1 <= entry['maximum_plan_steps'] <= 32):
                raise ValueError('invalid workload approval containment')
            _list(entry['route_ids'], choices=route_ids)
            _list(entry['client_ids'], nullable=True)


def resolve_route(policy, registry, capability, mode):
    if registry is None:
        raise PermissionError('registry approval policy requires the live capability registry')
    try:
        cap = registry.get_current(capability_name=capability, allow_pilot=False)
    except (KeyError, LookupError, ValueError) as exc:
        raise PermissionError('no active registered capability for approval') from exc
    if (cap.capability_name != capability or cap.lifecycle_status is not CapabilityLifecycle.ACTIVE
            or not cap.approval.required or not cap.approval.approver_classes
            or cap.risk_level.value not in RISK
            or RISK[cap.risk_level.value] > policy['max_risk']):
        raise PermissionError('registered capability is not eligible for this approval policy')
    # Generic routing is deliberately not an administrative/financial/disruption
    # exception. Routes select concrete reviewed registry facts; specialized
    # policies and the provider/central execution gates still apply.
    if mode == 'observe':
        if cap.metadata.get('read_only') != 'true':
            raise PermissionError('approval for observation requires a registered read-only operation')
    elif mode == 'execute':
        if (cap.metadata.get('write_capability') != 'true'
                or not cap.evidence.required or not cap.evidence.verification_requirements
                or not cap.idempotency_key_required):
            raise PermissionError('approved execution requires registered write, verification and idempotency contracts')
    else:
        raise PermissionError('permission mode outside generic approval lane')
    routes = [r for r in policy['routes']
              if mode in r['permission_modes']
              and set(cap.approval.approver_classes) == set(r['approval_classes'])
              and cap.risk_level.value in r['risk_levels']
              and cap.data_classifications <= set(r['data_classifications'])
              and all(cap.metadata.get(k) in values for k, values in r['registry_metadata'].items())]
    if len(routes) != 1:
        raise PermissionError('no unique reviewed approval route for registered action')
    return cap, routes[0]


def route_candidates(policy, route, requester):
    roles = {role for klass in route['approval_classes'] for role in policy['class_roles'][klass]}
    candidates = {actor for role in roles for actor in policy['role_members'][role]}
    candidates.difference_update(policy['disabled_principals'])
    # An explicitly reviewed Owner-only route may require the same human to
    # request and sign the exact Teams approval. No other requester or route
    # gains self approval. The signed callback, JKD grant, and provider service
    # identity remain mandatory, and this policy never executes a write.
    owner_roles = policy['class_roles'].get('owner', ())
    owner_members = {actor for role in owner_roles
                     for actor in policy['role_members'][role]}
    if not (route.get('owner_self_approval') is True
            and route['approval_classes'] == ['owner']
            and requester in owner_members):
        candidates.discard(requester)
    if not candidates:
        raise PermissionError('no available configured approver for registered action')
    return tuple(sorted(candidates))


def contract_token(cap):
    """Bind stable registry semantics, not dynamically generated timestamps."""
    value = asdict(cap)
    value.pop('created_at')
    value['stewardship'].pop('last_reviewed_at')
    def encode(v):
        if isinstance(v, (set, frozenset)):
            return sorted(v)
        raise TypeError('unsupported capability contract field')
    raw = json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False, default=encode)
    return CONTRACT_PREFIX + hashlib.sha256(raw.encode()).hexdigest()


def validate_request(policy, registry, request, *, pinned=False):
    cap, route = resolve_route(policy, registry, request.capability_name, request.permission_mode)
    if (request.requester_kind not in route['requester_kinds']
            or request.principal_id in policy['disabled_principals']
            or request.data_handling.classification not in cap.data_classifications
            or request.data_handling.classification not in route['data_classifications']
            or request.requested_mode not in cap.permitted_execution_modes
            or (request.capability_version is not None and request.capability_version != cap.version)):
        raise PermissionError('request outside reviewed registry approval route')
    if cap.client_isolation_required and request.client_id is None:
        raise PermissionError('registered capability requires an explicit client boundary')
    if request.requester_kind == 'service':
        entry = policy['service_requesters'].get(request.principal_id)
        if (entry is None or route['id'] not in entry['route_ids']
                or request.client_id not in entry['client_ids']):
            raise PermissionError('workload not authorized for this approval route and client')
    token = contract_token(cap)
    tokens = tuple(x for x in request.policy_ids if x.startswith(CONTRACT_PREFIX))
    if pinned:
        if tokens != (token,) or request.risk != cap.risk_level.value or request.capability_version != cap.version:
            raise PermissionError('reviewed registry capability contract changed')
    elif tokens:
        raise PermissionError('request cannot supply its own approval contract binding')
    return token
