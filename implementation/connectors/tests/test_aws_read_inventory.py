from dataclasses import asdict, replace
import json

import pytest

from aws.credential_binding import AwsCredentialBinding, AwsCredentialBindingError, AwsRoleBinding
from aws.platform import AwsCloudRequest, AwsOperationMode, AwsRequestPolicyError
from aws.read_inventory import AwsInventoryError, read_complete_inventory
from aws.service_catalog import AwsService

ACCOUNT = '123456789012'
OTHER = '210987654321'
ROLE = AwsRoleBinding('aws.readonly.assume_role', f'arn:aws:iam::{ACCOUNT}:role/JasonReadOnly')
BINDING = AwsCredentialBinding(ACCOUNT, None, ROLE)
IDENTITY = {'Account': ACCOUNT, 'Arn': f'arn:aws:sts::{ACCOUNT}:assumed-role/JasonReadOnly/jason-test'}
REGIONS = frozenset({'us-east-1', 'us-west-2'})
SECRET = 'https://example.invalid/signed?credential=secret'


class Transport:
    def __init__(self, *pages, identity=IDENTITY):
        self.calls = []
        self.responses = iter([identity, *pages])

    def read(self, service, action, region, arguments):
        self.calls.append((service, action, region, arguments))
        result = next(self.responses)
        if isinstance(result, Exception):
            raise result
        return result


def req(service=AwsService.EC2, action='DescribeInstances', region='us-west-2', **kwargs):
    return AwsCloudRequest(service, action, ACCOUNT, None, region, **kwargs)


def execute(request, transport, binding=BINDING):
    return read_complete_inventory(request, binding=binding, allowed_regions=REGIONS,
                                   allowed_operations=frozenset({(AwsService.EC2, 'DescribeInstances'),
                                      (AwsService.EC2, 'DescribeVolumes'), (AwsService.ROUTE53, 'ListHostedZones'),
                                      (AwsService.WORKSPACES, 'DescribeWorkspaces'),
                                      (AwsService.INVOICING, 'ListInvoiceSummaries')}), transport=transport)


def instances(*ids, owner=ACCOUNT, **kw):
    return {'Reservations': [{'OwnerId': owner, 'Instances': [
        {'InstanceId': id, 'State': {'Name': 'running'}, 'UserData': SECRET}
        for id in ids]}], **kw}


def invoice(id='INV-1', **kw):
    return {'InvoiceId': id, 'AccountId': ACCOUNT, 'BillSourceAccounts': [ACCOUNT],
            'BillSourceAccountsTotalCount': 1, 'InvoiceType': 'INVOICE', 'ReceiverRole':'BUYER',
            'BillingPeriod': {'Year': 2026, 'Month': 12}, 'InvoicePDF': SECRET, **kw}


def inv_req():
    return req(AwsService.INVOICING, 'ListInvoiceSummaries', None,
               parameters={'year': 2026, 'month': 12})


def zones(*ids, **kw):
    return {'HostedZones': [{'Id': id, 'Config': {'PrivateZone': False}, 'Name': SECRET}
                           for id in ids], **kw}


def test_account_binding_and_same_session_identity():
    with pytest.raises(AwsCredentialBindingError):
        AwsCredentialBinding(OTHER, None, ROLE)
    with pytest.raises(AwsCredentialBindingError):
        replace(BINDING, organization_id='o-')
    for identity in ({**IDENTITY, 'Account': OTHER},
                     {**IDENTITY, 'Arn': f'arn:aws:sts::{ACCOUNT}:assumed-role/Other/jason-test'},
                     {**IDENTITY, 'Arn': f'arn:aws:iam::{ACCOUNT}:user/JasonReadOnly'},
                     {**IDENTITY, 'Arn': f'arn:aws:sts::{ACCOUNT}:assumed-role/JasonReadOnly/other'}):
        transport = Transport(identity=identity)
        with pytest.raises(AwsInventoryError, match='AWS_SESSION_IDENTITY_MISMATCH'):
            execute(req(), transport)
        assert len(transport.calls) == 1


@pytest.mark.parametrize('case', [
    replace(req(), account_id=OTHER),
    replace(req(), organization_id='o-abcdefghij'),
    replace(req(), region='eu-west-1'),
    replace(req(), parameters={'Filters': [SECRET]}),
    req(AwsService.ROUTE53, 'ListHostedZones', 'us-east-1'),
    replace(req(), mode=AwsOperationMode.RECOMMEND),
    replace(req(), mode=AwsOperationMode.WRITE_WITH_APPROVAL),
    replace(req(), action='TerminateInstances'),
    req(AwsService.INVOICING, 'GetInvoicePDF', None),
    req(AwsService.ORGANIZATIONS, 'ListAccounts', None),
])
def test_unauthorized_or_unsupported_scope_stops_before_transport(case):
    transport = Transport()
    with pytest.raises((AwsInventoryError, AwsRequestPolicyError)):
        execute(case, transport)
    assert transport.calls == []


def test_ec2_complete_pagination_and_normalization():
    transport = Transport(instances('i-12345678', NextToken='cursor-one'),
                          {'Reservations': [], 'NextToken': 'cursor-two'},
                          instances('i-23456789', NextToken=None))
    result = execute(req(), transport)
    assert result.pages == 3
    assert result.records == ({'id':'i-12345678', 'state':'running'},
                              {'id':'i-23456789', 'state':'running'})
    assert transport.calls[-1][-1] == {'NextToken': 'cursor-two'}
    assert SECRET not in json.dumps(asdict(result))
    assert 'cursor' not in json.dumps(asdict(result))
    assert all(call[2] == 'us-west-2' for call in transport.calls[1:])


@pytest.mark.parametrize('pages', [
    [instances('i-12345678', owner=OTHER)],
    [instances('i-12345678', NextToken='repeat'), instances('i-23456789', NextToken='repeat')],
    [instances('i-12345678', NextToken='repeat'), instances('i-12345678')],
    [instances('i-12345678', NextToken=''),],
    [{'Reservations': None}],
    [{'Reservations': [{ 'OwnerId': ACCOUNT }]}],
    [instances('i-12345678', NextToken='next'), RuntimeError(SECRET)],
])
def test_partial_malformed_or_denied_never_returns_results(pages):
    with pytest.raises(AwsInventoryError) as err:
        execute(req(), Transport(*pages))
    assert SECRET not in str(err.value)
    assert err.value.__cause__ is None
    assert err.value.__context__ is None


def test_route53_uses_marker_and_requires_truncation_contract():
    transport = Transport(zones('/hostedzone/ZFIRST', IsTruncated=True, NextMarker='next'),
                          zones('/hostedzone/ZSECOND', IsTruncated=False))
    result = execute(req(AwsService.ROUTE53, 'ListHostedZones', None), transport)
    assert result.pages == 2 and len(result.records) == 2
    assert transport.calls[-1][-1] == {'Marker':'next'}
    assert SECRET not in repr(result)
    for page in (zones(IsTruncated=True), zones(IsTruncated=False, NextMarker='next'),
                 zones(), zones(IsTruncated='false')):
        with pytest.raises(AwsInventoryError):
            execute(req(AwsService.ROUTE53, 'ListHostedZones', None), Transport(page))


def test_workspaces_and_volume_minimal_shape():
    result = execute(req(AwsService.WORKSPACES, 'DescribeWorkspaces'), Transport({
        'Workspaces': [{'WorkspaceId':'ws-123456789','State':'AVAILABLE','UserName':SECRET}],
    }))
    assert result.records == ({'id':'ws-123456789','state':'AVAILABLE'},)
    result = execute(req(action='DescribeVolumes'), Transport({
        'Volumes': [{'VolumeId':'vol-12345678','State':'available','Tags':SECRET}],
    }))
    assert result.records == ({'id':'vol-12345678','state':'available'},)


def test_invoice_exact_scope_and_no_signed_urls():
    transport = Transport({'InvoiceSummaries':[invoice()], 'NextToken':'next'},
                          {'InvoiceSummaries':[invoice('INV-2')]})
    result = execute(inv_req(), transport)
    assert result.records == tuple({'id':id, 'type':'INVOICE','year':2026,'month':12}
                                  for id in ('INV-1','INV-2'))
    assert transport.calls[1][-1] == {'Selector':{'ResourceType':'ACCOUNT_ID','Value':ACCOUNT},
                                      'Filter':{'BillingPeriod':{'Year':2026,'Month':12}, 'ReceiverRole':'BUYER'}}
    assert SECRET not in repr(result)


@pytest.mark.parametrize('extra', [
    {'AccountId':OTHER}, {'BillSourceAccounts':[OTHER]},
    {'BillSourceAccountsTotalCount':2}, {'BillSourceAccountsTotalCount':True},
    {'BillingPeriod':{'Year':2026,'Month':11}},
    {'BillSourceAccounts':None}, {'InvoiceId':SECRET},
    {'ReceiverRole':'SELLER'}, {'ReceiverRole':'RESELLER'}, {'ReceiverRole':None},
])
def test_invoice_scope_rejects_payer_ambiguity_other_month_and_urls(extra):
    transport = Transport({'InvoiceSummaries':[{**invoice(),**extra}]})
    with pytest.raises(AwsInventoryError):
        execute(inv_req(), transport)


def test_real_zero_and_page_budget(monkeypatch):
    assert execute(req(), Transport({'Reservations':[]})).records == ()
    import aws.read_inventory as module
    monkeypatch.setattr(module, '_MAX_PAGES', 2)
    with pytest.raises(AwsInventoryError, match='AWS_PAGINATION_LIMIT'):
        execute(req(), Transport({'Reservations':[], 'NextToken':'1'},
                                 {'Reservations':[], 'NextToken':'2'}))

def test_configured_operational_role_does_not_imply_billing_scope():
    transport = Transport()
    with pytest.raises(AwsInventoryError, match='AWS_INVENTORY_OPERATION_UNAVAILABLE'):
        read_complete_inventory(inv_req(), binding=BINDING, allowed_regions=REGIONS,
                                allowed_operations=frozenset({(AwsService.EC2, 'DescribeInstances')}),
                                transport=transport)
    assert transport.calls == []

def test_invoice_missing_buyer_role_and_pre_role_filter_window_denied():
    row = invoice()
    del row['ReceiverRole']
    with pytest.raises(AwsInventoryError, match='AWS_INVOICE_SCOPE_MISMATCH'):
        execute(inv_req(), Transport({'InvoiceSummaries':[row]}))
    transport = Transport()
    with pytest.raises(AwsInventoryError, match='AWS_EXACT_BILLING_PERIOD_REQUIRED'):
        execute(replace(inv_req(), parameters={'year':2025,'month':5}), transport)
    assert transport.calls == []

def test_invalid_action_is_never_echoed_or_forwarded():
    transport = Transport()
    token_like = 'SecretSessionToken123'
    with pytest.raises(AwsInventoryError) as err:
        execute(replace(req(), action=token_like), transport)
    assert str(err.value) == 'AWS_INVENTORY_OPERATION_UNAVAILABLE'
    assert token_like not in repr(err.value)
    assert err.value.__cause__ is None and err.value.__context__ is None
    assert transport.calls == []


def test_invoicing_forces_explicit_allowed_us_east_1_endpoint():
    binding = replace(BINDING, home_region='us-west-2')
    transport = Transport({'InvoiceSummaries':[invoice()]})
    execute(inv_req(), transport, binding=binding)
    assert transport.calls[0][2] == 'us-west-2'
    assert transport.calls[1][2] == 'us-east-1'
    transport = Transport()
    with pytest.raises(AwsInventoryError, match='AWS_REGION_OUTSIDE_BINDING'):
        read_complete_inventory(inv_req(), binding=binding,
                                allowed_regions=frozenset({'us-west-2'}),
                                allowed_operations=frozenset({(AwsService.INVOICING,'ListInvoiceSummaries')}),
                                transport=transport)
    assert transport.calls == []
