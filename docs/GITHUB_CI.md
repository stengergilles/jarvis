# GitHub — builds APK et TUI

## 1. Authentification GitHub

`gh` est installé. Authentifie le compte :

```bash
gh auth login \
  --hostname github.com \
  --git-protocol ssh \
  --web \
  --scopes admin:public_key
```

La commande affiche un code à saisir sur GitHub. Le scope
`admin:public_key` permet ensuite d'ajouter la clé SSH au compte.

## 2. Créer le dépôt, la clé et pousser

Un script fait le reste :

```bash
cd /data/data/com.termux/files/home/jarvis
bash scripts/setup-github.sh jarvis
```

Il :

- crée ou réutilise la clé `~/.ssh/id_ed25519_github_jarvis` ;
- ajoute la clé publique au compte GitHub ;
- initialise le dépôt Git ;
- configure l'auteur depuis le compte GitHub ;
- crée `github.com/<compte>/jarvis` ;
- pousse la branche `main`.

Par défaut le dépôt est **public**, requis pour les runners ARM64 gratuits.
Pour un dépôt privé :

```bash
REPO_VISIBILITY=private bash scripts/setup-github.sh jarvis
```

Mais les runners `ubuntu-24.04-arm` ne sont alors pas gratuits.

## 3. Vérifier la clé SSH

```bash
ssh -T git@github.com
```

GitHub doit répondre avec ton login. Le message `successfully authenticated`
n'est pas nécessaire : GitHub renvoie souvent le greeting avec un code 1.

## 4. Workflows fournis

```text
.github/workflows/build-apk.yml
.github/workflows/build-tui.yml
scripts/check-version.py
```

### APK

Déclenchement manuel :

```text
GitHub → Actions → Build APK → Run workflow
```

Ou par tag :

```bash
git tag v0.2.75
git push origin v0.2.75
```

Artefact :

```text
jarvis-apk-0.2.75
```

Contenu :

```text
jarvis-0.2.75-arm64-v8a-debug.apk
jarvis-0.2.75-arm64-v8a-debug.apk.sha256
```

Installation sur le téléphone :

```bash
termux-open jarvis-0.2.75-arm64-v8a-debug.apk
```

Aucune clé API n'est demandée par la CI. La clé se saisit dans l'application
après installation.

### TUI

```text
GitHub → Actions → Build TUI → Run workflow
```

Trois artefacts :

```text
jarvis-tui-linux-x86_64-0.2.75
jarvis-tui-proot-aarch64-0.2.75
jarvis-tui-termux-0.2.75
```

Contenu :

```text
jarvis_agent-0.2.75-py3-none-manylinux_2_28_x86_64.whl
jarvis_agent-0.2.75-py3-none-linux_aarch64.whl
jarvis_agent-0.2.75-py3-none-any.whl + install-termux.sh
```

## 5. Version commune

Avant chaque build, le workflow exécute :

```bash
python scripts/check-version.py
```

Il compare :

```text
jarvis/__init__.py
pyproject.toml
android/buildozer.spec
```

Une divergence bloque la CI.

## 6. Secrets

Aucun secret GitHub n'est nécessaire pour construire les artefacts.

Ne pas ajouter :

```text
OPENROUTER_API_KEY
clé SSH
clé de signature privée
```

La clé API est saisie au runtime dans l'application et stockée dans son
stockage privé en `0600`.

## 7. Installation TUI x86_64

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install jarvis_agent-0.2.75-py3-none-manylinux_2_28_x86_64.whl
jarvis --selftest
jarvis
```

## 8. Installation TUI PRoot aarch64

Dans Ubuntu PRoot :

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install jarvis_agent-0.2.75-py3-none-linux_aarch64.whl
jarvis --selftest
```

## 9. Installation TUI Termux

L'artefact Termux contient une wheel Python générique et un script
d'installation.

```bash
bash install-termux.sh jarvis_agent-0.2.75-py3-none-any.whl
```

Les dépendances natives spaCy doivent être fournies par Termux/TUR ou un
wheelhouse Android dédié. Cette limite est explicite : la wheel Jarvis seule
n'embarque pas les `.so` Android de spaCy.

## 10. Télécharger les artefacts

Avec GitHub CLI :

```bash
gh run list --workflow build-apk.yml
gh run download <run-id> -n jarvis-apk-0.2.75
```

```bash
gh run list --workflow build-tui.yml
gh run download <run-id> -n jarvis-tui-linux-x86_64-0.2.75
```

## 11. Release

Pour conserver les artefacts au-delà de la rétention Actions, attacher les
fichiers à une release :

```bash
gh release create v0.2.75 \
  --title "Jarvis 0.2.75" \
  --notes "API-only, build APK/TUI" \
  dist/apk/*.apk \
  dist/tui/*/*.whl
```

## 12. Dépannage

- APK : vérifier Java 17, SDK 35, NDK 28.2.
- TUI x86_64 : le runner est `ubuntu-24.04`.
- TUI PRoot : le runner est `ubuntu-24.04-arm`.
- TUI Termux : le job utilise `termux/termux-docker:aarch64` sur ARM64.
- Si les runners ARM64 ne sont pas disponibles, passer le dépôt en public ou
  utiliser un runner ARM64 auto-hébergé.
