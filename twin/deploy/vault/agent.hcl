# The twin's Vault Agent (HashiCorp's own `vault agent`, image hashicorp/vault, started by run_control_room.sh as the container
# twin-vault-agent). It logs in with the twin's AppRole (twin-app), keeps its token renewed, reads every secret the twin-app policy grants
# and writes each one, as Vault returns it, under /vault/secrets (twin/.runtime/vault/secrets on this machine). It reads Vault again every
# 30 s, so a rotated key or broker password reaches the twin by itself; the rotator can also call the twin's trigger endpoint
# ([vault] trigger_port), which restarts this agent so it reads at once. The twin (src/tools/vault/twin_vault.py) watches the files.
#
# VAULT_ADDR (and VAULT_CACERT, when Vault's TLS authority is private) come from the environment, as for the Guardian's agent.
# The AppRole's role_id and secret_id are files in twin/keys/vault (never committed), mounted read-only at /vault/auth.

pid_file = "/vault/run/agent.pid"

vault {
  retry {
    num_retries = 5
  }
}

auto_auth {
  method "approle" {
    config = {
      role_id_file_path                   = "/vault/auth/twin-app.role_id"
      secret_id_file_path                 = "/vault/auth/twin-app.secret_id"
      remove_secret_id_file_after_reading = false
    }
  }

  sink "file" {
    config = {
      path = "/vault/run/token"
      mode = 0600
    }
  }
}

template_config {
  static_secret_render_interval = "30s"
  exit_on_retry_failure         = false
}

template {
  destination      = "/vault/secrets/comm/twin/guardian/private.json"
  perms            = "0600"
  create_dest_dirs = true
  contents         = <<EOH
{{- with secret "secret/data/comm/twin/guardian/private" -}}
{{ .Data | toJSON }}
{{- end -}}
EOH
}

template {
  destination      = "/vault/secrets/comm/twin/brain/private.json"
  perms            = "0600"
  create_dest_dirs = true
  contents         = <<EOH
{{- with secret "secret/data/comm/twin/brain/private" -}}
{{ .Data | toJSON }}
{{- end -}}
EOH
}

template {
  destination      = "/vault/secrets/comm/guardian/twin/public.json"
  perms            = "0600"
  create_dest_dirs = true
  contents         = <<EOH
{{- with secret "secret/data/comm/guardian/twin/public" -}}
{{ .Data | toJSON }}
{{- end -}}
EOH
}

template {
  destination      = "/vault/secrets/comm/brain/twin/public.json"
  perms            = "0600"
  create_dest_dirs = true
  contents         = <<EOH
{{- with secret "secret/data/comm/brain/twin/public" -}}
{{ .Data | toJSON }}
{{- end -}}
EOH
}

template {
  destination      = "/vault/secrets/broker/kafka/twin.json"
  perms            = "0600"
  create_dest_dirs = true
  contents         = <<EOH
{{- with secret "secret/data/broker/kafka/twin" -}}
{{ .Data | toJSON }}
{{- end -}}
EOH
}

template {
  destination      = "/vault/secrets/broker/kafka/ca.json"
  perms            = "0600"
  create_dest_dirs = true
  contents         = <<EOH
{{- with secret "secret/data/broker/kafka/ca" -}}
{{ .Data | toJSON }}
{{- end -}}
EOH
}
