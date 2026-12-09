{{- define "docmill.fullname" -}}
{{- printf "%s-docmill" .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "docmill.labels" -}}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "docmill.tokenSecret" -}}
{{- if .Values.auth.existingSecret -}}{{ .Values.auth.existingSecret }}{{- else -}}{{ include "docmill.fullname" . }}{{- end -}}
{{- end -}}

{{- define "docmill.pgSecret" -}}
{{- if .Values.postgres.existingSecret -}}{{ .Values.postgres.existingSecret }}{{- else -}}{{ include "docmill.fullname" . }}-postgres{{- end -}}
{{- end -}}

{{- define "docmill.ollamaUrl" -}}
{{- if .Values.ollama.enabled -}}http://{{ include "docmill.fullname" . }}-ollama:11434{{- else -}}{{ .Values.ollama.externalUrl }}{{- end -}}
{{- end -}}
