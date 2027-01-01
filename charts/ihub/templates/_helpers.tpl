{{- define "ihub.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "ihub.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $name := default .Chart.Name .Values.nameOverride -}}
{{- if contains $name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
Name of one component's resources, e.g. <release>-ihub-server.
Usage: include "ihub.componentName" (list "server" .)
*/}}
{{- define "ihub.componentName" -}}
{{- printf "%s-%s" (include "ihub.fullname" (index . 1)) (index . 0) | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{/* Usage: include "ihub.labels" (list "server" .) */}}
{{- define "ihub.labels" -}}
{{- $context := index . 1 -}}
helm.sh/chart: {{ printf "%s-%s" $context.Chart.Name $context.Chart.Version | replace "+" "_" }}
app.kubernetes.io/managed-by: {{ $context.Release.Service }}
app.kubernetes.io/version: {{ $context.Chart.AppVersion | quote }}
{{ include "ihub.selectorLabels" . }}
{{- end -}}

{{/* Usage: include "ihub.selectorLabels" (list "server" .) */}}
{{- define "ihub.selectorLabels" -}}
{{- $context := index . 1 -}}
app.kubernetes.io/name: {{ include "ihub.name" $context }}
app.kubernetes.io/instance: {{ $context.Release.Name }}
app.kubernetes.io/component: {{ index . 0 }}
{{- end -}}

{{/* Usage: include "ihub.image" (list "ihub-server" .) */}}
{{- define "ihub.image" -}}
{{- $context := index . 1 -}}
{{- printf "%s/%s:%s" $context.Values.image.registry (index . 0) (default $context.Chart.AppVersion $context.Values.image.tag) -}}
{{- end -}}

{{/* Container security settings shared by the iHub images, which run as non-root users. */}}
{{- define "ihub.containerSecurityContext" -}}
allowPrivilegeEscalation: false
capabilities:
  drop: ["ALL"]
{{- end -}}

{{- define "ihub.serverUrl" -}}
http://{{ include "ihub.componentName" (list "server" .) }}:8000
{{- end -}}

{{- define "ihub.jupyterhubName" -}}
{{- include "ihub.componentName" (list "jupyterhub" .) -}}
{{- end -}}

{{- define "ihub.secureCookies" -}}
{{- hasPrefix "https://" .Values.publicUrl | ternary "true" "false" -}}
{{- end -}}

{{- define "ihub.oauthInternalRealmBaseUrl" -}}
{{- default .Values.auth.oauth.realmBaseUrl .Values.auth.oauth.internalRealmBaseUrl | trimSuffix "/" -}}
{{- end -}}

{{- define "ihub.postgresqlHost" -}}
{{- if .Values.postgresql.enabled -}}
{{- include "ihub.componentName" (list "postgresql" .) -}}
{{- else -}}
{{- .Values.postgresql.external.host -}}
{{- end -}}
{{- end -}}

{{- define "ihub.postgresqlPort" -}}
{{- if .Values.postgresql.enabled -}}5432{{- else -}}{{- .Values.postgresql.external.port -}}{{- end -}}
{{- end -}}

{{- define "ihub.redisHost" -}}
{{- if .Values.redis.enabled -}}
{{- include "ihub.componentName" (list "redis" .) -}}
{{- else -}}
{{- .Values.redis.external.host -}}
{{- end -}}
{{- end -}}

{{- define "ihub.redisPort" -}}
{{- if .Values.redis.enabled -}}6379{{- else -}}{{- .Values.redis.external.port -}}{{- end -}}
{{- end -}}

{{- define "ihub.projectStoreEndpointUrl" -}}
{{- if .Values.rustfs.enabled -}}
http://{{ include "ihub.componentName" (list "rustfs" .) }}:9000
{{- else -}}
{{- .Values.projectStore.endpointUrl -}}
{{- end -}}
{{- end -}}

{{/*
One environment variable from a credential block
{isSecret, hardcoded, secretName, secretKey}.
Usage: include "ihub.credentialEnv" (list "ENV_NAME" $credential)
*/}}
{{- define "ihub.credentialEnv" -}}
{{- $name := index . 0 -}}
{{- $credential := index . 1 -}}
- name: {{ $name }}
  {{- if $credential.isSecret }}
  valueFrom:
    secretKeyRef:
      name: {{ $credential.secretName | quote }}
      key: {{ $credential.secretKey | quote }}
  {{- else }}
  value: {{ default "" $credential.hardcoded | quote }}
  {{- end }}
{{- end -}}

{{/*
Fail unless a credential is hardcoded or fully references a Secret.
Usage: include "ihub.requireCredential" (list "values.path" $credential)
*/}}
{{- define "ihub.requireCredential" -}}
{{- $path := index . 0 -}}
{{- $credential := index . 1 -}}
{{- if $credential.isSecret -}}
{{- if or (not $credential.secretName) (not $credential.secretKey) -}}
{{- fail (printf "%s.isSecret=true requires %s.secretName and %s.secretKey" $path $path $path) -}}
{{- end -}}
{{- else if not (trim (default "" $credential.hardcoded)) -}}
{{- fail (printf "%s is required: set %s.hardcoded, or %s.isSecret=true with %s.secretName and %s.secretKey" $path $path $path $path $path) -}}
{{- end -}}
{{- end -}}

{{- define "ihub.validations" -}}
{{- if not (regexMatch "^https?://[^/]+$" .Values.publicUrl) -}}
{{- fail "publicUrl is required: scheme and host only, such as https://ihub.example.com" -}}
{{- end -}}
{{- if not (has .Values.auth.mode (list "oauth" "dev_bypass")) -}}
{{- fail "auth.mode must be oauth or dev_bypass" -}}
{{- end -}}
{{- if eq .Values.auth.mode "oauth" -}}
{{- if not (regexMatch "^https?://" .Values.auth.oauth.realmBaseUrl) -}}
{{- fail "auth.oauth.realmBaseUrl must be an absolute http(s) URL when auth.mode=oauth" -}}
{{- end -}}
{{- if not .Values.auth.oauth.clientId -}}
{{- fail "auth.oauth.clientId is required when auth.mode=oauth" -}}
{{- end -}}
{{- include "ihub.requireCredential" (list "auth.oauth.clientSecret" .Values.auth.oauth.clientSecret) -}}
{{- end -}}
{{- include "ihub.requireCredential" (list "auth.sessionSecret" .Values.auth.sessionSecret) -}}
{{- include "ihub.requireCredential" (list "jupyterhub.adminToken" .Values.jupyterhub.adminToken) -}}
{{- include "ihub.requireCredential" (list "postgresql.auth.password" .Values.postgresql.auth.password) -}}
{{- include "ihub.requireCredential" (list "projectStore.accessKey" .Values.projectStore.accessKey) -}}
{{- include "ihub.requireCredential" (list "projectStore.secretKey" .Values.projectStore.secretKey) -}}
{{- if and (not .Values.postgresql.enabled) (not .Values.postgresql.external.host) -}}
{{- fail "postgresql.external.host is required when postgresql.enabled=false" -}}
{{- end -}}
{{- if and (not .Values.redis.enabled) (not .Values.redis.external.host) -}}
{{- fail "redis.external.host is required when redis.enabled=false" -}}
{{- end -}}
{{- if and (not .Values.rustfs.enabled) (not .Values.projectStore.endpointUrl) -}}
{{- fail "projectStore.endpointUrl is required when rustfs.enabled=false" -}}
{{- end -}}
{{- if .Values.broker.enabled -}}
{{- if or (not .Values.broker.host) (not .Values.broker.username) -}}
{{- fail "broker.host and broker.username are required when broker.enabled=true" -}}
{{- end -}}
{{- include "ihub.requireCredential" (list "broker.password" .Values.broker.password) -}}
{{- end -}}
{{- if .Values.orchestrator.url -}}
{{- include "ihub.requireCredential" (list "orchestrator.apiKey" .Values.orchestrator.apiKey) -}}
{{- end -}}
{{- if and .Values.httpRoute.enabled (not .Values.httpRoute.parentRefs) -}}
{{- fail "httpRoute.parentRefs is required when httpRoute.enabled=true" -}}
{{- end -}}
{{- end -}}
