{{- define "sandbox.name" -}}
sandbox-api
{{- end -}}

{{- define "sandbox.labels" -}}
app.kubernetes.io/name: {{ include "sandbox.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}
