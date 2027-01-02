"""Synthetic WAL-aware canonical telemetry and independent advisory checks."""
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import signal
import time
from types import SimpleNamespace

import pytest

from infrastructure.showcase import grafana_assurance_exporter as exporter
from infrastructure.showcase.grafana_telemetry_policy import PANEL_STATES, manifest_digest, telemetry_policy
from tools import grafana_assurance as assurance

NOW = 1798790400.0
POLICY = {"scan_max_age_seconds": 300, "report_max_age_seconds": 600,
          "query_budget_seconds": 25, "max_unique_queries": 256}
ROOT = Path(__file__).resolve().parents[3]


def stamp(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


@pytest.fixture
def ledger(tmp_path):
    path = tmp_path / "canonical.sqlite3"
    c = sqlite3.connect(path)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA wal_autocheckpoint=0")
    c.execute("CREATE TABLE autonomy_ticket_scan_cycle (cycle_id TEXT PRIMARY KEY,scanned_at TEXT,"
              + ",".join(k+" INTEGER" for k in exporter.SCAN_FIELDS)+")")
    c.execute("CREATE TABLE autonomy_ticket_worker_heartbeat (singleton_id INTEGER PRIMARY KEY,last_started_at TEXT,last_completed_at TEXT,state TEXT)")
    c.execute("CREATE TABLE autonomy_ticket_classification (ticket_id INTEGER PRIMARY KEY,state TEXT,reason_code TEXT,first_seen TEXT,last_seen TEXT,selected_count INTEGER)")
    c.commit()
    def put(*, success=NOW-120, finished=None, started=None, status="completed", evaluated=123, classification=True):
        finished = success if finished is None else finished
        started = success-10 if started is None else started
        counts = {key: 0 for key in exporter.SCAN_FIELDS}
        counts.update(pages_traversed=1, evaluated=evaluated, eligible=int(bool(evaluated)), provider_items=evaluated,
                      governance_blocked=max(0,evaluated-1))
        c.execute("DELETE FROM autonomy_ticket_scan_cycle")
        c.execute("INSERT INTO autonomy_ticket_scan_cycle VALUES ("+",".join("?" for _ in range(2+len(counts)))+")",
                  ("private-cycle", stamp(success), *counts.values()))
        c.execute("INSERT OR REPLACE INTO autonomy_ticket_worker_heartbeat VALUES (1,?,?,?)",
                  (stamp(started),stamp(finished),status))
        c.execute("DELETE FROM autonomy_ticket_classification")
        if evaluated and classification:
            c.executemany("INSERT INTO autonomy_ticket_classification VALUES (?,?,?,?,?,?)",
                         [(i+1,"eligible_now" if i==0 else "governance_blocked","PRIVATE_REASON",stamp(success-600),stamp(success),0)
                          for i in range(evaluated)])
        c.commit()
    put()
    yield path,c,put
    c.close()


def lines(monkeypatch, path, policy=POLICY):
    monkeypatch.setattr(exporter, "WORKER_DB", path)
    return "\n".join(exporter.canonical_metrics({"telemetry_policy":policy}, now=NOW))


def test_canonical_read_wal_and_fixed_aggregate(ledger, monkeypatch):
    path,c,_=ledger
    assert path.with_name(path.name+"-wal").stat().st_size>0
    before = c.total_changes
    out = lines(monkeypatch,path)
    assert 'jason_ticket_core_scan{metric="evaluated"} 123' in out
    assert 'jason_ticket_core_classification{state="eligible_now"} 1' in out
    assert 'jason_ticket_core_classification{state="governance_blocked"} 122' in out
    assert "jason_ticket_core_scan_source_available 1" in out and "jason_ticket_core_scan_fresh 1" in out
    assert "PRIVATE_REASON" not in out and "private-cycle" not in out and str(path) not in out
    assert c.total_changes == before


def test_completed_scan_zero_differs_from_missing(ledger, monkeypatch):
    path,c,put=ledger
    put(evaluated=0)
    out=lines(monkeypatch,path)
    assert 'jason_ticket_core_scan{metric="evaluated"} 0' in out
    assert "jason_ticket_core_classification_available 1" in out
    assert 'jason_ticket_core_classification{state="eligible_now"} 0' in out
    assert 'jason_ticket_core_classification{state="waiting_human_review"} 0' in out
    assert "jason_ticket_core_eligible_never_selected 0" in out
    assert "jason_ticket_core_oldest_eligible_age_seconds" not in out
    c.execute("DELETE FROM autonomy_ticket_scan_cycle");c.commit()
    out=lines(monkeypatch,path)
    assert "jason_ticket_core_scan_source_available 0" in out
    assert 'jason_ticket_core_scan{metric="evaluated"}' not in out


@pytest.mark.parametrize("status,started", [("failed",NOW-100),("running",NOW-5)])
def test_newer_attempt_failure_is_not_success_and_recovery(ledger, monkeypatch,status,started):
    path,_,put=ledger
    put(success=NOW-120,finished=NOW-10,started=started,status=status)
    out=lines(monkeypatch,path)
    assert f"jason_ticket_core_last_success_timestamp_seconds {NOW-120:.6f}" in out
    assert f"jason_ticket_core_last_finished_attempt_timestamp_seconds {NOW-10:.6f}" in out
    assert "jason_ticket_core_failure_since_success 1" in out
    assert "jason_ticket_core_scan_fresh 0" in out
    assert 'jason_ticket_core_scan{metric="evaluated"}' not in out
    put(success=NOW-2,started=NOW-6,evaluated=12)
    out=lines(monkeypatch,path)
    assert "jason_ticket_core_failure_since_success 0" in out
    assert 'jason_ticket_core_scan{metric="evaluated"} 12' in out


def test_running_with_previous_success_and_no_failed_attempt(ledger,monkeypatch):
    path,_,put=ledger
    put(status="running",started=NOW-5)
    assert 'jason_ticket_core_scan{metric="evaluated"} 123' in lines(monkeypatch,path)


@pytest.mark.parametrize("fault", ["future","backward","bad_state","bad_count","zero_pages","selected_over_eligible","eligible_over_evaluated","missing","invalid_policy","locked_error"])
def test_unverified_sources_never_invent_zero(ledger,monkeypatch,tmp_path,fault):
    path,c,_=ledger;policy=POLICY
    if fault=="future":c.execute("UPDATE autonomy_ticket_worker_heartbeat SET last_completed_at=?",(stamp(NOW+1),))
    elif fault=="backward":c.execute("UPDATE autonomy_ticket_worker_heartbeat SET last_completed_at=?",(stamp(NOW-121),))
    elif fault=="bad_state":c.execute("UPDATE autonomy_ticket_worker_heartbeat SET state='bad'")
    elif fault=="bad_count":c.execute("UPDATE autonomy_ticket_scan_cycle SET evaluated=-1")
    elif fault=="zero_pages":c.execute("UPDATE autonomy_ticket_scan_cycle SET pages_traversed=0")
    elif fault=="selected_over_eligible":c.execute("UPDATE autonomy_ticket_scan_cycle SET selected=2")
    elif fault=="eligible_over_evaluated":c.execute("UPDATE autonomy_ticket_scan_cycle SET eligible=124")
    elif fault=="missing":path=tmp_path/"absent"
    elif fault=="invalid_policy":policy={**POLICY,"scan_max_age_seconds":301}
    else:
        def denied(*_,**__):raise sqlite3.OperationalError("synthetic denied")
        monkeypatch.setattr(exporter.sqlite3,"connect",denied)
    c.commit()
    out=lines(monkeypatch,path,policy)
    assert "jason_ticket_core_scan_source_available 0" in out
    assert 'jason_ticket_core_scan{metric="evaluated"}' not in out


def test_classification_between_separate_commits_withheld(ledger,monkeypatch):
    path,c,_=ledger
    c.execute("UPDATE autonomy_ticket_classification SET last_seen=?",(stamp(NOW-5),));c.commit()
    out=lines(monkeypatch,path)
    assert 'jason_ticket_core_scan{metric="evaluated"} 123' in out
    assert "jason_ticket_core_classification_available 0" in out
    assert 'jason_ticket_core_classification{state=' not in out


@pytest.mark.parametrize("fault",["missing_current_row","extra_current_row"])
def test_classification_exact_population_count_required(ledger,monkeypatch,fault):
    path,c,_=ledger
    if fault=="missing_current_row":
        c.execute("DELETE FROM autonomy_ticket_classification WHERE ticket_id=123")
    else:
        c.execute("INSERT INTO autonomy_ticket_classification SELECT 999,state,reason_code,first_seen,last_seen,selected_count FROM autonomy_ticket_classification WHERE ticket_id=1")
    c.commit()
    out=lines(monkeypatch,path)
    assert 'jason_ticket_core_scan{metric="evaluated"} 123' in out
    assert "jason_ticket_core_classification_available 0" in out
    assert 'jason_ticket_core_classification{state=' not in out
    assert "jason_ticket_core_eligible_never_selected " not in out
    assert "jason_ticket_core_oldest_eligible_age_seconds " not in out


def test_classification_exact_snapshot_categories_and_predecision_eligibility(ledger,monkeypatch):
    path,c,_=ledger
    # Eligible-at-admission may advance to a final noneligible class; do
    # not force equality with eligible_now after the worker advances it.
    c.execute("UPDATE autonomy_ticket_classification SET state='waiting_device_access' WHERE ticket_id=1")
    c.execute("UPDATE autonomy_ticket_scan_cycle SET selected=1,waiting_device=1")
    c.commit()
    out=lines(monkeypatch,path)
    assert "jason_ticket_core_classification_available 1" in out
    assert 'jason_ticket_core_scan{metric="eligible"} 1' in out
    assert 'jason_ticket_core_classification{state="eligible_now"} 0' in out
    # Opposite category discrepancy is not a complete current snapshot.
    c.execute("UPDATE autonomy_ticket_scan_cycle SET waiting_device=0")
    c.commit()
    assert "jason_ticket_core_classification_available 0" in lines(monkeypatch,path)


def test_actual_human_review_state_and_age_since_first_seen(ledger,monkeypatch):
    path,c,_=ledger
    c.execute("UPDATE autonomy_ticket_classification SET state='waiting_human_review' WHERE ticket_id=2")
    c.execute("UPDATE autonomy_ticket_scan_cycle SET governance_blocked=121,human_review=1")
    c.commit()
    out=lines(monkeypatch,path)
    assert 'jason_ticket_core_classification{state="waiting_human_review"} 1' in out
    assert 'jason_ticket_core_classification{state="governance_blocked"} 121' in out
    assert 'jason_ticket_core_classification{state="other"} 0' in out
    assert "jason_ticket_core_oldest_eligible_age_seconds 720" in out
    assert "Age since first seen of the oldest currently eligible ticket" in out


def handler_text():
    h = object.__new__(exporter.Handler)
    h.path="/metrics";h.wfile=io.BytesIO()
    h.send_response=lambda n: None;h.send_header=lambda *a: None;h.end_headers=lambda: None
    h.do_GET()
    return h.wfile.getvalue().decode()


def test_actual_handler_reloads_config_without_restart(ledger, monkeypatch,tmp_path):
    path,_,_=ledger
    monkeypatch.setattr(exporter,"WORKER_DB",path)
    monkeypatch.setattr(exporter.time,"time",lambda:NOW)
    manifest=tmp_path/"root"/"config"/"observability"/"manifest.json"
    manifest.parent.mkdir(parents=True);monkeypatch.setattr(exporter,"MANIFEST",manifest)
    state=tmp_path/"state.json";state.write_text('{"status":"PASS","summary":{}}');monkeypatch.setattr(exporter,"STATE",state)
    for seconds,visible in ((300,True),(60,False),(301,False),(300,True)):
        manifest.write_text(json.dumps({"telemetry_policy":{**POLICY,"scan_max_age_seconds":seconds}}))
        out=handler_text()
        assert ('jason_ticket_core_scan{metric="evaluated"} 123' in out) is visible
        assert "jason_grafana_configuration_assurance 1" in out
        assert "jason_grafana_panel_coverage_available 0" in out


def make_dashboard(root,targets):
    path=root/"infrastructure/showcase/grafana/dashboards/test.json";path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"uid":"test","title":"Test","panels":[{"targets":targets}]}))
    entry={"uid":"test","title":"Test","path":str(path.relative_to(root)),"sha256":sha256(path.read_bytes()).hexdigest()}
    return {"dashboards":[entry],"telemetry_policy":POLICY}


def test_advisory_outcomes_and_no_private_labels(tmp_path,monkeypatch):
    ds={"uid":"jason-prometheus","type":"prometheus"}
    targets=[{"expr":expr,"datasource":ds} for expr in ["good","good","empty","bad","nan","vector(0)","$variable","bad or vector(0)"]]
    targets += [{"expr":"not sent","datasource":{"uid":"other","type":"prometheus"}},
                {"datasource":{"uid":"infinity","type":"yesoreyeram-infinity-datasource"}}]
    manifest=make_dashboard(tmp_path,targets)
    from urllib.parse import urlsplit,parse_qs
    calls=[]
    def query(url,*,timeout,max_bytes):
        expr=parse_qs(urlsplit(url).query)["query"][0];calls.append(expr)
        assert 0<timeout<=2 and max_bytes==4*1024*1024
        if expr=="bad":raise RuntimeError("private error")
        value="NaN" if expr=="nan" else "1"
        rows=[] if expr=="empty" else [{"metric":{"user":"PRIVATE_LABEL"},"value":[NOW,value]}]
        return {"status":"success","data":{"resultType":"vector","result":rows}}
    monkeypatch.setattr(assurance,"_http_json",query)
    report=assurance.panel_coverage(tmp_path,manifest,"http://127.0.0.1:9090",
                                    {"jason-prometheus":"prometheus","infinity":"yesoreyeram-infinity-datasource"},
                                    source_revision="a"*40)
    assert calls==["good","empty","bad","nan"]
    assert report["dashboards"]["test"]=={"data":2,"empty":1,"nonfinite":1,"error":1,"constant":1,
        "not_checked":2,"non_prometheus":1,"datasource_missing":1,"invalid_source":0}
    assert "PRIVATE_LABEL" not in json.dumps(report) and "private error" not in json.dumps(report)
    now=datetime.fromisoformat(report["checked_at"]).timestamp()
    output=exporter.coverage_metrics({"panel_coverage":report,"source_revision":"a"*40},manifest,now=now)
    assert "jason_grafana_panel_coverage_available 1" in output
    assert 'jason_grafana_panel_targets{dashboard="test",outcome="data"} 2' in output
    assert "jason_grafana_panel_coverage_available 0" in exporter.coverage_metrics(
        {"panel_coverage":report,"source_revision":"a"*40},manifest,now=now+601)
    assert "jason_grafana_panel_coverage_available 0" in exporter.coverage_metrics(
        {"panel_coverage":report,"source_revision":"a"*40},manifest,now=now,expected_revision="b"*40)
    # Individual bounded outcome counts are insufficient: the entire
    # dashboard target population must remain within the checker bound.
    report["dashboards"]["test"]["data"]=1024
    invalid=exporter.coverage_metrics({"panel_coverage":report,"source_revision":"a"*40},manifest,now=now)
    assert "jason_grafana_panel_coverage_available 0" in invalid
    assert not any('jason_grafana_panel_targets{' in row for row in invalid)


def test_advisory_inventory_unknown_is_not_missing(tmp_path,monkeypatch):
    m=make_dashboard(tmp_path,[{"expr":"query","datasource":{"uid":"jason-prometheus","type":"prometheus"}}])
    monkeypatch.setattr(assurance,"_http_json",lambda *_a,**_k:pytest.fail("unexpected query"))
    row=assurance.panel_coverage(tmp_path,m,"http://127.0.0.1:9090",None,source_revision="a"*40)["dashboards"]["test"]
    assert row["not_checked"]==1 and row["datasource_missing"]==0


def test_advisory_limit_and_config_assurance_independent(tmp_path,monkeypatch):
    ds={"uid":"jason-prometheus","type":"prometheus"}
    m=make_dashboard(tmp_path,[{"expr":f"query{i}","datasource":ds} for i in range(40)])
    m["telemetry_policy"]={**POLICY,"max_unique_queries":32}
    monkeypatch.setattr(assurance,"_http_json",lambda *_a,**_k:{"status":"success","data":{"resultType":"vector","result":[]}})
    row=assurance.panel_coverage(tmp_path,m,"http://127.0.0.1:9090",{"jason-prometheus":"prometheus"},source_revision="a"*40)["dashboards"]["test"]
    assert row["empty"]==32 and row["not_checked"]==8
    manifest=tmp_path/"manifest.json";manifest.write_text(json.dumps(m));out=tmp_path/"report.json"
    monkeypatch.setattr(assurance,"file_checks",lambda *_a:[])
    monkeypatch.setattr(assurance,"mount_check",lambda *_a:assurance.Check("mount",assurance.PASS,"ok"))
    monkeypatch.setattr(assurance,"grafana_checks",lambda *_a,**_k:[])
    monkeypatch.setattr(assurance,"metric_checks",lambda *_a:[])
    def advise(*_a,**_k):
        assert json.loads(out.read_text())["status"]=="PASS"
        raise TimeoutError("synthetic advisory failure")
    monkeypatch.setattr(assurance,"panel_coverage",advise)
    assert assurance.run(SimpleNamespace(release_root=tmp_path,manifest=manifest,output=out,
                                         grafana_url="unused",prometheus_url="unused"))==0
    doc=json.loads(out.read_text());assert doc["status"]=="PASS" and "panel_coverage" not in doc


def test_real_alarm_escapes_slow_advisory_http_and_preserves_protected_report(tmp_path,monkeypatch):
    ds={"uid":"jason-prometheus","type":"prometheus"}
    m=make_dashboard(tmp_path,[{"expr":"slow","datasource":ds},{"expr":"must-not-read","datasource":ds}])
    manifest=tmp_path/"manifest.json";manifest.write_text(json.dumps(m));out=tmp_path/"report.json"
    monkeypatch.setattr(assurance,"file_checks",lambda *_a:[])
    monkeypatch.setattr(assurance,"mount_check",lambda *_a:assurance.Check("mount",assurance.PASS,"ok"))
    def grafana(*_a,datasource_inventory,**_k):
        datasource_inventory["types"]={"jason-prometheus":"prometheus"}
        return []
    monkeypatch.setattr(assurance,"grafana_checks",grafana)
    monkeypatch.setattr(assurance,"metric_checks",lambda *_a:[])
    calls=[]
    def slow(*_a,**_k):
        calls.append(1)
        assert json.loads(out.read_text())["status"]=="PASS"
        time.sleep(1)
        pytest.fail("absolute deadline swallowed")
    monkeypatch.setattr(assurance,"_http_json",slow)
    real_deadline=assurance.advisory_deadline
    monkeypatch.setattr(assurance,"advisory_deadline",lambda _seconds:real_deadline(0.05))
    old_handler=signal.getsignal(signal.SIGALRM)
    started=time.monotonic()
    assert assurance.run(SimpleNamespace(release_root=tmp_path,manifest=manifest,output=out,
                                         grafana_url="unused",prometheus_url="unused"))==0
    assert time.monotonic()-started<0.75
    assert calls==[1]
    doc=json.loads(out.read_text());assert doc["status"]=="PASS" and "panel_coverage" not in doc
    assert signal.getsignal(signal.SIGALRM)==old_handler
    assert signal.getitimer(signal.ITIMER_REAL)==(0,0)


def test_manifest_regeneration_preserves_config_and_hashes(tmp_path):
    m=make_dashboard(tmp_path,[])
    path=tmp_path/"config/observability/grafana-dashboard-manifest.json";path.parent.mkdir(parents=True)
    path.write_text(json.dumps(m))
    dashboard=tmp_path/m["dashboards"][0]["path"]
    data=json.loads(dashboard.read_text());data["title"]="New title";dashboard.write_text(json.dumps(data))
    subprocess.run([sys.executable,"-B",str(ROOT/"tools/update_grafana_manifest.py"),"--repo-root",str(tmp_path)],check=True)
    updated=json.loads(path.read_text())
    assert telemetry_policy(updated)==POLICY and len(updated["required_metrics"])==8
    assert updated["dashboards"][0]["sha256"]==sha256(dashboard.read_bytes()).hexdigest()
    assert updated["dashboards"][0]["title"]=="New title"


def test_provisioned_dashboards_use_canonical_instant_queries_and_exact_manifest():
    manifest=json.loads((ROOT/"config/observability/grafana-dashboard-manifest.json").read_text())
    assert len(manifest["dashboards"])==21
    for entry in manifest["dashboards"]:
        path=ROOT/entry["path"];assert sha256(path.read_bytes()).hexdigest()==entry["sha256"]
        doc=json.loads(path.read_text())
        targets=list(assurance._panel_targets(doc.get("panels",[])))
        for target,ds in targets:
            expr=target.get("expr","")
            if "jason_ticket_core_" in expr:
                assert target["instant"] is True and target["range"] is False
                assert 'up{job="jason-grafana-assurance"}' in expr
                assert "timestamp(" in expr
            assert "jason_ticket_worker_scan" not in expr and "jason_ticket_worker_classification" not in expr
            assert not expr.startswith("vector(")
            if isinstance(ds,dict) and ds.get("type")=="prometheus":
                assert ds["uid"]=="jason-prometheus"
