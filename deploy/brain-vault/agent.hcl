# The Brain's Vault Agent: logs in as brain-app, writes every secret that role may read into /vault/secrets, and
# writes them again when the Guardian's rotator replaces them. Same layout as the Guardian's own agent.

auto_auth {
  method "approle" {
    config = {
      role_id_file_path                   = "/vault/auth/role_id"
      secret_id_file_path                 = "/vault/auth/secret_id"
      remove_secret_id_file_after_reading = false
    }
  }
}

template_config {
  static_secret_render_interval = "30s" # how soon a rotation is noticed
  exit_on_retry_failure         = false
}

# Our private keys. Senders keep using the old public key for a while after a rotation, so the previous version is written too.

template {
  destination = "/vault/secrets/comm/brain/guardian/private.pem"
  perms       = "0600"
  contents    = "{{ with secret \"secret/data/comm/brain/guardian/private\" }}{{ .Data.data.private_key }}{{ end }}"
}

template {
  destination = "/vault/secrets/comm/brain/guardian/private.prev.pem"
  perms       = "0600"
  contents    = <<EOH
{{- with secret "secret/metadata/comm/brain/guardian/private" -}}
{{- $ver := parseInt (printf "%v" .Data.current_version) -}}
{{- if gt $ver 1 -}}
{{- with secret (printf "secret/data/comm/brain/guardian/private?version=%d" ($ver | subtract 1)) -}}
{{ .Data.data.private_key }}
{{- end -}}
{{- end -}}
{{- end -}}
EOH
}

template {
  destination = "/vault/secrets/comm/brain/twin/private.pem"
  perms       = "0600"
  contents    = "{{ with secret \"secret/data/comm/brain/twin/private\" }}{{ .Data.data.private_key }}{{ end }}"
}

template {
  destination = "/vault/secrets/comm/brain/twin/private.prev.pem"
  perms       = "0600"
  contents    = <<EOH
{{- with secret "secret/metadata/comm/brain/twin/private" -}}
{{- $ver := parseInt (printf "%v" .Data.current_version) -}}
{{- if gt $ver 1 -}}
{{- with secret (printf "secret/data/comm/brain/twin/private?version=%d" ($ver | subtract 1)) -}}
{{ .Data.data.private_key }}
{{- end -}}
{{- end -}}
{{- end -}}
EOH
}

# The others' public keys for what we send them.

template {
  destination = "/vault/secrets/comm/guardian/brain/public.pem"
  perms       = "0644"
  contents    = "{{ with secret \"secret/data/comm/guardian/brain/public\" }}{{ .Data.data.public_key }}{{ end }}"
}

template {
  destination = "/vault/secrets/comm/twin/brain/public.pem"
  perms       = "0644"
  contents    = "{{ with secret \"secret/data/comm/twin/brain/public\" }}{{ .Data.data.public_key }}{{ end }}"
}

# Kafka.

template {
  destination = "/vault/secrets/broker/kafka/brain.password"
  perms       = "0600"
  contents    = "{{ with secret \"secret/data/broker/kafka/brain\" }}{{ .Data.data.password }}{{ end }}"
}

template {
  destination = "/vault/secrets/broker/kafka/ca.crt"
  perms       = "0644"
  contents    = "{{ with secret \"secret/data/broker/kafka/ca\" }}{{ .Data.data.ca_crt }}{{ end }}"
}

# The Guardian's verdict key: every verdict's signature is checked against it.

template {
  destination = "/vault/secrets/signing/guardian/public.pem"
  perms       = "0644"
  contents    = "{{ with secret \"secret/data/signing/guardian/public\" }}{{ .Data.data.public_key }}{{ end }}"
}
