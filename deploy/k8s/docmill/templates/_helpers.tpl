{{- /*
공통 이름. 뒤에 붙는 접미사(-postgres-init 등)와 StatefulSet 이름 제한(52자)을 넘지 않도록 40자로 자른다.
*/ -}}
{{- define "docmill.fullname" -}}
{{- $full := printf "%s-docmill" .Release.Name -}}
{{- if le (len $full) 40 -}}
{{- $full -}}
{{- else -}}
{{- /* 자르면 다른 릴리스와 겹칠 수 있으므로 전체 릴리스 이름의 짧은 해시를 붙인다 (31 + 1 + 8 = 40자) */ -}}
{{- printf "%s-%s" ($full | trunc 31 | trimSuffix "-") (sha256sum .Release.Name | trunc 8) -}}
{{- end -}}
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
{{- /* 임베더는 앱(get_embedder)과 같이 앞뒤 공백을 지우고, 비어 있으면 기본값 ollama:bge-m3를 쓴다 */ -}}
{{- $embedder := default "ollama:bge-m3" (trim (toString .Values.models.embedder)) -}}
{{- if and (hasPrefix "ollama:" $embedder) (ne $embedder "ollama:") -}}{{- $out = append $out (trimPrefix "ollama:" $embedder) -}}{{- end -}}
{{- /* LLM은 앱(llm._dispatch)과 같이 값 그대로 ollama:<모델>일 때만 */ -}}
{{- $llm := toString .Values.models.llm -}}
{{- if and (hasPrefix "ollama:" $llm) (ne $llm "ollama:") -}}{{- $out = append $out (trimPrefix "ollama:" $llm) -}}{{- end -}}
{{- join " " (uniq $out) -}}
{{- end -}}
