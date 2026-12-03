#!/usr/bin/env bash
set -euo pipefail

# Prépare le dépôt GitHub après `gh auth login`.
# Usage :
#   bash scripts/setup-github.sh [repo]
# Variables :
#   REPO_VISIBILITY=public|private (défaut: public, requis pour les runners ARM64 gratuits)
#   GITHUB_KEY=~/.ssh/id_ed25519_github_jarvis

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO="${1:-jarvis}"
VISIBILITY="${REPO_VISIBILITY:-public}"
KEY="${GITHUB_KEY:-$HOME/.ssh/id_ed25519_github_jarvis}"

command -v gh >/dev/null || { echo "gh absent" >&2; exit 1; }
gh auth status >/dev/null 2>&1 || {
  echo "Authentifie d'abord GitHub : gh auth login --hostname github.com --git-protocol ssh --web" >&2
  exit 2
}
command -v ssh-keygen >/dev/null || { echo "ssh-keygen absent" >&2; exit 1; }

if [ ! -f "$KEY" ]; then
  ssh-keygen -t ed25519 -C "jarvis-github-$(hostname)" -f "$KEY" -N ""
fi
chmod 600 "$KEY" 2>/dev/null || true
chmod 644 "$KEY.pub" 2>/dev/null || true

if ! grep -q '^Host github.com$' "$HOME/.ssh/config" 2>/dev/null; then
  cat >> "$HOME/.ssh/config" <<EOF

Host github.com
    HostName github.com
    User git
    IdentityFile $KEY
    IdentitiesOnly yes
EOF
fi
ssh-keyscan -H github.com >> "$HOME/.ssh/known_hosts" 2>/dev/null || true
sort -u "$HOME/.ssh/known_hosts" -o "$HOME/.ssh/known_hosts" 2>/dev/null || true

TITLE="jarvis-$(hostname)"
if ! gh ssh-key list 2>/dev/null | grep -q "$(awk '{print $2}' "$KEY.pub")"; then
  gh ssh-key add "$KEY.pub" --title "$TITLE" || {
    echo "Ajout de clé refusé. Essaie : gh auth refresh -h github.com -s admin:public_key" >&2
    exit 3
  }
fi

if [ ! -d "$ROOT/.git" ]; then
  git -C "$ROOT" init -b main
fi

LOGIN="$(gh api user --jq .login)"
NAME="$(gh api user --jq '.name // .login')"
EMAIL="$(gh api user --jq '.email // empty')"
if [ -z "$EMAIL" ]; then EMAIL="${LOGIN}@users.noreply.github.com"; fi
git -C "$ROOT" config user.name "$NAME"
git -C "$ROOT" config user.email "$EMAIL"

if ! git -C "$ROOT" rev-parse --verify HEAD >/dev/null 2>&1; then
  git -C "$ROOT" add -A
  git -C "$ROOT" commit -m "Jarvis 0.2.75 API-only"
fi

if git -C "$ROOT" remote get-url origin >/dev/null 2>&1; then
  git -C "$ROOT" push -u origin main
else
  gh repo create "$LOGIN/$REPO" "--$VISIBILITY" --source "$ROOT" --remote origin --push
fi

echo
echo "Dépôt : https://github.com/$LOGIN/$REPO"
echo "Clé publique :"
cat "$KEY.pub"
echo
echo "Lance ensuite :"
echo "  GitHub → Actions → Build APK → Run workflow"
echo "  GitHub → Actions → Build TUI → Run workflow"
