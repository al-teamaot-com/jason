path "secret/data/connectors/aws/production/read-only" {
  capabilities = ["read"]
}

path "auth/token/revoke-self" {
  capabilities = ["update"]
}
