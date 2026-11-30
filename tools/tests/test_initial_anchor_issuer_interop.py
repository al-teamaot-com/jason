"""Actual UID1000 issuer envelope -> retained Root transaction/recovery.

The public authenticated MCP SDK surface has its own isolated tests. This case
joins the actual existing queue issuer and Root consumer without importing the
SDK or substituting a hand-built signature/receipt. Native process/provider
ports remain the existing private initial_host fixture.
"""
from datetime import datetime, timedelta
import base64
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

from cryptography.hazmat.primitives import serialization
import pytest

from tools import owner_objective_current_install as install
from tools import owner_objective_current_install_plan as p
from test_owner_objective_initial_anchor_host import initial_host  # noqa: F401


ISSUER = r"""import base64,json,os,stat,sys
from datetime import datetime,timezone
from pathlib import Path
value=json.load(sys.stdin)
root=Path(value['fixture_root']);repo=Path(value['source_root'])
sys.path[:0]=[str(repo/'implementation'),str(repo/'implementation/mcp_service/src')]
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from kernel import owner_authorization_policy as owner
from jason_mcp import initial_anchor_release_approval as issuer
from jason_mcp.release_approval_request import queue_release_approval_request
assert os.geteuid()==os.getegid()==1000 and os.getgroups()==[]
issuer.OFFER=Path(value['offer']);issuer.OWNER_POLICY=Path(value['owner_policy'])
owner.POLICY_PATH=issuer.OWNER_POLICY
issuer.PROOFS=Path(value['spool'])
# Match the existing host fixture's custody boundary at its private Root tree.
# Do not alter world /tmp permissions or loosen any production reader. File
# ownership, mode, no-follow, link count and stable descriptor reads remain real.
def parents(path):
 assert root in path.parents
 for parent in path.parents:
  if parent==root.parent:break
  meta=parent.lstat()
  assert stat.S_ISDIR(meta.st_mode) and meta.st_uid==meta.st_gid==0 and not meta.st_mode&0o022
read=issuer._read_file
def private_read(path,**kwargs):
 if kwargs['root_parents']:parents(path)
 return read(path,**dict(kwargs,root_parents=False))
issuer._read_file=private_read
def read_policy(path=None):
 assert path is None or Path(path)==issuer.OWNER_POLICY
 raw=private_read(issuer.OWNER_POLICY,uid=0,mode=0o444,maximum=4096,root_parents=True)
 return owner.validate_policy(issuer._document(raw))
owner.read_policy=read_policy
def spool():
 meta=issuer.PROOFS.lstat()
 assert stat.S_ISDIR(meta.st_mode) and meta.st_uid==meta.st_gid==1000 and stat.S_IMODE(meta.st_mode)==0o700
 parents(issuer.PROOFS)
issuer._spool=spool
class Clock:
 @staticmethod
 def now(tz):return datetime.fromisoformat(value['now']).astimezone(tz)
issuer.datetime=Clock
review=issuer.review_initial_anchor_offer(action_id=issuer.ACTION,scope_schema_id=issuer.SCHEMA)
assert review['status']=='reviewed_not_approved' and review['read_only'] is True
policy=owner.read_policy()
key=Ed25519PrivateKey.from_private_bytes(base64.b64decode(value['private_key'],validate=True))
receipt=queue_release_approval_request(state_root=root/'unused-normal-release',
 approved_by=policy.owner_principal,organization_id=policy.organization,
 verified_token_claims={'tid':policy.tenant,'oid':policy.owner_oid},service_signer=key,
 **review['approval_arguments'])
print(json.dumps({'envelope':receipt,'offer':review['offer']},sort_keys=True))
"""


def test_actual_service_issuer_receipt_recovers_original_root_effect_after_expiry(
    initial_host, tmp_path, monkeypatch, request,
):
    case = initial_host
    private_root = tmp_path / "private-system"
    source_root = Path(__file__).resolve().parents[2]
    # The subprocess uses the existing service UID, with no supplementary
    # groups. Only disposable fixture ancestors become traversable; controls
    # and records keep their exact Root/service ownership and private modes.
    modes = []
    def restore_modes():
        for directory, mode in reversed(modes):
            if directory.exists(): directory.chmod(mode)
    request.addfinalizer(restore_modes)
    for directory in (private_root, *private_root.parents):
        if directory == Path("/tmp"):
            break
        info = directory.lstat()
        assert info.st_uid == 0 and stat.S_ISDIR(info.st_mode)
        modes.append((directory, stat.S_IMODE(info.st_mode)))
        directory.chmod(0o755)
    p.INITIAL_ANCHOR_APPROVALS.mkdir(parents=True, mode=0o700, exist_ok=True)
    p.INITIAL_ANCHOR_APPROVALS.chmod(0o700)
    os.chown(p.INITIAL_ANCHOR_APPROVALS, 1000, 1000)
    payload = dict(fixture_root=str(private_root), source_root=str(source_root),
        offer=str(p.INITIAL_ANCHOR_OFFER), owner_policy=str(p.OWNER_POLICY),
        spool=str(p.INITIAL_ANCHOR_APPROVALS), now=case.now[0].isoformat(),
        private_key=base64.b64encode(case.private_key.private_bytes(
            serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
            serialization.NoEncryption())).decode())
    emitted = subprocess.run([sys.executable, "-I", "-B", "-c", ISSUER],
        input=json.dumps(payload), text=True, capture_output=True, timeout=30,
        user=1000, group=1000, extra_groups=(), cwd="/",
        env={"PATH":"/usr/local/bin:/usr/bin:/bin","LANG":"C.UTF-8"})
    assert emitted.returncode == 0, emitted.stderr
    result = json.loads(emitted.stdout)
    assert result["offer"] == p.initial_anchor_offer(case.plan)
    envelope = result["envelope"]
    signed = p.validate_initial_anchor_receipt(case.plan, envelope)
    approval_id = signed["payload"]["approval_id"]
    path = p.initial_anchor_receipt_path(case.plan.digest, approval_id)
    original_receipt = path.read_bytes()
    meta = path.stat()
    assert meta.st_uid == meta.st_gid == 1000 and meta.st_nlink == 1
    assert stat.S_IMODE(meta.st_mode) == 0o600 and json.loads(original_receipt) == envelope
    assert not (private_root / "unused-normal-release").exists()

    original_write = install.write_root
    result_path = case.host._path(case.plan, "result")
    interrupted = []
    def lose_result(path, before, after, mode):
        if path == result_path and not interrupted:
            interrupted.append(True)
            raise OSError("lost terminal result before publication")
        return original_write(path, before, after, mode)
    monkeypatch.setattr(install, "write_root", lose_result)
    with pytest.raises(OSError, match="lost terminal result"):
        case.host.apply_initial(case.plan, approval_id)
    assert interrupted
    with case.host.lock():
        assert case.host.ready(case.plan)
    assert not p.INITIAL_ANCHOR_OFFER.exists() and not result_path.exists()
    consumed_path = case.host._consumed(approval_id)
    consumed_bytes = consumed_path.read_bytes()
    assert json.loads(consumed_bytes)["issuer_receipt"] == envelope
    files = {file.path:file.path.read_bytes() for file in case.plan.files}
    restarts = [effect for effect in case.effects if effect[0] in ("start", "stop")]
    assert restarts

    def no_source_replay(path, before, after, mode):
        assert path not in files, "recovery replayed an original installation effect"
        return original_write(path, before, after, mode)
    monkeypatch.setattr(install, "write_root", no_source_replay)
    case.now[0] = datetime.fromisoformat(signed["payload"]["expires_at"]) + timedelta(seconds=1)
    recovered = install.InitialAnchorHost(p, case.plan.source_sha, case.plan.reviewed_sha)
    assert recovered.recover_initial(approval_id) == "initial_anchor_admission_verified"
    assert {name:name.read_bytes() for name in files} == files
    assert [effect for effect in case.effects if effect[0] in ("start", "stop")] == restarts
    assert consumed_path.read_bytes() == consumed_bytes and path.read_bytes() == original_receipt
    assert case.disk.saved["phase"] == "resumed" and case.units[p.UNITS[1]] == "active"
    assert json.loads(result_path.read_bytes())["reference"]["approval_id"] == approval_id
