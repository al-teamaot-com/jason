# Separate Owner API credential, never the restricted datto_rmm.execution key.
# Installed only by existing signed governed credential enrollment, not by code.
path "secret/data/connectors/datto-rmm/production/owner-api" {
  capabilities = ["read"]
}

path "auth/token/revoke-self" {
  capabilities = ["update"]
}
