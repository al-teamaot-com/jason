from dataclasses import replace
import pytest
from aws.read_inventory import read_complete_inventory, AwsInventoryError
from aws.service_catalog import AwsService
from test_aws_read_inventory import BINDING, ACCOUNT, OTHER, REGIONS, SECRET, Transport, req

ALARM = (AwsService.CLOUDWATCH, 'DescribeAlarms')
VAULT = (AwsService.BACKUP, 'ListBackupVaults')
RECORDS = (AwsService.ROUTE53, 'ListResourceRecordSets')
GET_ZONE = (AwsService.ROUTE53, 'GetHostedZone')
OPS = frozenset({ALARM, VAULT, RECORDS, GET_ZONE})
ZONE = 'ZAPPROVED'
ZONE_READ = {'HostedZone':{'Id':f'/hostedzone/{ZONE}', 'Name':'example.invalid.'}}


def execute(request, transport, *, zones=frozenset({ZONE}), operations=OPS):
    return read_complete_inventory(request, binding=BINDING, allowed_regions=REGIONS,
                                   allowed_operations=operations,
                                   allowed_hosted_zones=zones, transport=transport)


def alarm(name='Alarm-1', owner=ACCOUNT, region='us-west-2', **fields):
    return {'AlarmName':name, 'AlarmArn':f'arn:aws:cloudwatch:{region}:{owner}:alarm:{name}',
            'StateValue':'ALARM', 'ActionsEnabled':True, 'StateReasonData':SECRET,
            'AlarmActions':[SECRET], **fields}


def alarm_req(family='MetricAlarm'):
    return req(*ALARM, parameters={'alarm_type':family})


@pytest.mark.parametrize('family,collection', [
    ('MetricAlarm','MetricAlarms'),('CompositeAlarm','CompositeAlarms'),('LogAlarm','LogAlarms')
])
def test_alarm_family_exact_complete_inventory(family, collection):
    t = Transport({collection:[alarm()], 'NextToken':'next'},
                  {collection:[], 'NextToken':'later'},
                  {collection:[alarm('Alarm-2')]})
    result = execute(alarm_req(family), t)
    assert result.pages == 3 and len(result.records) == 2
    assert result.selection == (('alarm_type',family),)
    assert t.calls[1][-1] == {'AlarmTypes':[family]}
    assert t.calls[-1][-1] == {'AlarmTypes':[family], 'NextToken':'later'}
    assert all(row['alarm_type'] == family and row['state']=='ALARM' for row in result.records)
    assert SECRET not in repr(result)


@pytest.mark.parametrize('page', [
    {'MetricAlarms':[alarm(owner=OTHER)]},
    {'MetricAlarms':[alarm(region='us-east-1')]},
    {'MetricAlarms':[alarm()], 'CompositeAlarms':[alarm()]},
    {'CompositeAlarms':[]},
    {'MetricAlarms':None},
    {'MetricAlarms':[alarm(StateReason=SECRET, StateValue='UNKNOWN')]},
    {'MetricAlarms':[alarm(name=SECRET)]},
])
def test_alarm_malformed_or_cross_scope_denied(page):
    with pytest.raises(AwsInventoryError):
        execute(alarm_req(), Transport(page))


def test_alarm_zero_is_exact_family_and_unsupported_filter_denied():
    result = execute(alarm_req('LogAlarm'), Transport({'LogAlarms':[]}))
    assert result.records == () and result.selection == (('alarm_type','LogAlarm'),)
    for request in (req(*ALARM), alarm_req('all'), replace(alarm_req(), parameters={'AlarmNamePrefix':SECRET})):
        t = Transport()
        with pytest.raises(AwsInventoryError):
            execute(request,t)
        assert t.calls == []


def vault(name='Vault1', owner=ACCOUNT, region='us-west-2', **fields):
    return {'BackupVaultName':name, 'BackupVaultArn':f'arn:aws:backup:{region}:{owner}:backup-vault:{name}',
            'NumberOfRecoveryPoints':3, 'Locked':True, 'EncryptionKeyArn':SECRET, **fields}


def test_backup_vault_inventory_never_claims_restore_health():
    t = Transport({'BackupVaultList':[vault()], 'NextToken':'next'}, {'BackupVaultList':[vault('Vault2')]})
    result = execute(req(*VAULT), t)
    assert result.pages == 2 and len(result.records) == 2
    assert result.records[0] == {'id':vault()['BackupVaultArn'],'recovery_point_count':3,'locked':True}
    assert SECRET not in repr(result)
    row = vault()
    del row['Locked']
    result = execute(req(*VAULT), Transport({'BackupVaultList':[row]}))
    assert result.records[0]['locked'] is None


@pytest.mark.parametrize('page',[
    {'BackupVaultList':[vault(owner=OTHER)]}, {'BackupVaultList':[vault(region='us-east-1')]},
    {'BackupVaultList':[vault(NumberOfRecoveryPoints=True)]},
    {'BackupVaultList':[vault(NumberOfRecoveryPoints=-1)]},
    {'BackupVaultList':[vault(Locked='false')]}, {'BackupVaultList':None},
])
def test_backup_vault_malformed_or_cross_scope_denied(page):
    with pytest.raises(AwsInventoryError):
        execute(req(*VAULT), Transport(page))


def record(name='mail.example.invalid.', kind='TXT', **fields):
    return {'Name':name,'Type':kind,'ResourceRecords':[{'Value':SECRET}],**fields}


def record_req(zone=ZONE):
    return req(*RECORDS, region=None, parameters={'hosted_zone_id':zone})


def test_route53_exact_zone_and_composite_cursor_metadata_only():
    t = Transport(ZONE_READ,
        {'ResourceRecordSets':[record(SetIdentifier='first')], 'IsTruncated':True,
         'NextRecordName':'mail.example.invalid.','NextRecordType':'TXT','NextRecordIdentifier':'next'},
        {'ResourceRecordSets':[record(SetIdentifier='next')], 'IsTruncated':True,
         'NextRecordName':'www.example.invalid.','NextRecordType':'A'},
        {'ResourceRecordSets':[record('www.example.invalid.', 'A')],'IsTruncated':False})
    result = execute(record_req(), t)
    assert result.pages == 3 and len(result.records)==3
    assert result.selection == (('hosted_zone_id',ZONE),)
    assert t.calls[1][-1] == {'Id':ZONE}
    assert t.calls[2][-1] == {'HostedZoneId':ZONE}
    assert t.calls[3][-1] == {'HostedZoneId':ZONE,'StartRecordName':'mail.example.invalid.',
                             'StartRecordType':'TXT','StartRecordIdentifier':'next'}
    assert t.calls[4][-1] == {'HostedZoneId':ZONE,'StartRecordName':'www.example.invalid.','StartRecordType':'A'}
    assert len({r['id'] for r in result.records}) == 3
    assert SECRET not in repr(result) and 'first' not in repr(result)


def test_route53_wrong_or_unapproved_zone_stops_before_record_read():
    for request, zones, operations in (
        (record_req('ZFOREIGN'), frozenset({ZONE}), OPS),
        (record_req(), frozenset(), OPS),
        (record_req(), frozenset({ZONE}), frozenset({RECORDS})),
    ):
        t = Transport()
        with pytest.raises(AwsInventoryError):
            execute(request,t,zones=zones,operations=operations)
        assert t.calls == []
    t = Transport({'HostedZone':{'Id':'/hostedzone/ZFOREIGN','Name':'example.invalid.'}})
    with pytest.raises(AwsInventoryError):
        execute(record_req(),t)
    assert len(t.calls)==2


@pytest.mark.parametrize('pages', [
    [{'ResourceRecordSets':[record('other.invalid.')],'IsTruncated':False}],
    [{'ResourceRecordSets':[],'IsTruncated':True,'NextRecordName':'other.invalid.','NextRecordType':'A'}],
    [{'ResourceRecordSets':[],'IsTruncated':True,'NextRecordName':'www.example.invalid.'}],
    [{'ResourceRecordSets':[],'IsTruncated':False,'NextRecordType':'A'}],
    [{'ResourceRecordSets':[],'IsTruncated':None}],
    [{'ResourceRecordSets':[record(),record()],'IsTruncated':False}],
    [{'ResourceRecordSets':[],'IsTruncated':True,'NextRecordName':'www.example.invalid.','NextRecordType':'A'}]*2,
])
def test_route53_malformed_scope_cursor_and_duplicates_fail_closed(pages):
    with pytest.raises(AwsInventoryError):
        execute(record_req(), Transport(ZONE_READ,*pages))


def test_route53_zero_is_explicit_exact_zone_and_no_record_mutation():
    result = execute(record_req(), Transport(ZONE_READ,{'ResourceRecordSets':[],'IsTruncated':False}))
    assert result.records == () and result.selection == (('hosted_zone_id',ZONE),)
    t = Transport()
    with pytest.raises(AwsInventoryError):
        execute(req(AwsService.ROUTE53,'ChangeResourceRecordSets',None),t)
    assert not t.calls

def test_backup_job_recent_window_and_completion_health_distinction():
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start, end = now-timedelta(hours=2), now-timedelta(hours=1)
    def date(v):
        return v.strftime('%Y-%m-%dT%H:%M:%SZ')
    op = (AwsService.BACKUP, 'ListBackupJobs')
    request = req(*op, parameters={'created_after':date(start),'created_before':date(end)})
    base = {'AccountId':ACCOUNT, 'CreationDate':start+timedelta(minutes=5),
            'BackupVaultName':'Vault1', 'BackupVaultArn':vault()['BackupVaultArn'],
            'State':'COMPLETED', 'StatusMessage':SECRET}
    rows = [{**base,'BackupJobId':'job-1','MessageCategory':'SUCCESS'},
            {**base,'BackupJobId':'job-2','MessageCategory':'AccessDenied'},
            {**base,'BackupJobId':'job-3'}]
    t = Transport({'BackupJobs':rows[:2], 'NextToken':'next'}, {'BackupJobs':rows[2:]})
    result=execute(request,t,operations=frozenset({op}))
    assert t.calls[1][-1] == {'ByAccountId':ACCOUNT,'ByCreatedAfter':start,'ByCreatedBefore':end}
    assert [r['completed_status'] for r in result.records] == ['success','completed_with_issues','unknown']
    assert SECRET not in repr(result)
    assert 'AccessDenied' not in repr(result)
    for changes in ({'AccountId':OTHER},{'CreationDate':end},{'CreationDate':start},
                    {'BackupVaultArn':vault(owner=OTHER)['BackupVaultArn']},
                    {'CreationDate':start.replace(tzinfo=None)}):
        with pytest.raises(AwsInventoryError):
            execute(request,Transport({'BackupJobs':[{**rows[0],**changes}]}),operations=frozenset({op}))
    for bad in ({'created_after':date(now-timedelta(days=30)), 'created_before':date(end)},
                {'created_after':'2027-02-30T00:00:00Z','created_before':date(end)},
                {'created_after':date(start),'created_before':date(now+timedelta(days=1))}):
        t = Transport()
        with pytest.raises(AwsInventoryError):
            execute(replace(request,parameters=bad),t,operations=frozenset({op}))
        assert t.calls == []
