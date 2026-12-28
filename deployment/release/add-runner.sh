#!/usr/bin/env bash
# Lets the build machine take jobs from this repository and registers its runner. Safe to run again.
#   sudo bash add-runner.sh
set -Eeuo pipefail
trap 'echo "FAILED at line $LINENO: $BASH_COMMAND" >&2' ERR
export PATH=/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin
[[ $EUID -eq 0 ]] || { echo "Run with sudo." >&2; exit 1; }
NODE_DIR=/opt/stacks/build-node HELPER=/usr/local/sbin/register-ci-runner RUNNER_DIR=/opt/stacks/github-runner
REPO=application.assetforge

# edit <file> <text to find once> <replacement>: prints the edited file, or the file as it is when the repository is already there
edit() {
  if grep -qF -- "$REPO" "$1"; then cat "$1"; return; fi
  [[ $(grep -cF -- "$2" "$1") == 1 ]] || { echo "$1 is not the expected version. Nothing was changed." >&2; return 1; }
  sed "s/${2//./\\.}/$3/" "$1"
}
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
edit "$NODE_DIR/job-gate.sh" "application.panel-ptero) BRANCH=master" "application.panel-ptero|$REPO) BRANCH=master" > "$TMP/job-gate.sh"
edit "$HELPER" "REPOS=(" "REPOS=($REPO " > "$TMP/register-ci-runner"
bash -n "$TMP/job-gate.sh"
bash -n "$TMP/register-ci-runner"

echo "1/2 Job gate: accept only pushes to and manual runs of master in $REPO"
install -m 0755 "$TMP/job-gate.sh" "$NODE_DIR/job-gate.sh"
install -m 0755 "$TMP/register-ci-runner" "$HELPER"
install -m 0755 "$TMP/job-gate.sh" "$TMP/register-ci-runner" "$NODE_DIR/files/"
rm -rf "$TMP"

echo "2/2 Runner"
if [[ -e "$RUNNER_DIR/$REPO/.runner" ]]; then
  echo "Already registered."
  systemctl enable --now "ci-runner@$REPO.service"
else
  exec "$HELPER" "$REPO"
fi
