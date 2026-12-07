{{- define "maity-hub.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "maity-hub.fullname" -}}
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

{{- define "maity-hub.selectorLabels" -}}
app.kubernetes.io/name: {{ include "maity-hub.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{/*
Common labels. `app.kubernetes.io/version` is the image tag when one is set,
so it names what runs; with a digest it stays the chart's appVersion.
*/}}
{{- define "maity-hub.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{ include "maity-hub.selectorLabels" . }}
app.kubernetes.io/version: {{ default .Chart.AppVersion .Values.image.tag | trunc 63 | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{/*
The hub's own pods: the Deployment and the Service select on this, so the
migrate Job's and the test's pods, which share name and instance, are never
taken for the hub. A selector cannot change after the first install.
*/}}
{{- define "maity-hub.hubSelectorLabels" -}}
{{ include "maity-hub.selectorLabels" . }}
app.kubernetes.io/component: hub
{{- end -}}

{{- define "maity-hub.imagePullSecrets" -}}
{{- with .Values.imagePullSecrets }}
imagePullSecrets:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- end -}}

{{- define "maity-hub.serviceAccountName" -}}
{{- if .Values.serviceAccount.create -}}
{{- default (include "maity-hub.fullname" .) .Values.serviceAccount.name -}}
{{- else -}}
{{- default "default" .Values.serviceAccount.name -}}
{{- end -}}
{{- end -}}

{{/*
The hub image, pulled by digest. A tag only with image.allowTag: true and an
explicit image.tag; there is no default tag (the chart's appVersion is not used).
*/}}
{{- define "maity-hub.image" -}}
{{- $repository := required "image.repository is required: the hub image built from deploy/Dockerfile" .Values.image.repository -}}
{{- if .Values.image.digest -}}
{{- printf "%s@%s" $repository .Values.image.digest -}}
{{- else if .Values.image.allowTag -}}
{{- printf "%s:%s" $repository (required "image.tag is required with image.allowTag: the tag to pull" .Values.image.tag) -}}
{{- else -}}
{{- fail "image.digest is required: the chart pulls the image by digest (sha256:…, printed in the publish-image run summary). To pull by tag instead, set image.allowTag: true and image.tag" -}}
{{- end -}}
{{- end -}}

{{/*
MAITY_PUBLIC_URL: the explicit value, else https://<ingress.host>. A hub
without either would put http://localhost:8080 into every join link.
*/}}
{{- define "maity-hub.publicUrl" -}}
{{- if .Values.config.publicUrl -}}
{{- .Values.config.publicUrl | trimSuffix "/" -}}
{{- else if and .Values.ingress.enabled .Values.ingress.host -}}
{{- printf "https://%s" .Values.ingress.host -}}
{{- else -}}
{{- fail "config.publicUrl is required (or enable the Ingress with ingress.host): it is the address in every join link" -}}
{{- end -}}
{{- end -}}

{{/*
Refusals that would otherwise surface only at the first login. An Ingress
without trusted proxies leaves the hub seeing plain HTTP and one client
address, the controller's: logins and joins are refused, or every client
shares one rate-limit bucket. Plain HTTP is for a hub nothing outside the
cluster reaches, so it is refused with an Ingress or a Service that leaves
the cluster.
*/}}
{{- define "maity-hub.validate" -}}
{{- if and (gt (int .Values.replicas) 1) .Values.attachments.existingClaim -}}
{{- fail "replicas above 1 with attachments.existingClaim: each pod would see only its own files; store attachments on S3, or run one replica" -}}
{{- end -}}
{{- if .Values.ingress.enabled -}}
{{- if not .Values.ingress.host -}}
{{- fail "ingress.host is required with the Ingress enabled" -}}
{{- end -}}
{{- if not .Values.config.trustedProxies -}}
{{- fail "config.trustedProxies is required with the Ingress enabled: the ingress controller's pod network, so the hub believes its X-Forwarded-For and X-Forwarded-Proto" -}}
{{- end -}}
{{- with .Values.ingress.requestLimit -}}
{{- if and .enabled (lt (int .burst) (int .perSecond)) -}}
{{- fail "ingress.requestLimit.burst must be at least perSecond: ingress-nginx takes the burst as a multiple of the rate" -}}
{{- end -}}
{{- end -}}
{{- if and .Values.ingress.joinHost (eq .Values.ingress.joinHost .Values.ingress.host) -}}
{{- fail "ingress.joinHost must be another host name than ingress.host" -}}
{{- end -}}
{{- else if .Values.ingress.joinHost -}}
{{- fail "ingress.joinHost needs the Ingress enabled; with your own Ingress, set MAITY_JOIN_URL through extraEnv" -}}
{{- end -}}
{{- if and .Values.secretKey.sealVerifiers (not .Values.secretKey.existingSecret) -}}
{{- fail "secretKey.sealVerifiers needs secretKey.existingSecret: the verifiers are sealed with the instance key" -}}
{{- end -}}
{{- /* secretKey.old may be gone: `--set secretKey.old=null` removes the object, as the end of a rotation may (README, "Rotating the instance key", step 5). */ -}}
{{- $old := .Values.secretKey.old | default dict -}}
{{- if and $old.existingSecret (not .Values.secretKey.existingSecret) -}}
{{- fail "secretKey.old needs secretKey.existingSecret: the old key is read next to the new one, which seals" -}}
{{- end -}}
{{- if and .Values.secretKey.sealedVerifiersOnly (not .Values.secretKey.sealVerifiers) -}}
{{- fail "secretKey.sealedVerifiersOnly needs secretKey.sealVerifiers: without sealing every new verifier is plain and refused" -}}
{{- end -}}
{{- if and .Values.config.allowPlainHttp (or .Values.ingress.enabled (ne .Values.service.type "ClusterIP")) -}}
{{- fail "config.allowPlainHttp is only for a hub nothing outside the cluster reaches: not with the Ingress enabled or a NodePort/LoadBalancer Service" -}}
{{- end -}}
{{- end -}}

{{/*
The environment the hub and the migrate Job share. The database URL, the
forge token, the instance key, the mail signing key and the SMTP password come from Secrets by reference; their values never pass through
the chart.
*/}}
{{- define "maity-hub.env" -}}
- name: MAITY_DATABASE_URL
  valueFrom:
    secretKeyRef:
      name: {{ required "database.existingSecret is required: a Secret holding MAITY_DATABASE_URL" .Values.database.existingSecret }}
      key: {{ .Values.database.key }}
{{- include "maity-hub.sharedEnv" . }}
{{- end -}}

{{/*
The migrate Job's database URL: database.migrate's Secret when one is named (the role that owns the schema,
docs/install/README.md "Database roles"), else the hub's own.
*/}}
{{- define "maity-hub.migrateEnv" -}}
- name: MAITY_DATABASE_URL
  valueFrom:
    secretKeyRef:
      {{- if .Values.database.migrate.existingSecret }}
      name: {{ .Values.database.migrate.existingSecret }}
      key: {{ .Values.database.migrate.key }}
      {{- else }}
      name: {{ required "database.existingSecret is required: a Secret holding MAITY_DATABASE_URL" .Values.database.existingSecret }}
      key: {{ .Values.database.key }}
      {{- end }}
{{- include "maity-hub.sharedEnv" . }}
{{- end -}}

{{/*
Everything in the environment but the database URL; it begins with a newline, so it follows a list entry.
*/}}
{{- define "maity-hub.sharedEnv" -}}
{{- with .Values.forge.github.existingSecret }}
- name: MAITY_FORGE_GITHUB_TOKEN
  valueFrom:
    secretKeyRef:
      name: {{ . }}
      key: {{ $.Values.forge.github.key }}
{{- end }}
{{- with .Values.forge.github.instanceNamespaces }}
- name: MAITY_FORGE_INSTANCE_NAMESPACES
  value: {{ . | quote }}
{{- end }}
{{- with .Values.secretKey.existingSecret }}
- name: MAITY_SECRET_KEY
  valueFrom:
    secretKeyRef:
      name: {{ . }}
      key: {{ $.Values.secretKey.key }}
{{- end }}
{{- $old := .Values.secretKey.old | default dict }}
{{- with $old.existingSecret }}
- name: MAITY_SECRET_KEY_OLD
  valueFrom:
    secretKeyRef:
      name: {{ . }}
      key: {{ $old.key | default "secret-key" }}
{{- end }}
{{- if .Values.secretKey.sealVerifiers }}
- name: MAITY_SEAL_VERIFIERS
  value: "1"
{{- end }}
{{- if .Values.secretKey.sealedVerifiersOnly }}
- name: MAITY_SEALED_VERIFIERS_ONLY
  value: "1"
{{- end }}
{{- with .Values.mail.signingKeySecret.existingSecret }}
- name: MAITY_MAIL_SIGNING_KEY
  valueFrom:
    secretKeyRef:
      name: {{ . }}
      key: {{ $.Values.mail.signingKeySecret.key }}
{{- end }}
{{- with .Values.mail.host }}
- name: MAITY_SMTP_HOST
  value: {{ . | quote }}
- name: MAITY_SMTP_PORT
  value: {{ $.Values.mail.port | toString | quote }}
- name: MAITY_SMTP_TLS
  value: {{ $.Values.mail.tls | quote }}
{{- with $.Values.mail.username }}
- name: MAITY_SMTP_USERNAME
  value: {{ . | quote }}
{{- end }}
{{- with $.Values.mail.passwordSecret.existingSecret }}
- name: MAITY_SMTP_PASSWORD
  valueFrom:
    secretKeyRef:
      name: {{ . }}
      key: {{ $.Values.mail.passwordSecret.key }}
{{- end }}
{{- with $.Values.mail.from }}
- name: MAITY_SMTP_FROM
  value: {{ . | quote }}
{{- end }}
{{- with $.Values.mail.replyTo }}
- name: MAITY_SMTP_REPLY_TO
  value: {{ . | quote }}
{{- end }}
{{- end }}
- name: MAITY_PUBLIC_URL
  value: {{ include "maity-hub.publicUrl" . | quote }}
{{- if and .Values.ingress.enabled .Values.ingress.joinHost }}
- name: MAITY_JOIN_URL
  value: {{ printf "https://%s" .Values.ingress.joinHost | quote }}
{{- end }}
{{- with .Values.config.trustedProxies }}
- name: MAITY_TRUSTED_PROXIES
  value: {{ . | quote }}
{{- end }}
- name: MAITY_ALLOW_PLAIN_HTTP
  value: {{ ternary "1" "0" .Values.config.allowPlainHttp | quote }}
- name: MAITY_WORKERS
  value: {{ .Values.config.workers | int | toString | quote }}
- name: MAITY_REPLICAS
  value: {{ .Values.replicas | int | toString | quote }}
{{- with .Values.database.poolSize }}
- name: MAITY_DB_POOL_SIZE
  value: {{ . | int | toString | quote }}
{{- end }}
{{- if not (kindIs "invalid" .Values.database.maxOverflow) }}
- name: MAITY_DB_MAX_OVERFLOW
  value: {{ .Values.database.maxOverflow | int | toString | quote }}
{{- end }}
{{- if not .Values.config.dashboard }}
- name: MAITY_WEB_DIR
  value: ""
{{- end }}
{{- with .Values.extraEnv }}
{{ toYaml . }}
{{- end }}
{{- end -}}

{{- define "maity-hub.podSecurityContext" -}}
runAsNonRoot: true
runAsUser: 10001
runAsGroup: 10001
fsGroup: 10001
seccompProfile:
  type: RuntimeDefault
{{- end -}}

{{- define "maity-hub.containerSecurityContext" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: ["ALL"]
{{- end -}}

{{/*
The attachment store's settings, for the hub alone: the migrate Job has no use for the store, and
a ReadWriteOnce claim in the Job would have to land on the hub's node. With `store: s3` the claim
may stay mounted while `maity-hub attachments copy-to-s3` reads it; the hub serves from the bucket.
The bucket's settings are rendered whenever a bucket is set: the hub reads them only under `s3`,
and with `local` they are there for the copy, which runs before the store is switched.
*/}}
{{- define "maity-hub.attachmentEnv" -}}
{{- $a := .Values.attachments -}}
{{- $o := $a.s3 | default dict -}}
{{- $s3 := eq ($a.store | default "local") "s3" -}}
{{- if and $s3 (not $o.bucket) -}}
{{- fail "attachments.s3.bucket is required with attachments.store: s3" -}}
{{- end -}}
{{- if $s3 }}
- name: MAITY_ATTACHMENT_STORE
  value: "s3"
{{- end }}
{{- if $o.bucket }}
- name: MAITY_ATTACHMENT_S3_BUCKET
  value: {{ $o.bucket | quote }}
{{- with $o.endpoint }}
- name: MAITY_ATTACHMENT_S3_ENDPOINT
  value: {{ . | quote }}
{{- end }}
{{- with $o.region }}
- name: MAITY_ATTACHMENT_S3_REGION
  value: {{ . | quote }}
{{- end }}
{{- with $o.prefix }}
- name: MAITY_ATTACHMENT_S3_PREFIX
  value: {{ . | quote }}
{{- end }}
{{- if $o.allowHttp }}
- name: MAITY_ATTACHMENT_S3_ALLOW_HTTP
  value: "1"
{{- end }}
{{- with $o.existingSecret }}
- name: MAITY_ATTACHMENT_S3_ACCESS_KEY_ID
  valueFrom:
    secretKeyRef:
      name: {{ . | quote }}
      key: {{ $o.accessKeyIdKey | quote }}
- name: MAITY_ATTACHMENT_S3_SECRET_ACCESS_KEY
  valueFrom:
    secretKeyRef:
      name: {{ . | quote }}
      key: {{ $o.secretAccessKeyKey | quote }}
{{- end }}
{{- end }}
{{- if $a.existingClaim }}
- name: MAITY_ATTACHMENT_DIR
  value: {{ $a.mountPath | quote }}
{{- end }}
{{- end }}
