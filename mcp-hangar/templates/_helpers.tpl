{{/*
Expand the name of the chart.
*/}}
{{- define "mcp-hangar.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Create a default fully qualified app name.
*/}}
{{- define "mcp-hangar.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{/*
Create chart name and version as used by the chart label.
*/}}
{{- define "mcp-hangar.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Common labels
*/}}
{{- define "mcp-hangar.labels" -}}
helm.sh/chart: {{ include "mcp-hangar.chart" . }}
{{ include "mcp-hangar.selectorLabels" . }}
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/*
Selector labels
*/}}
{{- define "mcp-hangar.selectorLabels" -}}
app.kubernetes.io/name: {{ include "mcp-hangar.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
Labels for the helm-test connection hook pod. Deliberately omit
app.kubernetes.io/name (part of mcp-hangar.selectorLabels) so this pod does
NOT match the app NetworkPolicy's podSelector and inherit its restrictive
egress rules; the test pod needs to reach the gateway Service unrestricted.
*/}}
{{- define "mcp-hangar.testLabels" -}}
helm.sh/chart: {{ include "mcp-hangar.chart" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/component: test-connection
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/*
Create the name of the service account to use
*/}}
{{- define "mcp-hangar.serviceAccountName" -}}
{{- if .Values.serviceAccount.create }}
{{- default (include "mcp-hangar.fullname" .) .Values.serviceAccount.name }}
{{- else }}
{{- default "default" .Values.serviceAccount.name }}
{{- end }}
{{- end }}

{{/*
networkPolicy.gatewayOnly promises that only a gateway's pods reach the service
port. Each shape below would render a policy that breaks that promise, or a
gateway that cannot be reached through it, so the render fails instead.
*/}}
{{- define "mcp-hangar.validateGatewayOnly" -}}
{{- $np := .Values.networkPolicy -}}
{{- if not $np.enabled -}}
  {{- fail "\n\nnetworkPolicy.gatewayOnly.enabled is true but networkPolicy.enabled is false.\n\nNo NetworkPolicy would be rendered, so every pod that can reach the Service\nwould reach Hangar. Set networkPolicy.enabled=true.\n" -}}
{{- end -}}
{{- if empty $np.gatewayOnly.podSelector -}}
  {{- fail "\n\nnetworkPolicy.gatewayOnly.podSelector is empty.\n\nAn empty selector matches every pod in the namespace. Set the labels of the\ngateway's pods, for a kube-agentic-networking Gateway:\n\n  podSelector:\n    gateway.networking.k8s.io/gateway-name: <gateway name>\n" -}}
{{- end -}}
{{- if $np.allowMonitoring -}}
  {{- fail "\n\nnetworkPolicy.gatewayOnly.enabled is true and networkPolicy.allowMonitoring is true.\n\nThe monitoring rule opens the service port, /mcp included, to the whole\nmonitoring namespace. Set networkPolicy.allowMonitoring=false. To scrape\nanyway, admit the scraper in networkPolicy.additionalIngress, knowing that it\nreaches /mcp too.\n" -}}
{{- end -}}
{{- $hosts := .Values.config.trustedHosts -}}
{{- range .Values.extraEnv -}}
  {{- if eq .name "MCP_TRUSTED_HOSTS" -}}{{- $hosts = list "extraEnv" -}}{{- end -}}
{{- end -}}
{{- if empty $hosts -}}
  {{- fail "\n\nnetworkPolicy.gatewayOnly.enabled is true and config.trustedHosts is empty.\n\nA gateway in front forwards the Host its client used, which is the gateway's\nown address, and Hangar answers 421 Invalid Host header to a host missing from\nMCP_TRUSTED_HOSTS. List the front gateway's host:port in config.trustedHosts.\n" -}}
{{- end -}}
{{- end -}}
