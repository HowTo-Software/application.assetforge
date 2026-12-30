#!/usr/bin/env bash
# Prepares the AssetForge host for releases from GitHub, or updates the deploy files on it. Run from a reviewed checkout, as root:
#   sudo deployment/release/setup-host.sh --key deploy-key.pub --from <build machine> --bind <this host> --proxy <HTTPS proxy> --database <SQL Server host> --sql-cert <file>
# It keeps existing settings, writes ~/assetforge-setup/create-database.sql for the database host, and starts nothing.
set -Eeuo pipefail
trap 'echo "STOPPED at line $LINENO: $BASH_COMMAND" >&2' ERR
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
die() { echo "$*" >&2; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"
KEY= FROM= BIND= PROXY= DATABASE= SQL_CERT=
while [[ $# -gt 0 ]]; do
  case "$1" in
    --key) KEY="${2:?}" ;; --from) FROM="${2:?}" ;; --bind) BIND="${2:?}" ;; --proxy) PROXY="${2:?}" ;; --database) DATABASE="${2:?}" ;; --sql-cert) SQL_CERT="${2:?}" ;;
    *) die "Unknown option: $1" ;;
  esac
  shift 2
done
ADDRESS='^[0-9]{1,3}(\.[0-9]{1,3}){3}$'
[[ $EUID -eq 0 ]] || die "Run with sudo."
[[ -f "$KEY" && -f "$SQL_CERT" && "$FROM" =~ $ADDRESS && "$BIND" =~ $ADDRESS && "$PROXY" =~ $ADDRESS && "$DATABASE" =~ $ADDRESS ]] || die "All six options are required."
PUBLIC=$(tr -d '\r' < "$KEY")
[[ "$PUBLIC" =~ ^ssh-ed25519\ [A-Za-z0-9+/=]+(\ [A-Za-z0-9@._-]+)?$ ]] || die "$KEY is not an ed25519 public key."
openssl x509 -in "$SQL_CERT" -noout -checkend 2592000 >/dev/null || die "$SQL_CERT is not a certificate valid for another 30 days."
[[ "$(openssl x509 -in "$SQL_CERT" -noout -checkip "$DATABASE")" == *"does match"* ]] || die "$SQL_CERT is not the certificate of $DATABASE."
docker compose version >/dev/null || die "Docker Compose is missing."

ACCOUNT=assetforge-deploy CONFIG=/etc/assetforge/deploy.env
umask 077
id "$ACCOUNT" >/dev/null 2>&1 || useradd --system --create-home --home-dir "/home/$ACCOUNT" --shell /bin/bash "$ACCOUNT"
usermod --append --groups docker "$ACCOUNT"
install -d -m 0755 /opt/assetforge-deploy /etc/assetforge
install -d -o "$ACCOUNT" -g "$ACCOUNT" -m 0750 /var/lib/assetforge-deploy
install -m 0755 "$HERE/assetforge-deploy" /opt/assetforge-deploy/assetforge-deploy
install -m 0644 "$HERE/compose.yml" /opt/assetforge-deploy/compose.yml
install -m 0644 "$SQL_CERT" /etc/assetforge/sql-server.pem
if [[ ! -e $CONFIG ]]; then
  cat > "$CONFIG" <<EOF
ASSETFORGE_BIND=$BIND
ASSETFORGE_PORT=8000
ASSETFORGE_PROXY=$PROXY
ASSETFORGE_DB_HOST=$DATABASE
ASSETFORGE_DB_PASSWORD=Aa1$(openssl rand -hex 24)
ASSETFORGE_SECRET_KEY=$(openssl rand -hex 32)
ASSETFORGE_ADMIN_USERNAME=admin
ASSETFORGE_ADMIN_PASSWORD=Aa1$(openssl rand -hex 12)
ASSETFORGE_ENROLLMENT_TOKEN_CPU=enr_$(openssl rand -hex 24)
ASSETFORGE_LLM_GATEWAY_URL=
ASSETFORGE_LLM_GATEWAY_KEY=
ASSETFORGE_MEMORY_NETWORK=
EOF
  echo "Settings created. The first admin password is ASSETFORGE_ADMIN_PASSWORD in $CONFIG."
fi
chown "root:$ACCOUNT" "$CONFIG"; chmod 0640 "$CONFIG"
install -d -o root -g "$ACCOUNT" -m 0750 "/home/$ACCOUNT/.ssh"
echo "restrict,from=\"$FROM\",command=\"/opt/assetforge-deploy/assetforge-deploy\" $PUBLIC" > "/home/$ACCOUNT/.ssh/authorized_keys"
chown "root:$ACCOUNT" "/home/$ACCOUNT/.ssh/authorized_keys"; chmod 0640 "/home/$ACCOUNT/.ssh/authorized_keys"

OWNER="${SUDO_USER:-root}"
OUT="$(getent passwd "$OWNER" | cut -d: -f6)/assetforge-setup"
install -d -o "$OWNER" -m 0700 "$OUT"
sed "s/CHANGE-THIS-PASSWORD/$(sed -n 's/^ASSETFORGE_DB_PASSWORD=//p' "$CONFIG")/" "$HERE/../../scripts/db/create_assetforge_db.sql" > "$OUT/create-database.sql"
chown "$OWNER" "$OUT/create-database.sql"
echo "Ready. Next: run $OUT/create-database.sql on the database host, then delete it."
