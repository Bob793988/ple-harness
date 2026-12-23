#!/usr/bin/env bash
# Provisions the PLE eval VM (Debian 12 / Ubuntu 22+, x86_64). Idempotent:
# every step checks before it acts, so re-running is safe and cheap.
# Run with sudo from a normal user:  sudo bash scripts/setup_vm.sh
# See dev-results/vm_runbook.md for the surrounding procedure.
set -euo pipefail

fail() { echo "SETUP FAIL: $1" >&2; exit 1; }
[ "$(uname -m)" = "x86_64" ] || fail "needs an x86_64 VM."
[ "$(id -u)" = "0" ] || fail "run with sudo: sudo bash scripts/setup_vm.sh"
USER_NAME=${SUDO_USER:-}
[ -n "$USER_NAME" ] && [ "$USER_NAME" != "root" ] || {
  fail "run via sudo from a normal user (SUDO_USER unset for root logins)."
}
id -u "$USER_NAME" >/dev/null || fail "no such user: $USER_NAME"
[ -r /etc/os-release ] || fail "unknown OS."
. /etc/os-release
case "${ID:-}" in
  debian|ubuntu) : ;;
  *) fail "supports Debian or Ubuntu only, got ${ID:-?}." ;;
esac

# 1. Docker Engine from Docker's apt repository, plus git and tmux (a plain
# Debian image ships without them) (skipped when already present)
if ! command -v docker >/dev/null 2>&1; then
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq ca-certificates curl git tmux
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL "https://download.docker.com/linux/${ID}/gpg" \
    -o /etc/apt/keyrings/docker.asc
  echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/${ID} ${VERSION_CODENAME} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
    docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
systemctl is-active --quiet docker || systemctl start docker
getent group docker >/dev/null || groupadd docker
getent group docker | grep -qw "$USER_NAME" || usermod -aG docker "$USER_NAME"
command -v git >/dev/null 2>&1 || DEBIAN_FRONTEND=noninteractive apt-get install -y -qq git
command -v tmux >/dev/null 2>&1 || DEBIAN_FRONTEND=noninteractive apt-get install -y -qq tmux
docker compose version >/dev/null 2>&1 || DEBIAN_FRONTEND=noninteractive apt-get install -y -qq docker-compose-plugin
echo "docker: $(docker --version); compose: $(docker compose version --short 2>/dev/null || echo missing)"

# 2. uv, user-local (skipped when present)
sudo -u "$USER_NAME" bash -c '
  command -v uv >/dev/null 2>&1 || curl -LsSf https://astral.sh/uv/install.sh | sh
'

# 3. Harbor 0.20.0 + websockets via uv tool (skipped when present)
sudo -u "$USER_NAME" bash -lc '
  export PATH="$HOME/.local/bin:$PATH"
  command -v harbor >/dev/null 2>&1 || \
    uv tool install harbor==0.20.0 --with websockets
  harbor --version
'

# 4. The two repos, as public clones (no GitHub credentials on the VM)
sudo -u "$USER_NAME" bash -c '
  [ -d "$HOME/ple" ] || \
    git clone --depth 1 https://github.com/google-research/ple "$HOME/ple"
  [ -d "$HOME/ple-harness" ] || \
    git clone https://github.com/Bob793988/ple-harness "$HOME/ple-harness"
'
echo "repos: ~/ple and ~/ple-harness present"

# 5. ~/ple-local.env template (first boot only; an existing file wins)
HOME_DIR=$(getent passwd "$USER_NAME" | cut -d: -f6)
if [ ! -f "$HOME_DIR/ple-local.env" ]; then
  cat > "$HOME_DIR/ple-local.env" <<TPL
# PLE eval environment on this VM. Fill in MODEL_PROXY_KEY, then keep the
# file out of git (the harness .gitignore already excludes *.env).
# Vertex credentials come from the attached service account through the
# metadata server: no key file, no gcloud auth application-default login.
VERTEXAI_PROJECT=ple-harness-518306
MODEL_PROXY_KEY=<run: openssl rand -hex 24, paste the output>
# The proxy listens on 0.0.0.0 and the task containers reach it through the
# default bridge gateway; verify with the smoke test in vm_runbook.md step 2.
MODEL_PROXY_URL=http://172.17.0.1:4000
# HF_TOKEN=<token with access to google/physical-engineerings-last-exam>
TPL
  chown "$USER_NAME":"$USER_NAME" "$HOME_DIR/ple-local.env"
  chmod 600 "$HOME_DIR/ple-local.env"
fi
echo "env template: $HOME_DIR/ple-local.env"

echo "SETUP OK - next: vm_runbook.md step 2 (smoke test + preflight)."
