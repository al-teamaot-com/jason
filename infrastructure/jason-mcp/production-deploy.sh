#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
IMAGE="${JASON_MCP_PRODUCTION_IMAGE:-jason-mcp:production}"
REVISION="${JASON_SOURCE_REVISION_OVERRIDE:-}"
if [ "${JASON_QUICKBOOKS_READ_PROFILE+x}" = "x" ]; then
  QUICKBOOKS_READ_PROFILE="$JASON_QUICKBOOKS_READ_PROFILE"
else
  QUICKBOOKS_READ_PROFILE="$(
    docker inspect jason-mcp-pilot --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null |
      sed -n 's/^JASON_QUICKBOOKS_READ_PROFILE=//p' |
      tail -n 1
  )"
fi

# Source-declared v13 and last-known-good v10 are both exact-SHA reviewed.
# PM v10's non-mutating preflight does not inject profile variables; enforce
# immutable source and verify the current container's known-good profile
# independently instead of weakening the actual release activation contract.
PROFILE_PAIR="$(
  python3 - "$REPO_ROOT/config/autotask-entity-read-profile.json" <<'PY'
import json, sys
from pathlib import Path
p = Path(sys.argv[1])
if p.is_symlink() or not p.is_file():
    raise SystemExit("DENIED: immutable Autotask read/rollback profile absent")
o = json.loads(p.read_text(encoding="utf-8"))
allowed = {"itglue-autotask-entra-procurement-billing-reconciliation-catalog-v10",
           "itglue-autotask-entra-comprehensive-entity-read-catalog-v11",
           "itglue-autotask-entra-dynamic-schema-read-catalog-v13"}
if (not isinstance(o, dict)
        or set(o) != {"schema_version", "read_profile", "rollback_read_profile"}
        or o.get("schema_version") != "1.0"
        or o.get("read_profile") not in allowed
        or o.get("rollback_read_profile") not in allowed):
    raise SystemExit("DENIED: unapproved Autotask candidate/rollback profile pair")
print(o["read_profile"] + "|" + o["rollback_read_profile"])
PY
)" || exit 2
IFS='|' read -r SOURCE_READ_PROFILE DECLARED_ROLLBACK_PROFILE <<< "$PROFILE_PAIR"
# Optional PM overrides never supersede the exact source contract.
if [ -n "${JASON_PROVIDER_READ_ACTIVATION_PROFILE:-}" ] &&
   [ "$JASON_PROVIDER_READ_ACTIVATION_PROFILE" != "$SOURCE_READ_PROFILE" ]; then
  echo "DENIED: invoking candidate provider-read profile differs from reviewed source" >&2
  exit 2
fi
if [ -n "${JASON_PROVIDER_READ_ROLLBACK_PROFILE:-}" ] &&
   [ "$JASON_PROVIDER_READ_ROLLBACK_PROFILE" != "$DECLARED_ROLLBACK_PROFILE" ]; then
  echo "DENIED: invoking rollback provider-read profile differs from reviewed source" >&2
  exit 2
fi
case "$IMAGE" in
  jason-mcp:rollback-current)
    # Original v10 code/image may have no source declaration of its own.
    # On exact native rollback use the current candidate's reviewed LKG pair.
    AUTOTASK_READ_PROFILE="$DECLARED_ROLLBACK_PROFILE"
    ;;
  *)
    # During runtime->MCP transition only verify this service's previous
    # profile; the other service may legitimately be on the new revision.
    LIVE_READ_PROFILE="$(docker inspect jason-mcp-pilot --format '{{range .Config.Env}}{{println .}}{{end}}' |
      sed -n 's/^JASON_PROVIDER_READ_ACTIVATION_PROFILE=//p')"
    # Permit an existing exact source-bound profile to be upgraded in place,
    # while preserving the separately declared known-good rollback profile.
    # Unknown or unrelated profiles remain denied before any deployment.
    if [ "$LIVE_READ_PROFILE" != "$DECLARED_ROLLBACK_PROFILE" ] &&
       [ "$LIVE_READ_PROFILE" != "$SOURCE_READ_PROFILE" ]; then
      echo "DENIED: current service profile is neither approved source nor LKG" >&2
      exit 2
    fi
    AUTOTASK_READ_PROFILE="$SOURCE_READ_PROFILE"
    ;;
esac

# Source-bound staff note authority: source-only activation, no host fallback.
SOURCE_STAFF_NOTE_PROFILE="$(python3 - "$REPO_ROOT/config/aot-staff-internal-note-profile.json" <<'PY_STAFF'
import json,sys
from pathlib import Path
p=Path(sys.argv[1])
if p.is_symlink():
    raise SystemExit("DENIED: staff-note profile is a symlink")
if not p.exists():
    print("")  # Historical releases are default-off.
    raise SystemExit(0)
try:
    d=json.loads(p.read_text(encoding="utf-8"))
except (OSError,ValueError):
    raise SystemExit("DENIED: invalid staff-note profile declaration")
if (not isinstance(d,dict) or set(d)!={"schema_version","profile"}
        or d.get("schema_version")!="1.0"
        or d.get("profile") not in ("off","internal-note-v1")):
    raise SystemExit("DENIED: unreviewed staff-note profile declaration")
print("" if d["profile"]=="off" else "internal-note-v1")
PY_STAFF
)" || exit 2
if [ "$IMAGE" = "jason-mcp:rollback-current" ]; then
  # A rollback must not grant rights absent from the prior release.
  STAFF_NOTE_PROFILE=""
else
  STAFF_NOTE_PROFILE="$SOURCE_STAFF_NOTE_PROFILE"
  if [ "${JASON_AOT_STAFF_INTERNAL_NOTE_PROFILE:-}" != "$STAFF_NOTE_PROFILE" ]; then
    echo "DENIED: staff-note activation differs from immutable source" >&2
    exit 2
  fi
fi

if [ -z "$REVISION" ]; then
  REVISION="$(docker image inspect "$IMAGE" --format '{{index .Config.Labels "com.teamaot.jason.source_revision"}}' 2>/dev/null || true)"
fi
if [ -z "$REVISION" ]; then
  REVISION="$(docker image inspect "$IMAGE" --format '{{index .Config.Labels "org.opencontainers.image.revision"}}')"
fi

# The privileged-grant administrator is separately authenticated. This
# activation is bound to the reviewed source V4 release policy and is OFF for
# legacy candidates. An SSH/environment override cannot enable it.
SOURCE_ADMIN_APPROVER_PROFILE="$(python3 - "$REPO_ROOT" <<'PY_ADMIN_ROLE'
import sys
from pathlib import Path
repo = Path(sys.argv[1])
sys.path.insert(0, str(repo / "tools"))
from release_manager_host_runner import _validated_mobile_release_policy
policy = _validated_mobile_release_policy(
    repo / "config" / "mobile-release-approval-policy.json",
    source_v2_required=True,
)
from jason_owner_auth_profile import declared_jason_owner_profile
historical = "admin-separated-v1" if policy["mode"] == "admin_approver_separated" else ""
licensed = declared_jason_owner_profile(repo)
if licensed and historical:
    raise SystemExit("JASON_OWNER_SOURCE_PROFILE_CONFLICT")
print(licensed or historical)
PY_ADMIN_ROLE
)" || exit 2
if [ "$IMAGE" = "jason-mcp:rollback-current" ]; then
  ADMIN_APPROVER_PROFILE=""
else
  ADMIN_APPROVER_PROFILE="$SOURCE_ADMIN_APPROVER_PROFILE"
  if [ "${JASON_AOT_ADMIN_APPROVER_PROFILE:-}" != "$ADMIN_APPROVER_PROFILE" ]; then
    echo "DENIED: admin approval profile differs from reviewed exact source" >&2
    exit 2
  fi
fi

# The single AOT standing diagnostic-read exception is source controlled.
# Never accept an unreviewed host-only profile, and never carry it into rollback.
SOURCE_AOT_DIAGNOSTIC_READ_PROFILE="$(python3 "$REPO_ROOT/tools/aot_technician_diagnostic_read_profile.py" \
  --source "$REPO_ROOT/config/aot-technician-diagnostic-read-profile.json")" || exit 2
case "$IMAGE" in
  *:rollback-current) AOT_DIAGNOSTIC_READ_PROFILE="" ;;
  *)
    if [ -n "${JASON_AOT_TECHNICIAN_DIAGNOSTIC_READ_PROFILE:-}" ] &&
       [ "$JASON_AOT_TECHNICIAN_DIAGNOSTIC_READ_PROFILE" != "$SOURCE_AOT_DIAGNOSTIC_READ_PROFILE" ]; then
      echo "DENIED: unreviewed AOT diagnostic read profile override" >&2
      exit 2
    fi
    AOT_DIAGNOSTIC_READ_PROFILE="$SOURCE_AOT_DIAGNOSTIC_READ_PROFILE"
    ;;
esac

# Exact source-bound Microsoft group pilot; rollbacks always disable write access.
# AppRole credentials are independent, read-only, and mounted ONLY when active.
if [ "$IMAGE" = "jason-mcp:rollback-current" ]; then
  M365_GROUP_PROFILE=""
else
  M365_GROUP_PROFILE="$(python3 "$REPO_ROOT/tools/microsoft_group_admin_release_profile.py" \
    --source "$REPO_ROOT/config/microsoft_graph/group-admin-release.json")" || exit 2
  if [ -n "${JASON_M365_GROUP_ADMIN_PROFILE:-}" ] &&
     [ "$JASON_M365_GROUP_ADMIN_PROFILE" != "$M365_GROUP_PROFILE" ]; then
    echo "DENIED: Microsoft group activation differs from reviewed source" >&2
    exit 2
  fi
fi
M365_GROUP_BIND_ARGS=()
if [ -z "$M365_GROUP_PROFILE" ] && [ "$IMAGE" = "jason-mcp:rollback-current" ]; then
  M365_GROUP_BIND_ARGS=(--omit-microsoft-group-binds-on-rollback)
fi
if [ -n "$M365_GROUP_PROFILE" ]; then
  for group_role in read write; do
    host_base="/opt/jason/bootstrap/secrets/openbao/microsoft-graph-group-${group_role}-approle"
    mount_base="/run/jason-secrets/openbao/microsoft-group-${group_role}"
    for key_file in role-id secret-id; do
      host_file="$host_base/$key_file"
      if [ ! -f "$host_file" ] || [ -L "$host_file" ] ||
         [ "$(stat -c '%u:%g:%a' "$host_file")" != "0:1000:640" ]; then
        echo "DENIED: Microsoft group AppRole runtime projection unavailable or unsafe" >&2
        exit 2
      fi
    done
    M365_GROUP_BIND_ARGS+=(
      --add-readonly-bind "$host_base/role-id:$mount_base/role_id"
      --add-readonly-bind "$host_base/secret-id:$mount_base/secret_id"
    )
  done
fi

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
ROLLBACK="jason-mcp-pilot-rollback-$STAMP"
QBO_DEV_ROLE_HOST="${JASON_QUICKBOOKS_DEVELOPMENT_OPENBAO_ROLE_ID_HOST_PATH:-/var/lib/jason/runtime-secrets/openbao/quickbooks-development-oauth-client-approle/role-id}"
QBO_DEV_SECRET_HOST="${JASON_QUICKBOOKS_DEVELOPMENT_OPENBAO_SECRET_ID_HOST_PATH:-/var/lib/jason/runtime-secrets/openbao/quickbooks-development-oauth-client-approle/secret-id}"
QBO_PROD_ROLE_HOST="${JASON_QUICKBOOKS_PRODUCTION_OPENBAO_ROLE_ID_HOST_PATH:-/var/lib/jason/runtime-secrets/openbao/quickbooks-production-oauth-client-approle/role-id}"
QBO_PROD_SECRET_HOST="${JASON_QUICKBOOKS_PRODUCTION_OPENBAO_SECRET_ID_HOST_PATH:-/var/lib/jason/runtime-secrets/openbao/quickbooks-production-oauth-client-approle/secret-id}"
QBO_DEV_DB="/var/lib/jason/openclaw/quickbooks/oauth.sqlite3"
QBO_PROD_DB="/var/lib/jason/openclaw/quickbooks-production/oauth.sqlite3"

if [ "$QUICKBOOKS_READ_PROFILE" = "quickbooks-production-read-v1" ]; then
  if [ ! -f "$QBO_PROD_ROLE_HOST" ] || [ ! -f "$QBO_PROD_SECRET_HOST" ]; then
    echo "DENIED: QuickBooks production profile requires the production OpenBao AppRole projection." >&2
    exit 2
  fi
  QBO_ACTIVE_ROLE_CONTAINER="/run/jason-secrets/openbao/quickbooks-production/role_id"
  QBO_ACTIVE_SECRET_CONTAINER="/run/jason-secrets/openbao/quickbooks-production/secret_id"
  QBO_ACTIVE_DB="$QBO_PROD_DB"
else
  QBO_ACTIVE_ROLE_CONTAINER="/run/jason-secrets/openbao/quickbooks-development/role_id"
  QBO_ACTIVE_SECRET_CONTAINER="/run/jason-secrets/openbao/quickbooks-development/secret_id"
  QBO_ACTIVE_DB="$QBO_DEV_DB"
fi

QBO_PROD_ARGS=()
if [ -f "$QBO_PROD_ROLE_HOST" ] && [ -f "$QBO_PROD_SECRET_HOST" ]; then
  QBO_PROD_ARGS=(
    --set-env JASON_QUICKBOOKS_PRODUCTION_OPENBAO_ROLE_ID_PATH=/run/jason-secrets/openbao/quickbooks-production/role_id
    --set-env JASON_QUICKBOOKS_PRODUCTION_OPENBAO_SECRET_ID_PATH=/run/jason-secrets/openbao/quickbooks-production/secret_id
    --set-env JASON_QUICKBOOKS_PRODUCTION_OAUTH_DB="$QBO_PROD_DB"
    --add-readonly-bind "$QBO_PROD_ROLE_HOST:/run/jason-secrets/openbao/quickbooks-production/role_id"
    --add-readonly-bind "$QBO_PROD_SECRET_HOST:/run/jason-secrets/openbao/quickbooks-production/secret_id"
  )
fi

# The independently approved Owner signing secret is provisioned OUTSIDE
# Git and Docker builds. A missing or unsafe signer denies activation.
OWNER_SIGNER_HOST="/var/lib/jason/runtime-secrets/owner-release/private_key"
OWNER_SIGNER_CONTAINER="/run/jason-secrets/owner-release/private_key"
OWNER_SIGNER_ARGS=()
if [ "$IMAGE" = "jason-mcp:rollback-current" ]; then
  # A V2 rollback must not retain the new signing secret or live auth path.
  OWNER_SIGNER_ARGS=(
    --set-env "JASON_OWNER_RELEASE_ED25519_KEY_PATH="
    --omit-owner-release-signer-bind-on-rollback
  )
else
  if [ -L "$OWNER_SIGNER_HOST" ] || [ ! -f "$OWNER_SIGNER_HOST" ]; then
    echo "DENIED: Owner release signing key has not been provisioned" >&2
    exit 2
  fi
  OWNER_SIGNER_OWNER_MODE="$(stat -c '%u:%g:%a' "$OWNER_SIGNER_HOST")"
  if [ "$OWNER_SIGNER_OWNER_MODE" != "1000:1000:400" ] ||
     [ "$(stat -c '%s' "$OWNER_SIGNER_HOST")" != "32" ]; then
    echo "DENIED: Owner signing key mode, UID or exact Ed25519 length invalid" >&2
    exit 2
  fi
  # Source-key must match the separately root-owned policy's pinned
  # public key. This is a non-mutating proof before Docker replacement,
  # including during --preflight. Never print private bytes.
  OWNER_SIGNER_PUBLIC_POLICY="/etc/jason-owner-release/verified-owner-public-key.json"
  PYTHONPATH="$REPO_ROOT/implementation" python3 - "$OWNER_SIGNER_HOST" "$OWNER_SIGNER_PUBLIC_POLICY" <<'PY_OWNER_SIGNER'
import sys
from pathlib import Path
from kernel.signed_owner_release import (
    read_pinned_root_owner_public_key, read_service_owner_signing_key,
    public_key_sha256,
)
private = read_service_owner_signing_key(Path(sys.argv[1]))
trusted = read_pinned_root_owner_public_key(Path(sys.argv[2]))
if public_key_sha256(private.public_key()) != public_key_sha256(trusted):
    raise SystemExit("DENIED: Owner signer differs from root-approved public key")
print("MCP_OWNER_SIGNER_ROOT_TRUST_PRECHECK=PASS")
PY_OWNER_SIGNER
  OWNER_SIGNER_ARGS=(
    --set-env "JASON_OWNER_RELEASE_ED25519_KEY_PATH=$OWNER_SIGNER_CONTAINER"
    --add-readonly-bind "$OWNER_SIGNER_HOST:$OWNER_SIGNER_CONTAINER"
  )
fi

# Datto generic Owner API: source-only dormant by default. Never reuse
# the component-execution AppRole. An exact Root-governed release must install
# an approved independent Owner credential and deliberately select this profile.
# A rollback disables the profile and omits both owner-key mounts.
DRMM_OWNER_API_ARGS=()
DRMM_OWNER_API_PROFILE="${JASON_DATTO_OWNER_API_PROFILE:-}"
if [ "$IMAGE" = "jason-mcp:rollback-current" ]; then
  DRMM_OWNER_API_PROFILE=""
fi
if [ -n "$DRMM_OWNER_API_PROFILE" ] &&
   [ "$DRMM_OWNER_API_PROFILE" != "owner-openapi-v1" ]; then
  echo "DENIED: invalid DRMM Owner API activation profile" >&2
  exit 2
fi
if [ "$DRMM_OWNER_API_PROFILE" = "owner-openapi-v1" ]; then
  DRMM_OWNER_ROLE_HOST="${JASON_DATTO_OWNER_OPENBAO_ROLE_ID_HOST_PATH:-/opt/jason/bootstrap/secrets/openbao/datto-rmm-owner-approle/role-id}"
  DRMM_OWNER_SECRET_HOST="${JASON_DATTO_OWNER_OPENBAO_SECRET_ID_HOST_PATH:-/opt/jason/bootstrap/secrets/openbao/datto-rmm-owner-approle/secret-id}"
  python3 - "$DRMM_OWNER_ROLE_HOST" "$DRMM_OWNER_SECRET_HOST" <<'PY_DATTO_OWNER_PROJECTION'
import os,stat,sys
from pathlib import Path
for raw in sys.argv[1:]:
    p=Path(raw)
    if not p.is_absolute() or p.is_symlink():
        raise SystemExit("DENIED: Datto Owner AppRole projection path")
    info=p.stat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
        or stat.S_IMODE(info.st_mode) != 0o400 or info.st_uid != 1000
        or info.st_size < 1 or info.st_size > 4096):
        raise SystemExit("DENIED: Datto Owner AppRole projection custody")
PY_DATTO_OWNER_PROJECTION
  DRMM_OWNER_API_ARGS=(
    --add-readonly-bind "$DRMM_OWNER_ROLE_HOST:/run/jason-secrets/openbao/datto-rmm-owner/role_id"
    --add-readonly-bind "$DRMM_OWNER_SECRET_HOST:/run/jason-secrets/openbao/datto-rmm-owner/secret_id"
    --set-env "JASON_DATTO_OWNER_OPENBAO_ROLE_ID_PATH=/run/jason-secrets/openbao/datto-rmm-owner/role_id"
    --set-env "JASON_DATTO_OWNER_OPENBAO_SECRET_ID_PATH=/run/jason-secrets/openbao/datto-rmm-owner/secret_id"
  )
fi

# Only the dedicated public policy projection is mounted, never the
# private Owner-control directory. Retiring the global marker requires a
# subsequent exact native transaction that verifies this mount is present
# and read-only. An absent projection during legacy staging grants nothing.
NORMAL_RELEASE_POLICY_ARGS=()
NORMAL_RELEASE_POLICY_DIR=/etc/jason-owner-release/normal-release-policy
if [ -e "$NORMAL_RELEASE_POLICY_DIR" ] || [ -L "$NORMAL_RELEASE_POLICY_DIR" ]; then
  python3 - "$NORMAL_RELEASE_POLICY_DIR" <<'PY_NORMAL_POLICY'
import os, stat, sys
from pathlib import Path
p = Path(sys.argv[1])
for path in (p, *p.parents):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise SystemExit("DENIED: normal release policy directory custody invalid")
if stat.S_IMODE(p.lstat().st_mode) != 0o755 or p.lstat().st_gid != 0:
    raise SystemExit("DENIED: normal release policy projection mode invalid")
PY_NORMAL_POLICY
  NORMAL_RELEASE_POLICY_ARGS=(--add-readonly-bind "$NORMAL_RELEASE_POLICY_DIR:$NORMAL_RELEASE_POLICY_DIR")
fi

# PMv4 Owner shadow issuer is OFF until a reviewed exact source release
# explicitly enables its host projection. Read source only; never trust a
# free-form host environment variable for authority or an alternate mount.
PMV4_OWNER_MODE="$(python3 - "$REPO_ROOT/config/pmv4-owner-issuer-activation.json" <<'PY_PMV4_OWNER'
import json,sys
from pathlib import Path
p=Path(sys.argv[1])
if p.is_symlink() or not p.is_file():
    raise SystemExit("DENIED: PMv4 Owner activation source is missing")
try:
    doc=json.loads(p.read_text())
except (OSError,ValueError):
    raise SystemExit("DENIED: PMv4 Owner activation source invalid")
if (not isinstance(doc,dict)
        or set(doc)!={"schema_version","service","mode"}
        or doc["schema_version"]!="1.0"
        or doc["service"]!="jason-pmv4-shadow"
        or doc["mode"] not in ("off","on")):
    raise SystemExit("DENIED: PMv4 Owner activation source invalid")
print(doc["mode"])
PY_PMV4_OWNER
)" || exit 2
if [ "$IMAGE" = "jason-mcp:rollback-current" ]; then
  PMV4_OWNER_ARGS=(
    --set-env "JASON_PMV4_OWNER_ISSUER_ENABLED=false"
    --omit-pmv4-owner-projection-on-rollback
  )
elif [ "$PMV4_OWNER_MODE" = "on" ]; then
  PMV4_OWNER_ARGS=(
    --set-env "JASON_PMV4_OWNER_ISSUER_ENABLED=true"
    --pmv4-owner-projection
  )
else
  PMV4_OWNER_ARGS=(--set-env "JASON_PMV4_OWNER_ISSUER_ENABLED=false")
fi

# Stage A0 Owner issuer reuses the existing MCP authenticated bearer and
# signer mount. Its separate, reviewed source profile is OFF by default;
# a future exact Owner-approved MCP release must explicitly change it.
PMV4_STAGE_A0_MODE="$(python3 - "$REPO_ROOT/config/pmv4-stage-a0-issuer-activation.json" <<'PY_PMV4_A0'
import json,sys
from pathlib import Path
p=Path(sys.argv[1])
if p.is_symlink() or not p.is_file():
    raise SystemExit("DENIED: PMv4 Stage A0 issuer source profile missing")
try:
    doc=json.loads(p.read_text())
except (OSError,ValueError):
    raise SystemExit("DENIED: PMv4 Stage A0 issuer source profile invalid")
if (not isinstance(doc,dict)
        or set(doc)!={"schema_version","service","mode"}
        or doc["schema_version"]!="1.0"
        or doc["service"]!="pmv4-stage-a0-host-bootstrap"
        or doc["mode"] not in ("off","on")):
    raise SystemExit("DENIED: PMv4 Stage A0 issuer profile not exact")
print(doc["mode"])
PY_PMV4_A0
)" || exit 2
# Activation never bypasses existing signer checks; the established
# root-reconciler must be staged and separately approved first.
if [ "$IMAGE" = "jason-mcp:rollback-current" ]; then
  PMV4_STAGE_A0_ARGS=(--set-env "JASON_PMV4_STAGE_A0_ISSUER_ENABLED=false")
elif [ "$PMV4_STAGE_A0_MODE" = "on" ]; then
  if [ "${#OWNER_SIGNER_ARGS[@]}" -eq 0 ]; then
    echo "DENIED: Stage A0 has no trusted Owner signing mount" >&2
    exit 2
  fi
  PMV4_STAGE_A0_ARGS=(--set-env "JASON_PMV4_STAGE_A0_ISSUER_ENABLED=true")
else
  PMV4_STAGE_A0_ARGS=(--set-env "JASON_PMV4_STAGE_A0_ISSUER_ENABLED=false")
fi

# Stage E is independently gated and remains disabled in this source profile.
PMV4_STAGE_E_MODE="$(python3 - "$REPO_ROOT/config/pmv4-stage-e-issuer-activation.json" <<'PY_PMV4_E'
import json,sys
from pathlib import Path
p=Path(sys.argv[1])
if p.is_symlink() or not p.is_file():
    raise SystemExit("DENIED: PMv4 Stage E issuer profile missing")
try:
    doc=json.loads(p.read_text())
except (OSError,ValueError):
    raise SystemExit("DENIED: PMv4 Stage E issuer profile invalid")
if (not isinstance(doc,dict)
        or set(doc)!={"schema_version","service","mode"}
        or doc["schema_version"]!="1.0"
        or doc["service"]!="pmv4-stage-e-six-unit-cutover"
        or doc["mode"] not in ("off","on")):
    raise SystemExit("DENIED: PMv4 Stage E issuer profile not exact")
print(doc["mode"])
PY_PMV4_E
)" || exit 2
if [ "$IMAGE" = "jason-mcp:rollback-current" ]; then
  PMV4_STAGE_E_ARGS=(--set-env "JASON_PMV4_STAGE_E_ISSUER_ENABLED=false")
elif [ "$PMV4_STAGE_E_MODE" = "on" ]; then
  if [ "${#OWNER_SIGNER_ARGS[@]}" -eq 0 ]; then
    echo "DENIED: Stage E has no trusted Owner signing mount" >&2
    exit 2
  fi
  PMV4_STAGE_E_ARGS=(--set-env "JASON_PMV4_STAGE_E_ISSUER_ENABLED=true")
else
  PMV4_STAGE_E_ARGS=(--set-env "JASON_PMV4_STAGE_E_ISSUER_ENABLED=false")
fi

PREFLIGHT=false
for arg in "$@"; do
  if [ "$arg" = "--preflight" ]; then
    PREFLIGHT=true
  fi
done

python3 "$REPO_ROOT/tools/deploy_live_container.py"   --live jason-mcp-pilot   --image "$IMAGE"   --rollback "$ROLLBACK"   --source-revision "$REVISION"   --harden --enforce-no-paid-ai \
  --set-env JASON_QUICKBOOKS_DEVELOPMENT_OPENBAO_ROLE_ID_PATH=/run/jason-secrets/openbao/quickbooks-development/role_id \
  --set-env JASON_QUICKBOOKS_DEVELOPMENT_OPENBAO_SECRET_ID_PATH=/run/jason-secrets/openbao/quickbooks-development/secret_id \
  --set-env JASON_QUICKBOOKS_DEVELOPMENT_OAUTH_DB="$QBO_DEV_DB" \
  --set-env JASON_QUICKBOOKS_OPENBAO_ROLE_ID_PATH="$QBO_ACTIVE_ROLE_CONTAINER" \
  --set-env JASON_QUICKBOOKS_OPENBAO_SECRET_ID_PATH="$QBO_ACTIVE_SECRET_CONTAINER" \
  --set-env JASON_QUICKBOOKS_OAUTH_DB="$QBO_ACTIVE_DB" \
  --set-env "JASON_AOT_STAFF_INTERNAL_NOTE_PROFILE=$STAFF_NOTE_PROFILE" \
  --set-env "JASON_AOT_ADMIN_APPROVER_PROFILE=$ADMIN_APPROVER_PROFILE" \
  --set-env "JASON_PROVIDER_READ_ACTIVATION_PROFILE=$AUTOTASK_READ_PROFILE" \
  --set-env "JASON_M365_GROUP_ADMIN_PROFILE=$M365_GROUP_PROFILE" \
  --set-env "JASON_AOT_TECHNICIAN_DIAGNOSTIC_READ_PROFILE=$AOT_DIAGNOSTIC_READ_PROFILE" \
  --set-env "JASON_DATTO_OWNER_API_PROFILE=$DRMM_OWNER_API_PROFILE" \
  "${DRMM_OWNER_API_ARGS[@]}" \
  "${M365_GROUP_BIND_ARGS[@]}" \
  --set-env "JASON_QUICKBOOKS_READ_PROFILE=$QUICKBOOKS_READ_PROFILE" \
  --set-env "JASON_DATTO_LINUX_SHELL_WORKER_DEVICE_UID=${JASON_DATTO_LINUX_SHELL_WORKER_DEVICE_UID:-}" \
  --set-env "JASON_DATTO_JASON_ROOT_PROBE_DEVICE_UID=${JASON_DATTO_JASON_ROOT_PROBE_DEVICE_UID:-}" \
  --add-readonly-bind "$QBO_DEV_ROLE_HOST:/run/jason-secrets/openbao/quickbooks-development/role_id" \
  --add-readonly-bind "$QBO_DEV_SECRET_HOST:/run/jason-secrets/openbao/quickbooks-development/secret_id" \
  "${QBO_PROD_ARGS[@]}" \
  "${OWNER_SIGNER_ARGS[@]}" \
  "${NORMAL_RELEASE_POLICY_ARGS[@]}" \
  "${PMV4_OWNER_ARGS[@]}" \
  "${PMV4_STAGE_A0_ARGS[@]}" \
  "${PMV4_STAGE_E_ARGS[@]}" \
  --promote-image-tag jason-mcp:production \
  --rollback-image-tag jason-mcp:rollback-current \
  --health-url http://127.0.0.1:8000/healthz   "$@"

if [ "$PREFLIGHT" != "true" ]; then
  docker exec -i jason-mcp-pilot python -c 'import jason_mcp.server as s; x=s.jason_mcp_status(); assert x["status"]=="ok"; assert x["governed_execution"]=="central-orchestrator"; assert x["generic_execution_tool"] is True; assert x["direct_provider_access"] is False; print("MCP_GOVERNANCE_POSTCHECK=PASS")'
  if [ "$IMAGE" != "jason-mcp:rollback-current" ]; then
    # Verify the 0400 mount in the unprivileged MCP process without logging bytes.
    docker exec -i jason-mcp-pilot python -c 'import os,stat;from pathlib import Path;from kernel.signed_owner_release import read_service_owner_signing_key;p=Path(os.environ["JASON_OWNER_RELEASE_ED25519_KEY_PATH"]);s=p.lstat();assert not p.is_symlink() and stat.S_ISREG(s.st_mode) and stat.S_IMODE(s.st_mode)==0o400 and s.st_uid==os.geteuid()==1000;read_service_owner_signing_key(p);print("MCP_OWNER_RELEASE_SIGNER_MOUNT=PASS")'
  fi
fi
