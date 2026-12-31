#!/usr/bin/env bash
# Connects a NAS folder, read-only, to the production release, for "Import from a NAS folder" in Hank Assets. Run from a reviewed checkout, as root:
#   sudo deployment/release/add-nas-source.sh <name> <//nas/share[/folder] | nas:/export[/folder]>
# //nas/share is SMB and asks for a NAS user and password, kept in /etc/assetforge/nas-<name>.credentials (root only); nas:/export is NFS.
# It mounts the folder at /mnt/assetforge-sources/<name> (also in /etc/fstab), installs the deploy files of this checkout, adds the
# source to deploy.env and restarts only the API. If any step fails, everything goes back to how it was. Safe to run again.
set -Eeuo pipefail
trap 'echo "STOPPED at line $LINENO: $BASH_COMMAND" >&2' ERR
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
die() { echo "$*" >&2; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"
FILES=/opt/assetforge-deploy STATE=/var/lib/assetforge-deploy CONFIG=/etc/assetforge/deploy.env
API_UID=10001  # the user of the API image

[[ $# -eq 2 ]] || die "Usage: add-nas-source.sh <name> <//nas/share[/folder] | nas:/export[/folder]>"
NAME=$1 SHARE=${2%/}
[[ $EUID -eq 0 ]] || die "Run with sudo."
[[ "$NAME" =~ ^[a-z0-9][a-z0-9-]{0,30}$ ]] || die "The name takes lowercase letters, digits and -."
SMB='^//[A-Za-z0-9._-]+/[^/#\]+(/[^#\]+)?$' NFS='^[A-Za-z0-9._-]+:/[^#\]+$'
if [[ "$SHARE" =~ $SMB ]]; then TYPE=cifs PACKAGE=cifs-utils
elif [[ "$SHARE" =~ $NFS ]]; then TYPE=nfs PACKAGE=nfs-common
else die "Expected //nas/share[/folder] or nas:/export[/folder], got $SHARE"; fi
[[ -r "$CONFIG" && -s "$STATE/current.env" ]] || die "No AssetForge release runs on this host. Run setup.ps1 and deploy first."

POINT=/mnt/assetforge-sources/$NAME CREDENTIALS=/etc/assetforge/nas-$NAME.credentials
umask 077
WORK=$(mktemp -d)
CHANGED= DONE=
compose() {
  docker compose -p assetforge --project-directory "$FILES" --env-file "$CONFIG" --env-file "$STATE/current.env" -f "$FILES/compose.yml" "$@" </dev/null
}
start_api() { compose up -d --no-deps --no-build --pull never --wait --wait-timeout 300 api; }
finish() {
  trap - ERR
  set +e
  if [[ -n "$CHANGED" && -z "$DONE" ]]; then
    echo "Failed. Putting everything back." >&2
    mountpoint -q "$POINT" && umount "$POINT"
    cat "$WORK/fstab" > /etc/fstab
    systemctl daemon-reload
    if [[ -e "$WORK/credentials" ]]; then cat "$WORK/credentials" > "$CREDENTIALS"; else rm -f "$CREDENTIALS"; fi
    [[ -n "$WAS_MOUNTED" ]] && mount "$POINT"
    cat "$WORK/deploy.env" > "$CONFIG"
    install -m 0755 "$WORK/assetforge-deploy" "$FILES/assetforge-deploy"
    install -m 0644 "$WORK/compose.yml" "$FILES/compose.yml"
    if [[ "$CHANGED" == api ]]; then start_api || echo "The API did not start again. This host needs a person." >&2; fi
  fi
  rm -rf -- "$WORK"
}
trap finish EXIT

exec 9>> "$STATE/lock"
flock -w 900 9 || die "A deploy is still running."
if ! command -v "mount.$TYPE" >/dev/null; then
  echo "Installing $PACKAGE"
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "$PACKAGE" >/dev/null
fi

if [[ $TYPE == cifs ]]; then
  KEEP=; [[ ! -e "$CREDENTIALS" ]] || KEEP=" (Enter keeps the saved one)"
  read -rp "NAS user$KEEP: " NAS_USER
  if [[ -n "$NAS_USER" ]]; then
    read -rsp "NAS password: " NAS_PASSWORD; echo
    DOMAIN=; [[ "$NAS_USER" != *\\* ]] || { DOMAIN=${NAS_USER%%\\*}; NAS_USER=${NAS_USER#*\\}; }
    printf 'username=%s\npassword=%s\n%s' "$NAS_USER" "$NAS_PASSWORD" "${DOMAIN:+domain=$DOMAIN$'\n'}" > "$WORK/new-credentials"
    unset NAS_PASSWORD
  elif [[ -z "$KEEP" ]]; then die "A NAS user is required."; fi
fi

cp /etc/fstab "$WORK/fstab"
cp "$CONFIG" "$WORK/deploy.env"
cp "$FILES/assetforge-deploy" "$FILES/compose.yml" "$WORK/"
[[ ! -e "$CREDENTIALS" ]] || cp "$CREDENTIALS" "$WORK/credentials"
WAS_MOUNTED=; ! mountpoint -q "$POINT" || WAS_MOUNTED=yes
CHANGED=files

echo "1/3 Mounting $SHARE at $POINT"
[[ ! -e "$WORK/new-credentials" ]] || install -m 0600 "$WORK/new-credentials" "$CREDENTIALS"
OPTIONS=ro,soft,nosuid,nodev,noexec,nofail,_netdev
if [[ $TYPE == cifs ]]; then OPTIONS+=",credentials=$CREDENTIALS,uid=$API_UID,gid=$API_UID,file_mode=0444,dir_mode=0555"
else OPTIONS+=",timeo=100,retrans=3"; fi
install -d -m 0755 /mnt/assetforge-sources
[[ -n "$WAS_MOUNTED" ]] || install -d -m 0755 "$POINT"
{ awk -v point="$POINT" '$2 != point' "$WORK/fstab"; echo "${SHARE// /\\040} $POINT $TYPE $OPTIONS 0 0"; } > "$WORK/new-fstab"
[[ -z "$WAS_MOUNTED" ]] || umount "$POINT"
cat "$WORK/new-fstab" > /etc/fstab
systemctl daemon-reload
mount "$POINT"
[[ -n "$(setpriv --reuid $API_UID --regid $API_UID --clear-groups ls -A "$POINT")" ]] || die "$SHARE is empty, or the API may not read it."

echo "2/3 Adding the source to the release"
install -m 0755 "$HERE/assetforge-deploy" "$FILES/assetforge-deploy"
install -m 0644 "$HERE/compose.yml" "$FILES/compose.yml"
SOURCES=$(sed -n 's/^ASSETFORGE_IMPORT_SOURCES=//p' "$CONFIG" | tail -n 1 | tr ',' '\n' | { grep -v -e "^$NAME=" -e '^$' || true; } | paste -sd, -)
{ grep -v '^ASSETFORGE_IMPORT_SOURCES=' "$WORK/deploy.env"; echo "ASSETFORGE_IMPORT_SOURCES=${SOURCES:+$SOURCES,}$NAME=/data/sources/$NAME"; } > "$WORK/new-deploy.env"
cat "$WORK/new-deploy.env" > "$CONFIG"  # keeps its owner and mode

echo "3/3 Restarting the API"
CHANGED=api
start_api
[[ -n "$(compose exec -T api ls -A "/data/sources/$NAME")" ]] || die "The API does not see the folder."
DONE=yes
echo "Ready. Hank Assets -> Import from a NAS folder -> $NAME"
