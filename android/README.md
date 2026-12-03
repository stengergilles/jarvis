# APK Android

APK Python/Kivy construite avec Buildozer et python-for-android.

## Backend

L'APK est **API-only** :

```text
OpenRouter
API compatible OpenAI Chat Completions
```

Aucun backend LLM local, tunnel SSH, modèle GGUF ou runtime `llama.cpp`
n'est embarqué.

## Build recommandé : GitHub Actions

Workflow :

```text
.github/workflows/build-apk.yml
```

Déclenchement :

```text
Actions → Build APK → Run workflow
```

ou push d'un tag :

```bash
git tag v0.2.75
git push origin v0.2.75
```

L'artefact produit est :

```text
jarvis-apk-0.2.75
```

Il contient l'APK et son SHA-256. Aucune clé API n'est nécessaire à la CI.

## Build manuel sur Linux x86_64

Prérequis :

```text
Python 3.12
Java 17
Android SDK platform 35 + build-tools 35
NDK 28.2.13676358
Buildozer
```

```bash
export ANDROID_HOME="$HOME/Android/Sdk"
export ANDROID_SDK_ROOT="$ANDROID_HOME"
export ANDROID_NDK_HOME="$ANDROID_HOME/ndk/28.2.13676358"
export ANDROIDSDK="$ANDROID_HOME"
export ANDROIDNDK="$ANDROID_NDK_HOME"

python -m pip install buildozer cython
cd android
buildozer -v android debug
```

L'APK est créée sous `android/bin/`.

## Version

La version Python, `pyproject.toml` et `android/buildozer.spec` doivent être
identiques :

```bash
python scripts/check-version.py
```

## Permissions

L'APK déclare les permissions Android habituelles du projet (téléphone,
contacts, agenda, SMS, notifications, localisation, caméra, réseau). Les
permissions SMS restent soumises aux restrictions Android pour les APK
sideloadées.

## Anciens builds

Les builds historiques ne sont plus supportés. L'APK de référence est
construite à partir de la version source courante par la CI.

## Build local sur téléphone

Voir :

```text
docs/BUILD_APK_ON_PHONE.md
```
