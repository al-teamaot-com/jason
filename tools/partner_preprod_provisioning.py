"""Compatibility exports for the existing isolated partner scope renderer."""
from tools.partner_preprod_native_launch import (
    CALLBACK, RUNTIME_ROOT, CONTAINER, NETWORK, POLICY_DIR, SECRET_ROOT,
    check, require, _origin, _uuid, prepare_scope, prepare_runtime_launch,
    prepare_executor_path_extension,
)
