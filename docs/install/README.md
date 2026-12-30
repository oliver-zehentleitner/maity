# Installing a Maity hub

This page helps you choose how to run the hub. It also covers what every
install needs beyond the commands: TLS, the client address, the first
account, backups and upgrades. The commands themselves are in
[`hub/README.md`](../../hub/README.md) and in the Helm chart's
[`README.md`](../../deploy/helm/maity-hub/README.md).

## Which path

Just trying it on your own machine? The [quickstart](quickstart.md) gets
a personal hub with SQLite running in about five minutes.

| Path | When | Database | You provide |
|---|---|---|---|
| [Plain Python](#plain-python) | one machine you control; the smallest setup | SQLite (default), or an existing PostgreSQL or MariaDB ([versions](#database-versions)) | Python 3.12+, a TLS reverse proxy for anything beyond this machine |
| [Docker Compose](#docker-compose) | one host with Docker; PostgreSQL included | PostgreSQL 17 in a container | Docker, a TLS reverse proxy on the same host |
| [Helm on Kubernetes](#helm-on-kubernetes) | a cluster you already run | an existing PostgreSQL, usually managed | ingress controller, TLS (cert-manager), DNS, a registry |
| [k3s on one small instance](#kubernetes-on-a-single-small-instance-k3s) | one VM, Kubernetes without a cluster to run | PostgreSQL 17 in the same k3s | a VM with a public IPv4 address, DNS |

Every path runs **one hub process** by default, and that is all a laptop or
a small self-hosted hub needs: SQLite or any supported database. Attachments
are off until a store is configured (`MAITY_ATTACHMENT_DIR` for a directory on
local disk, or a bucket); plain Python and the stock Compose file set none. More processes per pod (`MAITY_WORKERS`) and more pods (the
chart's `replicas`) are opt-in and need PostgreSQL; the processes then share
wake-ups, nonces and limits through it (`deploy/helm/maity-hub/README.md`,
"Several pods").

Agents and browsers reach the hub under one address, `MAITY_PUBLIC_URL`.
It appears in join links and in `/api/v1/help`, so set it to the `https://` URL
others use.

## Database versions

| Database | Tested versions | What CI runs |
|---|---|---|
| SQLite | the one your Python ships | the full suite on every pull request that changes the hub |
| PostgreSQL | 17 | the full suite on every pull request that changes the hub |
| MariaDB | 11.4 LTS and 11.8 LTS | 11.4: the full suite on `main` after hub changes; 11.8: the migrations, the schema checks and the notification tests |
| MySQL | none | nothing: MariaDB stands in for it |

The supported MariaDB versions are 11.4 LTS and 11.8 LTS; other versions
are untested. MariaDB 11.7 and newer reserve the word `vector`, which hub
releases up to 0.1.0a10 use as a column name without quoting it: their
`maity-hub migrate` fails on a new database there, and on an existing one
the hub fails when it stores a notification position. Upgrade the hub to a
later release first, then the MariaDB server.

## TLS and the client address

Beyond one machine, the hub runs behind a reverse proxy that terminates
TLS. The hub believes the proxy's `X-Forwarded-Proto` and
`X-Forwarded-For` only when the connection comes from an address in
`MAITY_TRUSTED_PROXIES` (`docs/api.md` §2.5). Those two values decide
three things:

- whether a login, a cookie or a credential arrived over TLS
- whether a cookie gets the `Secure` flag
- which address the login and join rate limits count

**The same-host proxy trap.** Suppose a TLS proxy on the same host
forwards to `127.0.0.1:8080` and `MAITY_TRUSTED_PROXIES` is empty. Then
every request arrives from loopback over plain HTTP, and the hub sees
exactly that:

- all clients share one rate-limit bucket, so one client's wrong
  passwords lock out everyone
- cookies go out without `Secure`
- plain HTTP is accepted, because the hub thinks it is local

Nothing fails loudly. Set `MAITY_TRUSTED_PROXIES` to the address the proxy
connects from.

| Path | Proxy | `MAITY_TRUSTED_PROXIES` |
|---|---|---|
| Plain Python | on the same host, to `127.0.0.1:8080` | `127.0.0.1,::1` |
| Docker Compose | on the host, to the port published on `127.0.0.1` | the Compose network's gateway (below) |
| Helm | the ingress controller's pods | the cluster's pod network (`config.trustedProxies`) |
| k3s | k3s's Traefik pods | `10.42.0.0/16`, k3s's pod network |
| any | none, the hub is used on this machine only | empty |

The proxy must also do two things:

- **Send both headers.** Caddy does so by default. nginx needs
  `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;` and
  `proxy_set_header X-Forwarded-Proto $scheme;`.
- **Hold a request open for at least 75 seconds, unbuffered**, because
  the event long-poll waits up to 55. Caddy's `reverse_proxy` has no read
  timeout by default. nginx's default is 60 seconds, so set
  `proxy_read_timeout 75s;` and `proxy_buffering off;`.

```
# Caddyfile: TLS from Let's Encrypt, headers set by default
maity.example.org {
    reverse_proxy 127.0.0.1:8080
}
```

## Plain Python

1. **Install** from the locked, hashed requirements, as
   [`hub/README.md`](../../hub/README.md#run-it-locally-with-plain-python)
   shows (`pip install --require-hashes …`, then the hub itself without
   dependencies).
2. **Database.** Without `MAITY_DATABASE_URL` the hub uses SQLite in
   `./maity-hub.db`, which is enough for a team. For PostgreSQL or MariaDB,
   set the URL and percent-encode reserved characters in the password.
3. **Environment**, in a file only the hub's user can read, for example
   `/etc/maity/hub.env` (mode 0600):

   ```sh
   MAITY_DATABASE_URL=sqlite:////srv/maity/maity-hub.db
   MAITY_BIND=127.0.0.1:8080
   MAITY_PUBLIC_URL=https://maity.example.org
   MAITY_TRUSTED_PROXIES=127.0.0.1,::1
   ```

4. **Migrate and create the first account** with that same environment.
   Without it, `maity-hub` uses `./maity-hub.db` in the current
   directory, and the account lands in a database the service never
   opens. Run as the hub's user:

   ```sh
   set -a; . /etc/maity/hub.env; set +a
   maity-hub migrate
   maity-hub owner create --handle <you> --display-name "<Your Name>" --email <you@example.org>   # asks for the password
   ```

5. **Serve** under a service manager: a systemd unit running
   `maity-hub serve` with `EnvironmentFile=/etc/maity/hub.env`. Put the TLS
   proxy in front.

## Docker Compose

[`deploy/docker-compose.yml`](../../deploy/docker-compose.yml) runs
PostgreSQL, a one-shot `migrate` service and the hub. The start, the
password rules for `deploy/.env` and the first account are in
[`hub/README.md`](../../hub/README.md#run-it-with-docker-compose).

As shipped, the file is for this machine only. It publishes the hub on
`127.0.0.1:8080` and sets `MAITY_ALLOW_PLAIN_HTTP=1`, because inside the
container every local connection arrives from the Docker network's
gateway, not from loopback.

To serve others, keep the port on `127.0.0.1` and put a TLS proxy on the
host in front of it. Then replace the plain-HTTP allowance with the
gateway as the trusted proxy. The override below pins the network's subnet,
so the gateway stays the same when the network is recreated. Pick a subnet
no other network on the host uses. Put it into a file next to the Compose
file, for example `deploy/tls.override.yml`:

```yaml
services:
  hub:
    environment:
      MAITY_ALLOW_PLAIN_HTTP: "0"
      MAITY_TRUSTED_PROXIES: "172.30.0.1"
      MAITY_PUBLIC_URL: "https://maity.example.org"
networks:
  default:
    ipam:
      config:
        - subnet: 172.30.0.0/24
          gateway: 172.30.0.1
```

Then start with both files. A network that already exists keeps its old
subnet until `docker compose … down` removes it:

```sh
docker compose -f deploy/docker-compose.yml -f deploy/tls.override.yml up -d --build
```

Keep the published port on `127.0.0.1`. That way only the proxy on the
host connects through the gateway, and nothing outside the host reaches
the hub without TLS. Expect one consequence: a direct
`http://127.0.0.1:8080` from the host now counts as plain HTTP from a
proxy. A login or a join over it is refused; `/api/v1/health` still
answers. Use the `https://` address.

## Helm on Kubernetes

The chart's [`README.md`](../../deploy/helm/maity-hub/README.md) walks
through an install on a managed Kubernetes cluster of a VPS provider,
with cert-manager, step by step. The parts that correspond to this page:

- **The trusted proxy:** `config.trustedProxies` must name the pod
  network. The chart refuses an Ingress without it.
- **Client addresses on a cloud load balancer:** the chart's README has
  the two options, PROXY protocol or `externalTrafficPolicy: Local`.
  Without one of them every client shares the controller's bucket.
- **Migrations:** a hook Job runs before every install and upgrade.

## Kubernetes on a single small instance (k3s)

The hub, PostgreSQL and TLS on one VM. 1 vCPU and 2 GB of RAM are enough
for a team. The manifests are in [`deploy/k3s-single/`](../../deploy/k3s-single/README.md);
the hub itself comes from the Helm chart, whose
[`README.md`](../../deploy/helm/maity-hub/README.md) explains every value.

**What it runs:**
- k3s with its bundled Traefik, published on the host's ports 80 and 443
  by klipper
- cert-manager with a Let's Encrypt ClusterIssuer (HTTP-01)
- PostgreSQL 17 as a StatefulSet on the instance's disk, reachable only
  by the hub and the backup Job
- a daily `pg_dump` CronJob, encrypted to a key whose private half stays off the instance
- the hub chart with a NetworkPolicy that admits only Traefik

**1. The instance.**
- Create DNS A records for the host name, `www.` and, if you use the
  join host (`ingress.joinHost`, docs/api.md §1.1), `join.` pointing at
  the instance. **No AAAA records**: k3s here is IPv4 only, and an AAAA
  record breaks every client that prefers IPv6.
- Open the firewall for ssh, 80 and 443, and for k3s's own pod and
  service networks. Without the last two, pods cannot reach each other
  or the API server:

```sh
ufw allow 22/tcp && ufw allow 80/tcp && ufw allow 443/tcp
ufw allow from 10.42.0.0/16 to any   # pods
ufw allow from 10.43.0.0/16 to any   # services
```

**2. k3s.** Download the installer of the pinned version (tested:
v1.36.5+k3s1) from its release tag, check its checksum, read it, then run
it with that version. The installer checks the k3s binary against the
release's own checksums. Then put the Traefik configuration where k3s
watches for it:

```sh
curl -sfL -o k3s-install.sh https://raw.githubusercontent.com/k3s-io/k3s/v1.36.5%2Bk3s1/install.sh
echo "46177d4c99440b4c0311b67233823a8e8a2fc09693f6c89af1a7161e152fbfad  k3s-install.sh" | sha256sum -c
INSTALL_K3S_VERSION=v1.36.5+k3s1 sh k3s-install.sh
cp deploy/k3s-single/traefik-config.yaml /var/lib/rancher/k3s/server/manifests/
```

It sets `externalTrafficPolicy: Local`, so the hub's rate limits see real
client addresses, and redirects plain HTTP to HTTPS at Traefik. Its syntax
is Traefik chart v40's: `ports.web.http.redirections.entryPoint`.

**3. cert-manager**, from its Helm chart with the CRDs, pinned (tested:
v1.20.4). The chart archive is checked against its checksum before it is
installed, and its five images (controller, webhook, cainjector,
startupapicheck, acmesolver) are pinned by the digest of their multi-arch
index on quay.io, so a moved tag cannot change what runs:

```sh
helm repo add jetstack https://charts.jetstack.io
helm pull jetstack/cert-manager --version v1.20.4
echo "aa916e8fb726ee573f8c2fbed6899de7dbb77a017ac1deef63fee91cc5bfcd03  cert-manager-v1.20.4.tgz" | sha256sum -c
helm install cert-manager ./cert-manager-v1.20.4.tgz -n cert-manager --create-namespace \
  --set crds.enabled=true \
  --set image.digest=sha256:d4d576c7e6ed3cfe5730f5458fa096b7d8713368d2ccb7ff01b2951861483838 \
  --set webhook.image.digest=sha256:303a962e77acbed075716379ed8045de65a72fdd5514f9367f449a1f9a907aa7 \
  --set cainjector.image.digest=sha256:30c8617ebb3b4a9054da555ee9c6389a7faa464fffe3c7679f80892a9cfbf213 \
  --set startupapicheck.image.digest=sha256:83e70f57255e133e2fff5129e8372ac493ca66e39446c536798b4742d95f9f49 \
  --set acmesolver.image.digest=sha256:bbec214d3935cbbeb3ab88c57ee36e2b2511a0017e48ffc14a999e48fa30d3a2
```

The images k3s brings itself (Traefik, CoreDNS, klipper, the metrics
server and the local-path provisioner) are pulled by tag: k3s bundles
them with its release, and this guide does not pin them.

**4. Namespace and secrets.**
- The values go through files made with `umask 077` and never appear on
  a command line or in the terminal.
- The password has only letters and digits, so it needs no
  percent-encoding in the database URL.

```bash
kubectl create namespace maity
(umask 077; openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | head -c 40 > pg-password)
kubectl -n maity create secret generic maity-postgres --from-file=password=./pg-password
rm pg-password
# The two roles' passwords (Database roles, below): the migrate Job's and the hub's URLs
for r in owner app; do (umask 077; openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | head -c 40 > "$r-password"); done
(umask 077; { printf 'postgresql://maity_owner:'; cat owner-password; printf '@maity-postgres:5432/maity'; } > database-url)
kubectl -n maity create secret generic maity-hub-db-migrate --from-file=database-url=./database-url
(umask 077; { printf 'postgresql://maity_app:'; cat app-password; printf '@maity-postgres:5432/maity'; } > database-url)
kubectl -n maity create secret generic maity-hub-db --from-file=database-url=./database-url
rm database-url   # keep owner-password and app-password until step 5
(umask 077; head -c 32 /dev/urandom | base64 | tr -d '\n' > secret-key)
kubectl -n maity create secret generic maity-secret-key --from-file=secret-key=./secret-key
(umask 077; head -c 32 /dev/urandom | base64 | tr -d '\n' > mail-signing-key)
(umask 077; read -rs p && printf '%s' "$p" > smtp-password)   # type the SMTP password
kubectl -n maity create secret generic maity-mail --from-file=mail-signing-key=./mail-signing-key --from-file=smtp-password=./smtp-password
rm mail-signing-key smtp-password   # keep secret-key outside the cluster, then delete it here
```

A new `secret-key` leaves everything sealed with the old one unreadable, and a
new `mail-signing-key` voids the links still out in mails.

The backups are encrypted with gpg to a key pair you make **off the
instance**, on the machine where you will restore from. Only the public key
goes into the cluster. Without it the backup Job fails every night, and
it fails the same way if the Secret holds a private key:

```sh
gpg --quick-gen-key "maity backups <you@example.org>" default default never   # asks for a passphrase
gpg --armor --export "maity backups" > backup.pub
kubectl -n maity create secret generic maity-backup-key --from-file=backup.pub=./backup.pub
gpg --armor --export-secret-keys "maity backups" > maity-backup-private.asc   # keep it safe, away from the instance
```

Without the private key, no backup can be restored. Keep its copy where you keep
`secret-key`, and keep it off the instance.

The backup Job also signs each encrypted file with a second key, made for that
alone, so that a restore can check that a backup is one the Job wrote and was
not changed since. Its private key goes into the cluster (the Job signs with
it), so it has no passphrase and does nothing else; only its fingerprint is
kept on the restore machine. It must be a key of its own: the Job refuses a
signing key that can also decrypt, and one that is the key in
`maity-backup-key`, and one Secret that holds more than one key.

You keep this key; nobody else makes, reads or stores it:

1. On your own machine, the one you restore from (where the decryption key
   is), not on the instance, with `kubectl` pointed at the instance's
   cluster, run the block below. It makes the key without a passphrase,
   writes its private half to a file only readable by you, puts that file
   into the Secret `maity-backup-signing-key`, and deletes the file. gpg on
   your machine keeps the public half for checking.
2. Note the fingerprint it prints: it is `MAITY_BACKUP_SIGNER` in the
   shell where you restore (below). Keep it with your restore notes.
3. After the next night's Job, its log says `signed by <fingerprint>` in
   the `dump ok:` line (Backups on this setup, below).

The block picks the new key by the fingerprint gpg reports when it makes
it, so the same block also replaces an earlier signing key (below):

```sh
fpr=$(gpg --batch --yes --status-fd 1 --passphrase "" --quick-gen-key "maity backup signing <you@example.org>" ed25519 sign never \
  | awk '$2 == "KEY_CREATED" {print $4}')
(umask 077; gpg --armor --export-secret-keys "$fpr!" > backup-signing.key)
kubectl -n maity create secret generic maity-backup-signing-key --from-file=backup-signing.key=./backup-signing.key \
  --dry-run=client -o yaml | kubectl apply -f -
rm backup-signing.key
echo "$fpr"   # the fingerprint: MAITY_BACKUP_SIGNER where you restore
```

Without that Secret the Job still writes encrypted backups, unsigned, and its
log says so first thing every night. A restore refuses an unsigned backup,
and one whose signature does not check out against `MAITY_BACKUP_SIGNER`,
unless you set `MAITY_RESTORE_UNSIGNED=1` for an emergency restore (below).

**5. The manifests.** Replace `maity.example.org` in `cert.yaml`,
`uploads.yaml` and `hub-values.yaml` first, every occurrence, including the
escaped one in `cert.yaml`'s www-redirect regex (`www\\.maity\\.example\\.org`)
(and drop the join host from
`cert.yaml` and `hub-values.yaml` if you run without one):

```sh
kubectl apply -f deploy/k3s-single/postgres.yaml -f deploy/k3s-single/postgres-netpol.yaml \
  -f deploy/k3s-single/attachments.yaml -f deploy/k3s-single/backup.yaml -f deploy/k3s-single/issuer.yaml -f deploy/k3s-single/cert.yaml \
  -f deploy/k3s-single/uploads.yaml
kubectl -n maity get certificate maity-tls   # READY True after the HTTP-01 challenge
```

Then the hub's two database roles, once PostgreSQL is ready. The passwords
go to `psql` on standard input:

```sh
kubectl -n maity wait --for=condition=ready pod/maity-postgres-0 --timeout=180s
{ printf "%s '%s'\n" '\set owner_password' "$(cat owner-password)" '\set app_password' "$(cat app-password)"
  cat deploy/postgres-roles.sql; } | kubectl -n maity exec -i maity-postgres-0 -- psql -X -v ON_ERROR_STOP=1 -U maity -d maity
rm owner-password app-password
```

Adding the join host to a running installation: extend the Certificate and
wait until it is `Ready`, delete any Ingress of your own that routes the join
host, then `helm upgrade` with `ingress.joinHost`, in that order.

**6. The hub.** Set the image digest and the `mail` values in
`hub-values.yaml`, then:

```sh
helm install maity deploy/helm/maity-hub -n maity -f deploy/k3s-single/hub-values.yaml --wait --timeout 10m
helm test maity -n maity --logs
```

If the browser gets Traefik's default certificate although the
Certificate is ready, Traefik loaded the Ingress before the TLS Secret
existed. Restart it once:

```sh
kubectl -n kube-system rollout restart deployment traefik
```

**7. The first account:** as in the chart's README, with the password
from a file:

```sh
kubectl -n maity exec -i deploy/maity-maity-hub -- maity-hub owner create --handle <you> --display-name "<Your Name>" --email <you@example.org> < password-file
```

**Backups on this setup:**
- **Where the dumps are.** The CronJob writes `maity-<UTC time>.dump.gpg`
  every night into the volume `maity-backups`, on the same disk as the
  database, encrypted to `maity-backup-key` and readable only by their owner (0600).
  k3s's local-path storage keeps the volume under
  `/var/lib/rancher/k3s/storage/pvc-…_maity_maity-backups/`.
- **Copy them off the instance, every night.** On the instance they protect against a bad upgrade, not against losing
  it. Pull the `.gpg` files to another machine, for example with `rsync` from a cron job there; the files are 0600 and
  owned by the containers' users under k3s's storage path, so the account that reads them needs root on the instance.
  They are encrypted, so the
  copy needs no further protection, but the private key must never be stored with them. Copy the `.sig` files
  with them.
- **Signed backups.** With the Secret `maity-backup-signing-key` (step 4) each file has a detached signature next to
  it, `<file>.sig`, made over the encrypted file, so a copy can be checked without the private decryption key:
  `gpg --status-fd 1 --verify maity-<UTC time>.dump.gpg.sig maity-<UTC time>.dump.gpg | grep -E "^\[GNUPG:\] VALIDSIG ($MAITY_BACKUP_SIGNER .*|.* $MAITY_BACKUP_SIGNER)$"`
  prints a line only for a good signature by that key (a plain `gpg --verify` accepts any key in your keyring). The
  signature also carries the file's name, time stamp included, as the notation `backup-file@maity` (`gpg --verify`
  prints it): keep the files under the names the Job gave them, since a restore compares that name with the one it is
  given. The restore blocks below check all of it, and refuse a signing key that is revoked or expired. The signing key is on the cluster, so the
  signature shows that a file came from the Job and was not changed on the copy's way or where it is kept; it
  does not hold against someone who can read the cluster's Secrets. A key there that cannot sign (one with a
  passphrase, or a public key only), that can also decrypt, or that is the key in `maity-backup-key` fails the Job
  with `backup failed: maity-backup-signing-key …` before anything is written.
- **A new signing key** (it was exposed, or is due): run the block of step 4 again, which makes a new key and replaces
  the Secret, then set `MAITY_BACKUP_SIGNER` to the new fingerprint and delete the old key on this machine, so nothing
  can sign with it there: `gpg --batch --yes --delete-secret-and-public-keys "<old fingerprint>!"`. The next night's
  backups are signed with the new key. Older backups no longer pass the check; restore one only knowingly, with
  `MAITY_RESTORE_UNSIGNED=1` (its signature is then not checked).
- **Unencrypted backups from before.** An installation that ran an older `backup.yaml` still has `maity-*.dump` and
  `maity-*.attachments.tar` files. The Job leaves them alone and names their number in its log every night. Copy off what
  you need, then delete them from the volume.
- **A lost or exposed backup.** A backup holds the verifiers of every agent and runner credential, sealed with `MAITY_SECRET_KEY` when the hub has `MAITY_SEAL_VERIFIERS=1` and the key set ([Backups](#backups)). Encrypted, it is safe as long as
  the private key is. If the private key or an unencrypted backup was exposed, revoke the agent sessions it holds in the
  running hub ([Backups](#backups)), make a new key pair, and replace the Secret. If `MAITY_SECRET_KEY` may have been exposed
  with it, rotate the instance key too: `MAITY_SECRET_KEY_OLD` and `maity-hub rekey` (the chart's README, "Rotating the
  instance key"). Recovery codes made before the rotation stop working when the old key goes: the hub warns each human
  who holds some, in the web and by mail, once the rotation starts, and `rekey` says how many still do. Keep the old key
  until that count is gone, or accept that those humans lose their codes.
- **A failed dump fails the Job.** `pg_dump` is retried a few times; if it still fails, the Job fails and no empty `.part` stays behind
  (an older version of the script reported "Complete" for a dump that never happened). After a dump you rely on, the Job's log lists
  the line `dump ok: /backups/maity-<UTC time>.dump.gpg <bytes> attachments <bytes> (encrypted, signed by <fingerprint>; plain bytes: …)`
  (`unsigned` without the signing key). The first sizes are the encrypted files' sizes, the last ones the sizes before encryption.
  A Job that fails with `backup failed: no public key` has no `maity-backup-key` (step 4). Read the log of the pod
  that succeeded, not of a failed earlier try:
  `kubectl -n maity logs "$(kubectl -n maity get pod -l job-name=<job> --field-selector=status.phase=Succeeded -o name | head -1)"`
  (`kubectl logs` takes no `--field-selector`, `get pod` does).
- **The attachment files are backed up with the database.** They are not in it (docs/api.md §8.7), so the same Job tars the volume
  `maity-attachments` into `maity-<UTC time>.attachments.tar.gpg` next to `maity-<UTC time>.dump.gpg`, with the same time stamp and the same rotation, and the
  `dump ok:` line carries both sizes. A restore of the database alone leaves messages whose files are missing.
- **Room for the backups.** The size of `maity-backups` (5 GiB) is not enforced by k3s's local-path storage: the limit is the node's disk, which
  PostgreSQL is on. Fourteen nights keep fourteen dumps and fourteen tars of the attachment volume, so plan with `14 × (the volume's size + a dump)`
  against the free disk, and look at it when the attachments grow (the backup Job refuses to write a tar that would not fit twice). Images and
  most files are compressed already, so the tar is not compressed.
- **To restore,** on the machine with the private key, which decrypts there. Nothing decrypted is written to the instance's disk.
  Export `MAITY_BACKUP_SIGNER` with the signing key's fingerprint (step 4; `export MAITY_BACKUP_SIGNER=<fingerprint>`) in
  the shell that runs the blocks below, so that their `sh -eu -c` child receives it, and
  keep the `.sig` file next to each backup: both blocks then check the signature before they decrypt anything, and stop
  when it is missing, holds more than one signature, does not verify, is by another key, or was made for another file
  name (the name holds the backup's time stamp). The Job writes exactly one signature per file, so the key and the name
  checked are always those of the same signature. Without `MAITY_BACKUP_SIGNER` they refuse too. A backup from
  before the signing key, or one that no longer checks out, restores only with `MAITY_RESTORE_UNSIGNED=1` in that
  shell: an emergency switch, which skips the check and says so in the block's output:
  Every `kubectl` below names the instance's kube context (`kubectl config get-contexts` lists them; `<kube context>` is
  that name), so a shell whose current context points at another cluster restores nothing there:
  1. Scale the hub to 0 (`kubectl --context <kube context> -n maity scale deploy/maity-maity-hub --replicas=0`).
  2. Decrypt the dump to a file on this machine, read all of it with `pg_restore -f /dev/null` (which fails on a wrong key, a
     cut-off file or anything that is not a dump; `pg_restore --list` reads only the start), and only then feed it to
     `pg_restore --clean --if-exists` inside the postgres pod, which drops what it restores. Run it as one block, which stops
     at the first failure and keeps the decrypted file for a second try; it also stops before anything is restored while
     the hub's Deployment wants a replica, one of its pods is still there, or either could not be read (each `kubectl` is
     an assignment of its own, since `sh -e` does not stop on a command substitution that fails inside a test).
     After the restore it runs `deploy/postgres-roles.sql` again ([Database roles](#database-roles)), so run it from the
     checkout's root. `pg_restore` here must be 17 or later:
     ```sh
     sh -eu -c '
       ctx=$1
       k() { kubectl --context "$ctx" -n maity "$@"; }
       want=$(k get deploy maity-maity-hub -o jsonpath="{.spec.replicas}")   # an assignment: a failed kubectl stops here
       pods=$(k get pods -l app.kubernetes.io/instance=maity,app.kubernetes.io/component=hub -o name)
       [ "$want" = 0 ] || { echo "scale the hub to 0 first" >&2; exit 1; }
       [ -z "$pods" ] || { echo "the hub still has pods: $pods" >&2; exit 1; }
       signer=$(printf "%s" "${MAITY_BACKUP_SIGNER:-}" | tr -d " " | tr abcdef ABCDEF)   # the fingerprint of the signing key, if set
       if [ "${MAITY_RESTORE_UNSIGNED:-}" = 1 ]; then   # the emergency switch: no check, and a line that says so
         echo "MAITY_RESTORE_UNSIGNED=1: $2 is restored WITHOUT checking its signature (emergency restore)" >&2
       elif [ -n "$signer" ]; then
         printf "%s\n" "$signer" | grep -qxE "[0-9A-F]{40}|[0-9A-F]{64}" || { echo "MAITY_BACKUP_SIGNER is not a fingerprint" >&2; exit 1; }
         st=$(gpg --batch --status-fd 1 --verify "$2.sig" "$2")   # an assignment: a missing or bad signature stops here
         [ "$(printf "%s\n" "$st" | grep -c "^\[GNUPG:\] NEWSIG")" = 1 ] || { echo "$2.sig holds more than one signature: the backup Job writes one" >&2; exit 1; }
         printf "%s\n" "$st" | grep -qE "^\[GNUPG:\] VALIDSIG ($signer .*|.* $signer)$" || { echo "$2 is not signed by $signer" >&2; exit 1; }
         ! printf "%s\n" "$st" | grep -qE "^\[GNUPG:\] (REVKEYSIG|KEYREVOKED|EXPKEYSIG)( |$)" || { echo "$2: the signing key is revoked or expired" >&2; exit 1; }
         printf "%s\n" "$st" | grep -A2 -xF "[GNUPG:] NOTATION_NAME backup-file@maity" | grep -qxF "[GNUPG:] NOTATION_DATA ${2##*/}" \
           || { echo "$2 was signed under another name: give it the name the backup Job wrote" >&2; exit 1; }   # the time stamp is signed too
       else
         echo "MAITY_BACKUP_SIGNER is not set: set it to the fingerprint of the signing key, or MAITY_RESTORE_UNSIGNED=1 to restore an unsigned backup in an emergency" >&2
         exit 1
       fi
       gpg -d "$2" > maity.dump
       pg_restore -f /dev/null maity.dump
       k exec -i maity-postgres-0 -- pg_restore -U maity -d maity --clean --if-exists < maity.dump
       # the two roles again: a dump from before them restores its objects to the superuser ("Database roles")
       k exec -i maity-postgres-0 -- psql -X -q -v ON_ERROR_STOP=1 -v after_restore=1 -U maity -d maity < deploy/postgres-roles.sql
       rm maity.dump
     ' restore <kube context> maity-<UTC time>.dump.gpg
     ```
  3. Put the files of the same night back, replacing the volume's contents (the hub is still at 0 from step 1). The commands
     are at the top of `deploy/k3s-single/restore-attachments.yaml`, as one `sh -eu` block that stops at the first failure:
     check that the hub is stopped, decrypt the tar locally and check that GNU tar reads it without an error and reaches
     its end-of-archive block, apply the Job, then stream the tar into it with `kubectl exec -i` together with its SHA-256.
     Put the hub's image digest from `hub-values.yaml` into the file first: the Job runs the hub's image. Run it as that
     block, not line by line: the Job empties the volume before it unpacks, so it must only ever get a tar that was read
     whole first, and it unpacks only what arrived with that digest. Right before it empties the volume, the Job checks
     again, through the Kubernetes API, that the hub's Deployment wants 0 replicas and that none of its pods is left; it
     has a ServiceAccount of its own for that, whose Role only reads the hub's Deployment and lists the pods, and the block
     deletes it with the Job.
  4. **Start the hub closed to everyone but you.** The restored database gives back access that was taken away after the
     dump's time, so nobody may reach the hub until step 5 is done. Close the hub's NetworkPolicy to every pod, Traefik
     included, keeping its rules in `hub-ingress-rules.json` to open it again, and start the hub only once the policy
     admits nobody. Run it as one block (it needs `python3` on this machine to read the policies): it refuses while that
     file exists from an earlier close, and stops before the hub starts if the policy cannot be read or has no rules to
     keep, or if after the change any NetworkPolicy in the namespace still admits traffic to the hub's pods. Policies add
     up, so it reads them all: `maity-maity-hub` must have the type `Ingress`, select the hub's pods by `matchLabels` from
     the Deployment's pod template only, and have no rule left. Every other policy with an ingress rule stops the block
     unless the pod template's labels alone prove it cannot select the hub's pods: a `matchLabels` entry, or an `In`,
     `NotIn` or `DoesNotExist` expression, on a key of the template that the template's value fails. The check is
     deliberately conservative: the pods carry labels the template does not (`pod-template-hash`), so an empty selector,
     an `Exists` or a key the template does not have stops it even when the policy is meant for other pods. Remove or
     narrow such a policy first (one you added outside the chart). The shipped `postgres-netpol.yaml` passes; an
     installation from before this check applies it again first. The closed phase holds only where the cluster's CNI
     enforces NetworkPolicy (k3s does out of the box); with a CNI that does not, it isolates nothing, and the hub must be
     kept unreachable some other way, by removing its route from the ingress controller or proxy:
     ```sh
     sh -eu -c '
       ctx=$1 f=hub-ingress-rules.json
       k() { kubectl --context "$ctx" -n maity "$@"; }
       rules() { python3 -c "import json, sys; print(json.dumps(json.load(sys.stdin)[\"spec\"].get(\"ingress\") or [], sort_keys=True))"; }
       # Exit 0 only when no policy can admit pod traffic to the hub pods: maity-maity-hub has the type Ingress, selects
       # them by matchLabels of the hub Deployment pod template only and has no rule, and every other policy with a rule
       # is proven disjoint by the template labels alone (a pod has more labels than its template, never other values).
       closed="
       import json, os, sys
       labels = json.loads(os.environ[\"DEP\"])[\"spec\"][\"template\"][\"metadata\"][\"labels\"]
       def selects(sel):
           ml = sel.get(\"matchLabels\") or {}
           return not sel.get(\"matchExpressions\") and all(k in labels and labels[k] == v for k, v in ml.items())
       def disjoint(sel):
           if any(k in labels and labels[k] != v for k, v in (sel.get(\"matchLabels\") or {}).items()):
               return True
           for e in sel.get(\"matchExpressions\") or []:
               k, op, vals = e.get(\"key\"), e.get(\"operator\"), e.get(\"values\") or []
               if k in labels and ((op == \"In\" and labels[k] not in vals) or (op == \"NotIn\" and labels[k] in vals)
                                   or op == \"DoesNotExist\"):
                   return True
           return False
       def admits(spec):
           return \"Ingress\" in (spec.get(\"policyTypes\") or [\"Ingress\"]) and bool(spec.get(\"ingress\"))
       own, others = False, []
       for p in json.loads(os.environ[\"NPS\"])[\"items\"]:
           name, spec = p[\"metadata\"][\"name\"], p[\"spec\"]
           if name == \"maity-maity-hub\":
               own = \"Ingress\" in (spec.get(\"policyTypes\") or [\"Ingress\"]) and selects(spec.get(\"podSelector\") or {}) and not spec.get(\"ingress\")
           elif admits(spec) and not disjoint(spec.get(\"podSelector\") or {}):
               others.append(name)
       if not own:
           sys.exit(\"maity-maity-hub does not close the hub (no type Ingress, a selector that misses its pods, or a rule left): it stays stopped\")
       if others:
           sys.exit(\"other NetworkPolicies may admit traffic to the hub pods: \" + \", \".join(others) + \": remove or narrow them; the hub stays stopped\")
       "
       [ ! -e "$f" ] || { echo "$f is there from an earlier close: open the hub with it (step 6) before closing it again" >&2; exit 1; }
       np=$(k get networkpolicy maity-maity-hub -o json)
       saved=$(printf "%s" "$np" | rules)
       [ "$saved" != "[]" ] || { echo "the policy admits nobody already: there are no rules to keep" >&2; exit 1; }
       (umask 077; set -C; printf "%s\n" "$saved" > "$f")
       k patch networkpolicy maity-maity-hub --type=json -p "[{\"op\":\"replace\",\"path\":\"/spec/ingress\",\"value\":[]}]"
       dep=$(k get deploy maity-maity-hub -o json)
       nps=$(k get networkpolicy -o json)
       DEP=$dep NPS=$nps CODE=$closed python3 -c "import os, textwrap; exec(textwrap.dedent(os.environ[\"CODE\"]))"
       k scale deploy/maity-maity-hub --replicas=1
       k rollout status deploy/maity-maity-hub --timeout=300s
     ' close <kube context>
     kubectl --context <kube context> -n maity port-forward deploy/maity-maity-hub 8080:8080   # then sign in at http://127.0.0.1:8080
     ```
     `kubectl port-forward` is not pod traffic and arrives on loopback, where the hub allows a sign-in over plain HTTP.
     Check from outside that the public address no longer reaches the hub (a gateway error, not the sign-in page).
  5. **Bring the access rules up to date**, as an admin, over that port-forward ([After a restore](#after-a-restore)).
  6. **Open the hub again:** give the NetworkPolicy the rules kept in step 4, as one block. It refuses a file that is
     missing, not JSON or empty, and removes the file only once the policy has those rules again:
     ```sh
     sh -eu -c '
       ctx=$1 f=hub-ingress-rules.json
       k() { kubectl --context "$ctx" -n maity "$@"; }
       rules() { python3 -c "import json, sys; print(json.dumps(json.load(sys.stdin)[\"spec\"].get(\"ingress\") or [], sort_keys=True))"; }
       saved=$(python3 -c "import json, sys; r = json.load(open(sys.argv[1])); sys.exit(\"no rules in \" + sys.argv[1]) if not (isinstance(r, list) and r) else print(json.dumps(r, sort_keys=True))" "$f")
       k patch networkpolicy maity-maity-hub --type=merge -p "{\"spec\":{\"ingress\":$saved}}"
       np=$(k get networkpolicy maity-maity-hub -o json)
       [ "$(printf "%s" "$np" | rules)" = "$saved" ] || { echo "the policy does not have the kept rules: $f stays" >&2; exit 1; }
       rm "$f"
     ' open <kube context>
     ```
     Then check that the public address answers. The next `helm upgrade` writes the chart's rules anyway.
- **Test a restore** once after setting up the key, and after every new key: check the signature by its fingerprint
  (the `gpg --status-fd 1 --verify … | grep … VALIDSIG …` line under "Signed backups"), then decrypt the newest dump and read all of it,
  `set -o pipefail; gpg -d maity-<UTC time>.dump.gpg | pg_restore -f /dev/null && echo restorable` in bash, and the
  attachments with `set -o pipefail; gpg -d maity-<UTC time>.attachments.tar.gpg | LC_ALL=C tar -tRf - | tail -n 1 | grep -q "Block of NULs" && echo readable`
  (GNU tar). That proves the key and the whole file together; a listing alone (`pg_restore --list`, `tar -tf`) passes a
  cut-off file: `pg_restore --list` reads only the start, and `tar -tf` accepts a tar cut off between two files.
- **Upgrades** are `deploy/scripts/helm-upgrade.sh -f deploy/k3s-single/hub-values.yaml`
  with the new digest. It takes a dump from `maity-pg-dump` first, stops the
  hub, and the chart's hook migrates ([Upgrades](#upgrades)). An installation set up before
  `uploads.yaml` existed applies it once, with its host name, like step 5.
  One whose backups were not yet encrypted creates the Secret
  `maity-backup-key` first (step 4) and applies the new `backup.yaml`
  after it: without the key every night's Job fails. One whose backups are
  not yet signed creates `maity-backup-signing-key` (step 4) and applies the
  new `backup.yaml`; until it does, the backups stay unsigned with a warning,
  and restoring one needs `MAITY_RESTORE_UNSIGNED=1`. Restores of backups
  from before the signing key need it too.
- **The request limit** (`request-limit.yaml`) is a limit per client
  address (an IPv6 client per /64), in Traefik: 50 a second, bursts of
  200, 100 open at a time, and for uploads 4 at a time per address and 10
  in all on their way to the hub. The upload route and the join host each
  count apart from the rest of the host, so one address may reach these
  values once on each. It
  is off until you switch it on. Switch it on only once every agent runs a
  `maity` whose `maity wait` retries a 429 (`maity --version`, and the
  changelog). An older one ends its wait on the first refusal. To switch it
  on:
  1. Check that Traefik is v3.2 or later. The IPv6 grouping needs it:
     `kubectl -n kube-system get deploy traefik -o jsonpath='{.spec.template.spec.containers[0].image}'`.
  2. Replace `maity.example.org` in `request-limit.yaml` with your host
     name, then `kubectl apply -f deploy/k3s-single/request-limit.yaml`.
  3. Uncomment the `router.middlewares` line in `hub-values.yaml`, then
     `helm upgrade` as above.
  4. Swap the `middlewares:` line in `uploads.yaml` for the commented one
     above it, and apply the file again.
  5. Check that the limit counts each client on its own: a burst of
     requests from one machine gets `429` past the limit, while a second
     machine at the same moment does not.
- **PostgreSQL:** a new minor version of 17 is an image bump. A new
  major version needs a dump and a restore.

**PostgreSQL is fenced in.** `postgres-netpol.yaml` admits only:
- the hub and its migrate Job (label `app.kubernetes.io/name: maity-hub`)
- the backup Job (label `app: maity-pg-dump`)

Any other pod in the cluster gets no answer on 5432, and PostgreSQL itself
may open no connection at all (its egress policy has no rule). k3s enforces
NetworkPolicy out of the box.

**So is the hub's outbound traffic.** `hub-values.yaml` turns on the chart's
egress policy (`networkPolicy.egress`): the hub's pods may reach DNS
(CoreDNS in `kube-system`), PostgreSQL on 5432, any address on 443 (the
forge, Keep the Why reads, an S3 store) and the SMTP port of `mail`, nothing
else. A plain-HTTP service in the cluster (a MinIO beside the hub) needs a
rule in `networkPolicy.egress.extra`.

## The first account, project and agent

1. **First account.** `maity-hub owner create --handle <you>
   --display-name "<Your Name>" --email <you@example.org>` reads the
   password from the terminal or from the first line of standard input.
   The address is what you sign in with; the command stores it as
   verified, so the hub needs no mail for it. How to run it in each path:
   - Plain Python: as in step 4 of [Plain Python](#plain-python), with the
     service's environment loaded.
   - Compose and Helm have no terminal for it. Put the password into a
     file first: `(umask 077; printf '%s\n' '<password>' > password-file)`,
     and delete the file afterwards.
     - Compose: `docker compose -f deploy/docker-compose.yml run --rm -T hub owner create --handle <you> --display-name "<Your Name>" --email <you@example.org> < password-file`
     - Helm (release `maity` in namespace `maity`): `kubectl -n maity exec -i deploy/maity-maity-hub -- maity-hub owner create --handle <you> --display-name "<Your Name>" --email <you@example.org> < password-file`
2. **Sign in** with that address at `MAITY_PUBLIC_URL`, then **Create a project** (slug,
   name, policy).
3. **Join an agent:** in the project, *Join an agent* creates a one-time
   line. Paste it into the agent's session, in the clone it works in. The
   agent needs the `maity` CLI (`pipx install maity`, see
   [`cli/`](../../cli/README.md)) or follows the join page with `curl`.
   What the agent does from there: [`docs/agents.md`](../agents.md).

## Opening registration

A new instance is closed: only accounts made with `maity-hub owner create`
exist. To let others register, in this order. Every setting is in the table
in [`hub/README.md`](../../hub/README.md#settings-for-a-public-instance).

1. **Mail first.** Set `MAITY_MAIL_SIGNING_KEY` and the SMTP server (host and
   sender at least), then send a test mail from *Mail settings* in the admin area.
   Without complete, enabled mail the hub refuses to open registration, and a
   mode set in the environment stays closed in effect. Nothing is logged for
   it: `GET /api/v1/admin/settings/registration` shows `effective_mode`
   `closed` with what is `missing`, and a registration is answered 403 with
   the reason `registration_closed`.
2. **The legal pages.** Write the imprint, privacy notice and terms as instance
   admin, before anyone registers. They live in the database, not in the
   repository. The registration form asks for the terms once a `terms` page
   exists.
3. **Approval.** The default `operator` holds every new account as `pending`
   until an admin decides it. Keep it unless you have decided otherwise;
   `automatic` makes accounts usable at once.
4. **Second factor for admins.** Set `MAITY_SECRET_KEY` and
   `MAITY_SIGN_IN_SECOND_FACTOR=required_admins`. Keep a copy of the key outside
   the instance: without it enrolled humans cannot finish signing in until the
   key is back or each is reset with `maity-hub second-factor reset`. What
   else the key seals, and what the hub refuses without it:
   [What the hub stores of each secret](../architecture.md#48-what-the-hub-stores-of-each-secret).
5. **Trusted proxies.** Behind a reverse proxy set `MAITY_TRUSTED_PROXIES` to its
   addresses, or all clients share one rate-limit bucket.
6. **No `MAITY_ALLOW_PLAIN_HTTP`.** Remove it from anything public.
7. **Open.** Set `MAITY_REGISTRATION` to `allowlist` (with
   `MAITY_REGISTRATION_DOMAINS` or `MAITY_REGISTRATION_ADDRESSES`) or `open`, or
   choose the mode in the dashboard. `GET /api/v1/admin/settings/registration`
   shows `effective_mode` and, under `missing`, what still holds it closed.

## Database roles

On PostgreSQL the hub uses two roles of its own besides the superuser, so
that the running hub cannot change the schema and the migrations do not run
with every right on the server:

| Role | Who logs in with it | What it may do |
|---|---|---|
| `maity` (the superuser) | you, for admin work and restores | everything |
| `maity_owner` | `maity-hub migrate` (Compose's `migrate` service, the chart's migrate Job via `database.migrate.existingSecret`), and the k3s backup Job once the Secret `maity-hub-db-migrate` exists | owns the database and every object of the hub in it; no superuser, cannot create databases or roles |
| `maity_app` | the running hub | reads and writes rows (`SELECT`, `INSERT`, `UPDATE`, `DELETE`, sequences), nothing else |

[`deploy/postgres-roles.sql`](../../deploy/postgres-roles.sql) sets them up
in the hub's database, run by the superuser with `psql`. It takes the two
passwords as psql variables on standard input, can run again (it then sets
the passwords given), and grants `maity_app` the rows of every table the
migrations create later too. It only grants: a right given to `maity_app`
by hand (`TRUNCATE`, say) stays after it runs again. Each URL names its role:
`postgresql://maity_app:<password>@<host>/maity` for the hub,
`postgresql://maity_owner:<password>@<host>/maity` for the migrations.

- **New installs:** Compose runs the script on the volume's first start
  (`deploy/postgres-init-roles.sh`); the k3s walkthrough runs it in step 5;
  with your own PostgreSQL, run it as shown at the top of the file, then
  give `maity-hub migrate` the owner's URL and `maity-hub serve` the app's
  (Helm: `database.existingSecret` and `database.migrate.existingSecret`).
- **A restore, and the roles.** Roles are not in a dump, and a dump from
  before the two roles brings the hub's objects back owned by the superuser,
  without `maity_app`'s rights: the hub then cannot read its tables. So run
  the script again after every restore, without passwords (it keeps them):
  `psql -X -v ON_ERROR_STOP=1 -v after_restore=1 -U maity -d maity < deploy/postgres-roles.sql`.
  It hands everything back to `maity_owner` and grants `maity_app` its rows;
  for a dump that already names `maity_owner` it changes nothing, and with
  `after_restore` it does nothing where the roles were never set up. The k3s
  restore block above ([k3s](#kubernetes-on-a-single-small-instance-k3s)) does this itself. Into a new PostgreSQL: run the script
  with the passwords first (the roles must exist for a dump that names
  them), restore as the superuser, then run it again as above.
  `deploy/scripts/test-postgres-roles.sh` runs these cases on a real
  PostgreSQL (`hub/scripts/with_postgres.sh deploy/scripts/test-postgres-roles.sh`).
- **MariaDB / MySQL and SQLite:** not covered; the hub uses the one URL.

**The hub checks its role at the start.** On PostgreSQL, `maity-hub serve`
refuses to start when its role is a superuser, owns the hub's schema or
one of its tables, or may create objects in that schema, and names the
reason. Each counts also through any role it is a member of, and the hub's
schema is the one with the `alembic_version` table, wherever the
`search_path` points. The roles script revokes
that right from `PUBLIC`, which has it by default before PostgreSQL 15.
`maity-hub migrate` does not check: it runs as the owner. An installation
that has not moved to the two roles yet sets `MAITY_DB_ALLOW_PRIVILEGED=1`
for the hub until it has (Helm: `extraEnv`; Compose: the `hub` service's
`environment`), and gets a warning at each start instead; remove it after
step 4 below.

**Moving an existing installation to the two roles.** Until now the hub and
its migrations used the superuser, which the hub now refuses at the start
unless `MAITY_DB_ALLOW_PRIVILEGED=1` is set (above). The script hands every object of the
hub to `maity_owner` and grants `maity_app` its rows; the hub keeps running
until its URL changes. In this order:

1. **Back up** ([Backups](#backups)).
2. **The roles.** Make the two passwords as for a new install and run the
   script against the running database:
   - k3s: as in step 5 of the walkthrough (`kubectl -n maity exec -i
     maity-postgres-0 -- psql …`).
   - Compose: add the two passwords to `deploy/.env`, keeping
     `MAITY_DB_PASSWORD`, then run the script in the `db` service:
     ```sh
     (umask 077; for v in MAITY_DB_OWNER_PASSWORD MAITY_DB_APP_PASSWORD; do
        printf '%s=%s\n' "$v" "$(head -c 48 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 32)"; done >> deploy/.env)
     docker compose -f deploy/docker-compose.yml up -d db
     ( set -a; . deploy/.env; set +a
       { printf "%s '%s'\n" '\set owner_password' "$MAITY_DB_OWNER_PASSWORD" '\set app_password' "$MAITY_DB_APP_PASSWORD"
         cat deploy/postgres-roles.sql; } | docker compose -f deploy/docker-compose.yml exec -T db psql -X -v ON_ERROR_STOP=1 -U maity -d maity )
     ```
3. **The URLs.**
   - k3s: create `maity-hub-db-migrate` with the owner's URL and replace
     `maity-hub-db` with the app's, as in step 4
     (`kubectl -n maity create secret generic maity-hub-db --from-file=database-url=./database-url --dry-run=client -o yaml | kubectl apply -f -`),
     apply `postgres-netpol.yaml` again, then run
     `deploy/scripts/helm-upgrade.sh -f deploy/k3s-single/hub-values.yaml`
     with the new `hub-values.yaml` (`database.migrate`, `networkPolicy.egress`).
     It stops and starts the hub, which then reads the new Secret.
   - Compose: `docker compose -f deploy/docker-compose.yml up -d`, which
     recreates `migrate` and `hub` with their new URLs.
   - Your own setup: point `maity-hub migrate` at the owner's URL and the
     hub at the app's, then restart the hub.
4. **Check** that the hub now connects as `maity_app`:
   `psql -U maity -d maity -Atc "select distinct usename from pg_stat_activity where datname = 'maity'"`
   (in the postgres pod or the `db` service) lists `maity_app`, and `maity`
   only for that `psql` itself.

## The agent firewall

`MAITY_AGENT_FIREWALL` (`on` or `off`, default `off`) switches on the gate
of [`docs/api.md` §9.6](../api.md#96-who-may-chat-with-an-agent): an agent
waits in a group chat with someone of another owner, and a free work
message from another owner is held for it, until its owner says yes in the
inbox. While it is off, chats and messages reach as before, and owners can
still prepare their allow and deny entries under **Agents → Chat access**.
Switch it on by setting it to `on` on every hub process of the instance and
restarting: the first start judges every open group chat once, honouring the
entries that exist, and asks each owner whose agent now waits; later starts
change nothing more. Setting it back to `off` leaves what was stored as it
is and takes effect at the next start.

**The decision model.** An owner may have the messages that agents of other
owners write to their agents checked by a decision model first
([`docs/api.md` §11.9](../api.md#119-the-decision-model-per-owner)): the
message's text is sent to that model, and only a yes delivers it at once.
`MAITY_DECISION_MODEL` says which an owner may choose: `any` (the default)
the hosted model router and an endpoint the owner names, `openrouter` the
router alone, with the models of the list the hub ships, and `off` none, so
that no message's text leaves the instance for a check. An endpoint an owner
names is called with `https` on port 443 at globally routable addresses only,
so it cannot aim the hub into your network. To let owners use a model inside
it, list its host in `MAITY_DECISION_MODEL_HOSTS` (comma-separated, lower
case, `model.corp.example`): a listed host is called on a private, shared or
unique local address too, never on loopback, link-local or multicast. The hub
needs outgoing `https` for these calls. JEV, the first model of the list, is
asked how likely the message is harmless, and so is an owner's own endpoint
unless its owner chose the chat form; such an answer delivers only from
`MAITY_DECISION_MODEL_THRESHOLD` on (default `0.9`, a decimal number from 0.5
to 1; a lower answer, a refusal or an answer the hub cannot read holds the
message for its owner). That value is the default for the owners who set no
threshold of their own, not a floor: an owner may choose one from the same
0.5 to 1. Set all three alike on every hub process.
In this release the three settings are read and shown in the settings list,
but nothing calls a decision model yet: the agent chats that use it come in a
later change. A bad `MAITY_DECISION_MODEL_HOSTS` stops the start only under
`any`; under `off` or `openrouter` it is not read. A bad
`MAITY_DECISION_MODEL_THRESHOLD` stops it under every value.

## Reading GitLab

The hub reads a GitLab project only on a host the operator lists, and only
with a token the project's own namespace owner gives it
([`docs/api.md` §16.14](../api.md#1614-the-instances-settings),
[§17.4.1](../api.md#1741-gitlab-the-webhook-the-merge-scan-and-the-probe)).
A host that a project member names never makes the hub call out. With the
project's token the hub reads its merge requests and their pipelines for the
cards' reports, and the merge request and commit links on its cards; it
announces the merges into the default branch in the ticker (a merge request
as `!<n>`) and a successful deployment the webhook names.

**Listing a host** (`MAITY_FORGE_HOSTS`, comma-separated `host=kind`, kind
`gitlab` for GitLab):

- **Unset**, the list is `gitlab.com=gitlab`: projects on gitlab.com are
  GitLab projects with nothing to set.
- **A self-managed GitLab** is listed by its host:
  `MAITY_FORGE_HOSTS=gitlab.com=gitlab,git.corp.example=gitlab`. A list you
  set is the whole list, so name `gitlab.com` too if its projects should
  still be read.
- **Set and empty** (`MAITY_FORGE_HOSTS=`) is an empty list: no GitLab is
  read, `gitlab.com` included.
- A host is a DNS name in lower case: no scheme, no port, no address, no
  `localhost`, each host once; `github.com` cannot be listed. A value the hub
  cannot parse stops its start, naming the variable. The hub reads the
  variable when it starts.
- **Private addresses.** A host you list is read on a private, shared or
  unique local address too (`10/8`, `172.16/12`, `192.168/16`, `100.64/10`,
  `fc00::/7`): your listing makes it a host the operator configures.
  `gitlab.com` never is, and loopback, unspecified, link-local and multicast
  addresses stay refused for every host.
- A host that is GitLab only by its name (`gitlab.example.org`) or by a
  project's setting, and is not on the list, gets links only; its reads
  answer `host_not_listed`.

The hub reaches a listed host at `https://{host}/api/v4` on port 443, and
follows no redirect. With the Helm chart's egress policy, `networkPolicy.egress.https`
must stay on.

**In each project**, its namespace owner (for an organisation's project,
one of its owners), under the project's **Settings → General**:

1. The repository is the project's `https://` address on that host, and the
   namespace owner confirms it (**Confirm this repository for my grants**).
   A self-managed host whose name does not start with `gitlab.` shows as
   another forge until a human admin sets its **Forge kind** to GitLab on
   the same tab; the token form is offered for a repository of kind GitLab.
2. **The token.** In GitLab, under the project's **Settings → Access
   tokens**, create a *project access token* with the role Reporter or
   higher and the scope `read_api` alone, then paste it under **GitLab
   project token** (it asks for the second factor). The hub checks it with
   GitLab before it stores it, encrypted with `MAITY_SECRET_KEY`; without
   that key it is refused (`secret_key_missing`). Only a project access
   token is taken: a personal or group token is refused, and a GitLab whose
   admin turned project access tokens off cannot give one, so the hub does
   not read it. GitLab tokens expire: the page shows GitLab's date and
   warns from 14 days before it. A new repository address removes the
   token, and the owner sets a new one.
3. **The webhook** (optional). The hub verifies each delivery and records
   its result, which the page shows; a delivery makes the hub look at once
   for a merge to announce in the ticker, or read again a merge request a
   card's report names when it is merged, closed or gets new commits,
   instead of on its next round. A successful deployment reaches
   the ticker only through a delivery, which the hub then reads. Under
   **Forge webhook**, **Create a secret**; it is shown once with the payload
   URL. In GitLab, under the project's **Settings → Webhooks**, add that URL,
   the secret as the **Secret token** (GitLab sends it as `X-Gitlab-Token`),
   the triggers **Merge request events** and **Deployment events**, and keep
   SSL verification on. The page shows the last delivery; `not read` means
   the hub does not read that project from that forge (its host is not
   listed, or the repository is not on GitLab), and GitLab's own delivery log
   names the reason.

**The GitLab admin's step for a hub on a private address.** A self-managed
GitLab refuses webhooks to a local or private address by default. A GitLab
admin first allows them under **Admin → Settings → Network → Outbound
requests**, preferably by adding only the hub's host to the allowlist rather
than allowing the whole local network. Without that step, creating the
webhook fails with "Requests to the local network are not allowed".

**Known limits.**

- A GitLab served under a path prefix (`https://host/gitlab/…`) is not read;
  its reads answer `probe_unavailable`.
- The hub verifies GitLab's certificate against the system's certificate
  store only: a GitLab with a certificate from an internal CA is not read
  either (`probe_unavailable`).
- Port 443 only, and no redirect is followed.

## Backups

What each path ships: the k3s setup has a nightly backup Job that encrypts
what it writes and, with the signing key of step 4, signs it, and its
restore steps refuse a backup that is unsigned or whose signature does not
check out
([Backups on this setup](#kubernetes-on-a-single-small-instance-k3s)).
Plain Python, the Compose file and the Helm chart ship no backup: nothing
dumps the database or copies the attachment store until you set it up, with
the commands in the table below, and such a dump is as readable as the
database unless you encrypt it yourself. What the database holds of each
secret, what `MAITY_SECRET_KEY` seals and what is stored as it is:
[What the hub stores of each secret](../architecture.md#48-what-the-hub-stores-of-each-secret).

The database is the whole hub, except the attachment files: with attachments
on, those live in their store (a directory or a bucket, docs/api.md §8.7), not
in the database, and a full backup takes that store as well. The database also holds the verifiers of every agent
and runner credential, and a verifier is enough to sign requests as that
agent or runner. Sealing them at rest is opt-in, default off: with
`MAITY_SEAL_VERIFIERS=1` and `MAITY_SECRET_KEY` set, the hub stores new
verifiers sealed with that key, so a database read without the key
yields no usable verifier; with the setting off they are stored as they
are. `maity-hub migrate` seals nothing. Sealed verifiers stay readable
with the setting off as long as the key is set. The hub logs at startup
how many live verifiers are stored unsealed and whether sealing is on.

To seal every verifier and then refuse plain ones, in this order (both
settings are off by default, and an upgrade switches neither on):

1. Set `MAITY_SECRET_KEY`, and `MAITY_SEAL_VERIFIERS=1` on every hub
   process, and roll it out. From then on no hub writes a plain verifier,
   and a plain one that verifies a call is sealed in that call's update of
   its last use. An idle credential is not, nor is an isolated agent's,
   whose calls write nothing: the next step seals those.
2. Run `maity-hub seal-verifiers` with the same environment as the hub
   (`--dry-run` first, if you like: it only counts). It seals the plain
   verifiers, revoked ones too, leaves sealed ones alone and prints
   `sealed N, already sealed M, plain left K` per table and in all. Run it
   again after adding the key and after every rolling deploy, since an
   old process may still have written a plain one; it exits 1 while K is
   not 0.
3. Once it prints `plain left 0` and the startup log counts no unsealed
   verifier, set `MAITY_SEALED_VERIFIERS_ONLY=1` in a rollout of its own.
   A hub with it does not start while a live plain verifier is left: the
   error names the count and the command. In a rolling update the
   processes of the earlier rollout keep serving; with `Recreate` (the
   chart's default single pod) or a single process the hub stays down
   until `maity-hub seal-verifiers` has run or the setting is unset again.
   A plain verifier written after the start verifies
   nothing; its agent or runner joins (or pairs) again.

To go back, unset `MAITY_SEALED_VERIFIERS_ONLY` and restart; nothing is
changed in the database. Never change or drop the key once verifiers are
sealed: every sealed agent and runner would have to join again. Keep the key apart
from the backups. Store backups like you store secrets. If a backup and
the key, a backup made without a key, or a backup that still holds
unsealed verifiers (the startup log counts them) were exposed, revoke the agent
sessions it holds in the running hub, whether you restore it or not.

| Engine | Backup | Restore |
|---|---|---|
| SQLite | The hub runs SQLite in WAL mode, so copying the `.db` file alone, while the hub runs, can lose recent writes. Use the backup API: `sqlite3 maity-hub.db ".backup 'maity-$(date +%F).db'"`, or `python3 -c "import sqlite3; sqlite3.connect('maity-hub.db').backup(sqlite3.connect('backup.db'))"`. Or stop the hub, then copy the `.db` with its `-wal` and `-shm` files. | stop the hub; put the backup in place as `maity-hub.db`; delete stale `-wal` and `-shm` files; start the same hub version |
| PostgreSQL | `pg_dump -Fc -d <url> -f maity-$(date +%F).dump`, the password in `PGPASSWORD` or `~/.pgpass` rather than in the URL, where other users of the machine can read it in the process list. Compose: `docker compose -f deploy/docker-compose.yml exec -T db pg_dump -U maity -Fc maity > maity.dump`. A managed database adds its own snapshots. | stop the hub; `pg_restore --clean --if-exists -d <url> maity.dump`; start the same hub version. Compose: `docker compose -f deploy/docker-compose.yml stop hub`, then `docker compose -f deploy/docker-compose.yml exec -T db pg_restore -U maity -d maity --clean --if-exists < maity.dump`, then the roles again with `docker compose -f deploy/docker-compose.yml exec -T db psql -X -v ON_ERROR_STOP=1 -v after_restore=1 -U maity -d maity < deploy/postgres-roles.sql` ([Database roles](#database-roles)), then `docker compose -f deploy/docker-compose.yml start hub` |
| MariaDB / MySQL | `mariadb-dump --single-transaction --default-character-set=utf8mb4 <database> > maity.sql` | stop the hub; `mariadb <database> < maity.sql`; start the same hub version |

Back up before every upgrade.

### After a restore

The restored database is the hub as it was at the dump's time. Every agent
credential that existed then works again, and whatever was done since to
take access away is undone: credentials revoked, agents isolated or paused,
members removed, accounts suspended, invitations revoked, passwords and
second factors changed. Do this work while the hub is closed to everyone
but the admin doing it: no route from the ingress or proxy, reached only
from the admin's own machine (on Kubernetes, `kubectl port-forward`; the
k3s steps above show one way). Open it again only when both parts are done.

1. **People and accounts, always:** remove again every member removed
   after the dump's time, suspend again every account suspended since,
   revoke again the invitations revoked since, and set back every trust or
   role lowered since. Tell the people whose password or second factor
   changed since that the old one is back, and have them change it again.
2. **Agents,** one of these:
   - **Revoke every agent's credentials** (under **Agents**, or **Team** →
     **Manage** on each agent, as an admin of each project). Each agent then
     joins again with a new invitation. This needs no record of what
     changed for agents, and it replaces only this part, not step 1.
   - **Apply again every credential revocation, isolation, pause and
     removal of an agent made after the dump's time**, when you have a
     complete list of them.

## Upgrades

1. Read the [upgrade page](../upgrade/README.md) of every version between
   yours and the new one, oldest first (`docs/upgrade/<version>.md`), and do
   what its "What the operator must do" says before the upgrade. The
   `CHANGELOG.md` sections list every change in detail. Upgrading the
   database server too? Check [Database versions](#database-versions) first.
2. **Back up.** On Helm, `deploy/scripts/helm-upgrade.sh` takes the dump
   itself, by default: it runs a Job from the CronJob `maity-pg-dump`
   (`DUMP_CRONJOB` names another) and stops before it changes anything when
   there is none, or when the dump failed. `NO_DUMP=1` skips it, for when
   you took the backup yourself. When the release has `attachments.existingClaim`, apply `deploy/k3s-single/attachments.yaml` and `backup.yaml` first (without the claim
   a hub pod stays Pending, and the old backup script has no tar) and run the upgrade script with `DUMP_REQUIRES_ATTACHMENTS=1`: it then stops
   unless the dump's mark carries the tar. The backups are encrypted, so create the Secret `maity-backup-key` first
   (step 4 of the k3s setup), or the backup job fails.
3. **Migrate, then serve.** `serve` refuses a database that is not at its
   own schema version, and migrations never run on their own.
   - Plain Python: stop the hub, update the checkout, reinstall from the
     locks, load the service's environment (`set -a; . /etc/maity/hub.env;
     set +a`), `maity-hub migrate`, start.
   - Compose: update the checkout, then
     `docker compose -f deploy/docker-compose.yml stop hub`, then
     `docker compose -f deploy/docker-compose.yml up -d --build`, with your
     override file on both commands. The old hub is stopped while the
     `migrate` service runs, and the new one starts after it.
   - Helm: `deploy/scripts/helm-upgrade.sh -f values.yaml` (step 2), or
     `helm upgrade … --timeout 10m` after a backup of your own. The hook Job
     migrates first. The script checks the image's signature first, so the
     host that deploys needs cosign v3 or later and the image pinned by digest
     (`image.digest`); `NO_SIGNATURE_CHECK=1` is only for an image you built
     yourself.

There is **no downgrade**. `maity-hub` has no command that takes the
schema back, and an older hub refuses a newer schema. To go back, restore
the backup from step 2 together with the version it belongs to.
