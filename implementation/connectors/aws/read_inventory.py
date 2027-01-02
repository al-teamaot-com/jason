"""Credential-safe INF-015 inventory core; not a registered execution provider.

The trusted future orchestrator adapter must supply an already-authorized,
account/region-bound broker session with finite credentials and a bounded SDK
transport. This module does not acquire credentials or construct an SDK client.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from datetime import datetime, timedelta, timezone
import re
from typing import Mapping, Protocol

from .credential_binding import AwsCredentialBinding
from .platform import AwsCloudRequest, AwsOperationMode, AwsRequestPolicyError, build_governed_request
from .service_catalog import AwsService, service_profile


class AwsInventoryError(PermissionError):
    """Fixed safe error code only; no provider response, cursor or URL."""


class BoundReadTransport(Protocol):
    def read(
        self, service: AwsService, action: str, region: str,
        arguments: Mapping[str, object],
    ) -> Mapping[str, object]: ...


@dataclass(frozen=True, slots=True)
class AwsInventoryResult:
    account_id: str
    organization_id: str | None
    region: str | None
    service: AwsService
    action: str
    pages: int
    records: tuple[Mapping[str, object], ...]
    selection: tuple[tuple[str, str], ...] = ()


# These are the initially implemented complete-collection shapes, not arbitrary
# forwarding of the broader planning catalogue.
_OPERATIONS = {
    (AwsService.EC2, 'DescribeInstances'): ('Reservations', 'NextToken'),
    (AwsService.EC2, 'DescribeVolumes'): ('Volumes', 'NextToken'),
    (AwsService.ROUTE53, 'ListHostedZones'): ('HostedZones', 'Marker'),
    (AwsService.WORKSPACES, 'DescribeWorkspaces'): ('Workspaces', 'NextToken'),
    (AwsService.INVOICING, 'ListInvoiceSummaries'): ('InvoiceSummaries', 'NextToken'),
    (AwsService.CLOUDWATCH, 'DescribeAlarms'): (None, 'NextToken'),
    (AwsService.BACKUP, 'ListBackupVaults'): ('BackupVaultList', 'NextToken'),
    (AwsService.BACKUP, 'ListBackupJobs'): ('BackupJobs', 'NextToken'),
    (AwsService.ROUTE53, 'ListResourceRecordSets'): ('ResourceRecordSets', 'RecordCursor'),
}
_MAX_PAGES = 100
_MAX_RECORDS = 10000
_ALARM_COLLECTIONS = {'MetricAlarm': 'MetricAlarms', 'CompositeAlarm': 'CompositeAlarms',
                      'LogAlarm': 'LogAlarms'}
_DNS_TYPES = r'A|AAAA|CAA|CNAME|DS|HTTPS|MX|NAPTR|NS|PTR|SOA|SPF|SRV|SSHFP|SVCB|TLSA|TXT'
_DNS_NAME = r'(?:[A-Za-z0-9_*-]{1,63}\.){1,127}'



def _require(value: bool, code: str) -> None:
    if not value:
        raise AwsInventoryError(code)


def _map(value: object) -> Mapping[str, object]:
    _require(isinstance(value, Mapping), 'AWS_MALFORMED_RESPONSE')
    return value


def _rows(value: object) -> list:
    _require(isinstance(value, list) and len(value) <= _MAX_RECORDS,
             'AWS_MALFORMED_RESPONSE')
    return value


def _scalar(value: object, pattern: str) -> str:
    _require(isinstance(value, str) and re.fullmatch(pattern, value) is not None,
             'AWS_MALFORMED_RESPONSE')
    return value


def _call(transport, service, action, region, arguments):
    try:
        response = transport.read(service, action, region, arguments)
    except Exception:
        # Do not retain provider exceptions, request parameters, response bodies
        # or signed URLs in the outward exception or its cause.
        response = None
    if response is None:
        raise AwsInventoryError('AWS_PROVIDER_READ_FAILED')
    return _map(response)


def _identity(transport, binding):
    response = _call(transport, AwsService.STS, 'GetCallerIdentity',
                     binding.home_region, {})
    role = re.escape(binding.role.role_arn.rsplit('/', 1)[-1])
    prefix = re.escape(binding.role.session_name_prefix)
    expected = rf'arn:aws:sts::{binding.account_id}:assumed-role/{role}/{prefix}[A-Za-z0-9_+=,.@-]*'
    _require(response.get('Account') == binding.account_id
             and isinstance(response.get('Arn'), str)
             and re.fullmatch(expected, response['Arn']) is not None,
             'AWS_SESSION_IDENTITY_MISMATCH')


def _period(parameters):
    _require(set(parameters) == {'year', 'month'}
             and type(parameters['year']) is int
             and type(parameters['month']) is int
             and 2000 <= parameters['year'] <= 9999
             and 1 <= parameters['month'] <= 12
             and (parameters['year'], parameters['month']) >= (2025, 6),
             'AWS_EXACT_BILLING_PERIOD_REQUIRED')
    return {'Year': parameters['year'], 'Month': parameters['month']}


def _in_zone(name, zone_name):
    return name.casefold() == zone_name.casefold() or name.casefold().endswith('.' + zone_name.casefold())


def _record(service, action, row, account, period, region, selection, zone_name):
    item = _map(row)
    if service is AwsService.EC2:
        if action == 'DescribeInstances':
            return {'id': _scalar(item.get('InstanceId'), r'i-[0-9a-f]{8,17}'),
                    'state': _scalar(_map(item.get('State')).get('Name'),
                                    r'pending|running|shutting-down|terminated|stopping|stopped')}
        return {'id': _scalar(item.get('VolumeId'), r'vol-[0-9a-f]{8,17}'),
                'state': _scalar(item.get('State'), r'creating|available|in-use|deleting|deleted|error')}
    if service is AwsService.CLOUDWATCH:
        name = _scalar(item.get('AlarmName'), r'[A-Za-z0-9_. -]{1,255}')
        arn = item.get('AlarmArn')
        _require(arn == f'arn:aws:cloudwatch:{region}:{account}:alarm:{name}',
                 'AWS_INVENTORY_SCOPE_MISMATCH')
        enabled = item.get('ActionsEnabled')
        _require(type(enabled) is bool, 'AWS_MALFORMED_RESPONSE')
        return {'id': arn, 'state': _scalar(item.get('StateValue'), r'OK|ALARM|INSUFFICIENT_DATA'),
                'actions_enabled': enabled, 'alarm_type': dict(selection)['alarm_type']}
    if service is AwsService.BACKUP and action == 'ListBackupJobs':
        _require(item.get('AccountId') == account, 'AWS_INVENTORY_SCOPE_MISMATCH')
        created = item.get('CreationDate')
        dates = dict(selection)
        start, end = (datetime.fromisoformat(dates[k]) for k in ('created_after', 'created_before'))
        _require(isinstance(created, datetime) and created.tzinfo is not None
                 and created.utcoffset() is not None and start < created < end,
                 'AWS_INVENTORY_SCOPE_MISMATCH')
        name = _scalar(item.get('BackupVaultName'), r'[A-Za-z0-9_-]{1,50}')
        _require(item.get('BackupVaultArn') == f'arn:aws:backup:{region}:{account}:backup-vault:{name}',
                 'AWS_INVENTORY_SCOPE_MISMATCH')
        state = _scalar(item.get('State'), r'CREATED|PENDING|RUNNING|ABORTING|ABORTED|COMPLETED|FAILED|EXPIRED|PARTIAL')
        category = item.get('MessageCategory')
        _require(category is None or isinstance(category, str) and 0 < len(category) <= 256,
                 'AWS_MALFORMED_RESPONSE')
        completed_status = None
        if state == 'COMPLETED':
            completed_status = ('success' if category == 'SUCCESS' else
                                'unknown' if category is None else 'completed_with_issues')
        return {'id': _scalar(item.get('BackupJobId'), r'[A-Za-z0-9-]{1,128}'),
                'state': state, 'completed_status': completed_status,
                'created_at': created.astimezone(timezone.utc).isoformat()}
    if service is AwsService.BACKUP:
        name = _scalar(item.get('BackupVaultName'), r'[A-Za-z0-9_-]{1,50}')
        arn = item.get('BackupVaultArn')
        _require(arn == f'arn:aws:backup:{region}:{account}:backup-vault:{name}',
                 'AWS_INVENTORY_SCOPE_MISMATCH')
        count = item.get('NumberOfRecoveryPoints')
        locked = item.get('Locked')
        _require(type(count) is int and count >= 0
                 and (locked is None or type(locked) is bool), 'AWS_MALFORMED_RESPONSE')
        return {'id': arn, 'recovery_point_count': count, 'locked': locked}
    if service is AwsService.ROUTE53 and action == 'ListResourceRecordSets':
        name = _scalar(item.get('Name'), _DNS_NAME)
        _require(len(name) <= 255 and _in_zone(name, zone_name), 'AWS_INVENTORY_SCOPE_MISMATCH')
        record_type = _scalar(item.get('Type'), _DNS_TYPES)
        # Routing policy set identity is customer-generated text. Hash it rather
        # than returning the raw identifier or any ResourceRecords/AliasTarget.
        variant = item.get('SetIdentifier')
        _require(variant is None or isinstance(variant, str)
                 and 0 < len(variant) <= 128, 'AWS_MALFORMED_RESPONSE')
        try:
            variant_hash = sha256(variant.encode()).hexdigest() if variant is not None else None
        except UnicodeError:
            variant_hash = None
        _require(variant is None or variant_hash is not None, 'AWS_MALFORMED_RESPONSE')
        zone = dict(selection)['hosted_zone_id']
        identity = (zone, name.casefold(), record_type, variant_hash)
        return {'id': sha256(repr(identity).encode()).hexdigest(), 'zone_id': zone,
                'name': name, 'type': record_type, 'routing_identifier_sha256': variant_hash}
    if service is AwsService.ROUTE53:
        private = _map(item.get('Config')).get('PrivateZone')
        _require(type(private) is bool, 'AWS_MALFORMED_RESPONSE')
        return {'id': _scalar(item.get('Id'), r'/hostedzone/Z[A-Z0-9]{1,63}'),
                'private': private}
    if service is AwsService.WORKSPACES:
        return {'id': _scalar(item.get('WorkspaceId'), r'ws-[a-z0-9]{8,63}'),
                'state': _scalar(item.get('State'), r'PENDING|AVAILABLE|IMPAIRED|UNHEALTHY|REBOOTING|STARTING|REBUILDING|RESTORING|MAINTENANCE|ADMIN_MAINTENANCE|TERMINATING|TERMINATED|SUSPENDED|UPDATING|STOPPING|STOPPED|ERROR')}
    # Only invoices proved to belong solely to this account are admitted.
    # A payer invoice may represent other linked accounts; the list can contain
    # only one source even when the reported total is larger.
    sources = item.get('BillSourceAccounts')
    billing = _map(item.get('BillingPeriod'))
    _require(item.get('AccountId') == account
             and item.get('ReceiverRole') == 'BUYER'
             and sources == [account]
             and type(item.get('BillSourceAccountsTotalCount')) is int
             and item['BillSourceAccountsTotalCount'] == 1
             and type(billing.get('Year')) is int
             and type(billing.get('Month')) is int
             and billing == period, 'AWS_INVOICE_SCOPE_MISMATCH')
    return {'id': _scalar(item.get('InvoiceId'), r'[A-Za-z0-9_-]{1,128}'),
            'type': _scalar(item.get('InvoiceType'),
                            r'INVOICE|CREDIT_MEMO|PAYMENT_RECEIPT|SETTLEMENT_STATEMENT|SETTLEMENT_STATEMENT_CREDIT'),
            'year': period['Year'], 'month': period['Month']}


def read_complete_inventory(
    request: AwsCloudRequest, *, binding: AwsCredentialBinding,
    allowed_regions: frozenset[str],
    allowed_operations: frozenset[tuple[AwsService, str]],
    transport: BoundReadTransport,
    allowed_hosted_zones: frozenset[str] = frozenset(),
) -> AwsInventoryResult:
    """Collect complete bounded normalized inventory; never emit partial output.

    This is an internal connector adapter seam, not an authority context or
    credential broker. The caller must establish the governed client/account
    binding and same-session call transport before entering it.
    """
    _require(type(request) is AwsCloudRequest and type(request.service) is AwsService
             and type(request.action) is str and request.mode is AwsOperationMode.READ,
             'AWS_INVENTORY_OPERATION_UNAVAILABLE')
    operation = (request.service, request.action)
    _require(operation in _OPERATIONS and operation in allowed_operations,
             'AWS_INVENTORY_OPERATION_UNAVAILABLE')
    try:
        governed = build_governed_request(request)
    except AwsRequestPolicyError:
        governed = None
    _require(governed is not None, 'AWS_INVENTORY_OPERATION_UNAVAILABLE')
    _require((governed.account_id, governed.organization_id)
             == (binding.account_id, binding.organization_id),
             'AWS_BINDING_SCOPE_MISMATCH')
    regional = service_profile(governed.service).regional
    # AWS Invoice Management's documented service endpoint is us-east-1.
    # This region must itself be explicitly in the trusted binding allowlist.
    region = ('us-east-1' if governed.service is AwsService.INVOICING else
              governed.region if regional else binding.home_region)
    _require((regional or governed.region is None)
             and isinstance(region, str)
             and region in allowed_regions and binding.home_region in allowed_regions
             and re.fullmatch(r'[a-z]{2}-[a-z]+-[0-9]+', region) is not None,
             'AWS_REGION_OUTSIDE_BINDING')
    parameters = governed.parameters
    period = None
    arguments = {}
    selection = ()
    zone_name = None
    if governed.service is AwsService.INVOICING:
        period = _period(parameters)
        arguments = {'Selector': {'ResourceType': 'ACCOUNT_ID', 'Value': binding.account_id},
                     'Filter': {'BillingPeriod': period, 'ReceiverRole': 'BUYER'}}
    elif governed.service is AwsService.BACKUP and governed.action == 'ListBackupJobs':
        _require(set(parameters) == {'created_after', 'created_before'},
                 'AWS_EXACT_BACKUP_WINDOW_REQUIRED')
        dates = []
        for key in ('created_after', 'created_before'):
            value = parameters[key]
            _require(isinstance(value, str) and re.fullmatch(
                r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z', value) is not None,
                'AWS_EXACT_BACKUP_WINDOW_REQUIRED')
            try:
                date = datetime.fromisoformat(value)
            except ValueError:
                date = None
            _require(date is not None, 'AWS_EXACT_BACKUP_WINDOW_REQUIRED')
            dates.append(date)
        start, end = dates
        now = datetime.now(timezone.utc)
        # AWS only exposes the last 30 days. Keep margin for bounded traversal.
        _require(now - timedelta(days=29) <= start < end <= now,
                 'AWS_EXACT_BACKUP_WINDOW_REQUIRED')
        selection = (('created_after', start.isoformat()), ('created_before', end.isoformat()))
        arguments = {'ByAccountId': binding.account_id, 'ByCreatedAfter': start, 'ByCreatedBefore': end}
    elif governed.service is AwsService.CLOUDWATCH:
        _require(set(parameters) == {'alarm_type'}
                 and isinstance(parameters['alarm_type'], str)
                 and parameters['alarm_type'] in _ALARM_COLLECTIONS,
                 'AWS_EXACT_ALARM_TYPE_REQUIRED')
        alarm_type = parameters['alarm_type']
        selection = (('alarm_type', alarm_type),)
        arguments = {'AlarmTypes': [alarm_type]}
    elif governed.service is AwsService.ROUTE53 and governed.action == 'ListResourceRecordSets':
        _require(set(parameters) == {'hosted_zone_id'}
                 and isinstance(parameters['hosted_zone_id'], str)
                 and re.fullmatch(r'Z[A-Z0-9]{1,63}', parameters['hosted_zone_id']) is not None
                 and parameters['hosted_zone_id'] in allowed_hosted_zones
                 and (AwsService.ROUTE53, 'GetHostedZone') in allowed_operations,
                 'AWS_EXACT_HOSTED_ZONE_REQUIRED')
        zone = parameters['hosted_zone_id']
        selection = (('hosted_zone_id', zone),)
        arguments = {'HostedZoneId': zone}
    else:
        _require(not parameters, 'AWS_INVENTORY_PARAMETERS_UNSUPPORTED')
    _identity(transport, binding)
    if selection and selection[0][0] == 'hosted_zone_id':
        zone_readback = _call(transport, AwsService.ROUTE53, 'GetHostedZone', region,
                              {'Id': zone})
        hosted = _map(zone_readback.get('HostedZone'))
        _require(hosted.get('Id') == f'/hostedzone/{zone}', 'AWS_INVENTORY_SCOPE_MISMATCH')
        zone_name = _scalar(hosted.get('Name'), _DNS_NAME)
        _require(len(zone_name) <= 255, 'AWS_MALFORMED_RESPONSE')
    collection, cursor_key = _OPERATIONS[operation]
    if governed.service is AwsService.CLOUDWATCH:
        collection = _ALARM_COLLECTIONS[alarm_type]
    records, cursors = {}, set()
    for page in range(1, _MAX_PAGES + 1):
        response = _call(transport, *operation, region, arguments)
        if governed.service is AwsService.CLOUDWATCH:
            # A single expressly requested family: refuse cross-family rows.
            for other in _ALARM_COLLECTIONS.values():
                if other != collection:
                    _require(other not in response or response[other] == [],
                             'AWS_INVENTORY_SCOPE_MISMATCH')
        for row in _rows(response.get(collection)):
            items = [row]
            if governed.service is AwsService.EC2 and governed.action == 'DescribeInstances':
                reservation = _map(row)
                _require(reservation.get('OwnerId') == binding.account_id,
                         'AWS_INVENTORY_SCOPE_MISMATCH')
                items = _rows(reservation.get('Instances'))
            for item in items:
                record = _record(*operation, item, binding.account_id, period, region, selection, zone_name)
                identifier = record['id']
                _require(identifier not in records and len(records) < _MAX_RECORDS,
                         'AWS_INVENTORY_DUPLICATE_OR_LIMIT')
                records[identifier] = record
        if cursor_key == 'RecordCursor':
            truncated = response.get('IsTruncated')
            _require(type(truncated) is bool, 'AWS_PAGINATION_MALFORMED')
            parts = (response.get('NextRecordName'), response.get('NextRecordType'),
                     response.get('NextRecordIdentifier'))
            if not truncated:
                _require(parts == (None, None, None), 'AWS_PAGINATION_MALFORMED')
                token = None
            else:
                name, kind, variant = parts
                _require(isinstance(name, str) and 0 < len(name) <= 255
                         and re.fullmatch(_DNS_NAME, name) is not None and _in_zone(name, zone_name)
                         and isinstance(kind, str) and re.fullmatch(_DNS_TYPES, kind) is not None
                         and (variant is None or isinstance(variant, str)
                              and 0 < len(variant) <= 128),
                         'AWS_PAGINATION_MALFORMED')
                _require(parts not in cursors, 'AWS_PAGINATION_MALFORMED')
                cursors.add(parts)
                arguments = {'HostedZoneId': zone, 'StartRecordName': name, 'StartRecordType': kind}
                if variant is not None:
                    arguments['StartRecordIdentifier'] = variant
                continue
        elif cursor_key == 'Marker':
            truncated = response.get('IsTruncated')
            _require(type(truncated) is bool, 'AWS_PAGINATION_MALFORMED')
            token = response.get('NextMarker')
            _require(truncated == (token is not None), 'AWS_PAGINATION_MALFORMED')
        else:
            token = response.get('NextToken')
        if token is None:
            return AwsInventoryResult(binding.account_id, binding.organization_id,
                                      governed.region, *operation, page,
                                      tuple(records.values()), selection)
        _require(isinstance(token, str) and 0 < len(token) <= 8192
                 and token not in cursors, 'AWS_PAGINATION_MALFORMED')
        cursors.add(token)
        arguments = {**arguments, cursor_key: token}
    raise AwsInventoryError('AWS_PAGINATION_LIMIT')
