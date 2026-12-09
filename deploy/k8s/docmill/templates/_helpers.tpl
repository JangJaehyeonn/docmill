{{- /*
공통 이름. 뒤에 붙는 접미사(-postgres-init 등)와 StatefulSet 이름 제한(52자)을 넘지 않도록 40자로 자른다.
*/ -}}
{{- define "docmill.fullname" -}}
{{- printf "%s-docmill" .Release.Name | trunc 40 | trimSuffix "-" -}}
{{- end -}}

{{- define "docmill.labels" -}}
app.kubernetes.io/instance: {{ .Release.Name | quote }}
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


{{- /* 내부 Ollama가 받아 둘 모델 (DOCMILL_EMBEDDER·DOCMILL_LLM 중 ollama: 로 시작하는 것) */ -}}
{{- define "docmill.ollamaModels" -}}
{{- $out := list -}}
{{- range (list .Values.models.embedder .Values.models.llm) -}}
{{- if hasPrefix "ollama:" . -}}{{- $out = append $out (trimPrefix "ollama:" .) -}}{{- end -}}
{{- end -}}
{{- join " " (uniq $out) -}}
{{- end -}}
