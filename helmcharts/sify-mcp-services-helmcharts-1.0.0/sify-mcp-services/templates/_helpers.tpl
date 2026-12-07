{{/*
ROOT_PATH env var for uvicorn (must match external gateway path prefix).
Used by deployment.yaml only.
*/}}
{{- define "sify-mcp-services.rootPath" -}}
{{- if .Values.server.root_path -}}
{{- trimSuffix "/" .Values.server.root_path -}}
{{- else if .Values.routing.pathPrefix -}}
{{- trimSuffix "/" .Values.routing.pathPrefix -}}
{{- else -}}
/{{ .Release.Namespace }}/{{ .Values.routing.servicePath | default .Values.name }}
{{- end -}}
{{- end -}}
