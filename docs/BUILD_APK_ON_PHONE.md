# Construire l'APK sur le téléphone — état de recherche

Date : **2 décembre 2026**

## Contexte

Le VPS de build n'existe plus. Le build historique
Le script historique `scripts/build-apk-from-phone.sh` a été supprimé : il
dépendait d'un VPS x86_64 qui n'existe plus.

L'environnement local est :

```text
Ubuntu 26.04.1 LTS
architecture : aarch64
exécution    : PRoot-Distro dans Termux
espace libre : environ 61 Go
Java         : absent
Android SDK  : absent
Android NDK  : absent
Buildozer    : absent
```

## Pourquoi ce n'est pas immédiat

L'APK Jarvis est construit avec :

```text
Buildozer
python-for-android
Kivy
PyJNIus
spaCy + fr_core_news_md
numpy
lxml
primp
```

Ce ne sont pas seulement des outils Java : plusieurs recettes compilent des
extensions natives pour Android, et python-for-android doit lancer un NDK
depuis l'hôte de build.

Points bloquants connus au 2 décembre 2026 :

1. **Le NDK Android officiel Linux est encore principalement x86_64.**
   - NDK LTS r30 : paquet Linux x86_64.
   - Le support Linux arm64 est annoncé dans la branche r31, mais il n'est
     pas encore le chemin stable/outillé par défaut de python-for-android.
2. **aapt2 arm64 existe désormais** (AGP/aapt2 récents), mais Buildozer et
   python-for-android n'ont pas de support officiel de bout en bout pour un
   hôte Linux arm64.
3. Les recettes p4a de Jarvis contiennent des hypothèses x86_64 :
   `linux-x86_64` comme host tag, chemins SDK/NDK, outils de build.
4. Le build Jarvis embarque spaCy et plusieurs extensions natives. Un build
   arm64 local demanderait de revalider chaque recette, pas seulement Python.
5. `qemu-user-static` n'est pas proposé par les dépôts Ubuntu arm64 de cet
   environnement (`apt-cache` ne retourne aucun candidat).

## Options étudiées

### Option A — Build CI x86_64 (recommandée)

Utiliser un runner Linux x86_64 (GitHub Actions ou équivalent) pour lancer le
même Buildozer que le VPS historique, puis télécharger l'APK et le `.sha256`.

Avantages :

- pas de VPS à maintenir ;
- toolchain x86_64 officielle ;
- cache Buildozer possible ;
- APK récupérable sur le téléphone ;
- reproductible et documenté.

Inconvénients :

- il faut un dépôt Git et un workflow CI ;
- la clé API ne doit jamais être dans le dépôt ni dans l'APK ;
- le build n'est pas strictement local au téléphone.

C'est l'option la plus réaliste à court terme.

### Option B — Build natif arm64 avec NDK Linux arm64

Utiliser un NDK Linux arm64 (r31 bêta ou build communautaire), un SDK Android
avec `aapt2` arm64, OpenJDK arm64 et une version patchée de Buildozer/p4a.

Avantages :

- build réellement local ;
- pas de QEMU.

Inconvénients :

- support NDK arm64 encore jeune ;
- support p4a/Buildozer non officiel ;
- recettes natives à adapter ;
- risque élevé d'échec sur spaCy/cryptography/lxml/primp ;
- nécessite de commencer par une application Kivy minimale, pas Jarvis.

À tenter seulement après validation d'un APK Kivy « hello world » sur le même
hôte.

### Option C — QEMU x86_64 dans PRoot

Exécuter le NDK et les outils x86_64 sous `qemu-user`, tout en gardant
OpenJDK arm64.

Avantages :

- réutilise la toolchain x86_64 officielle.

Inconvénients :

- QEMU absent des dépôts Ubuntu arm64 actuels ;
- très lent ;
- compilation Python/spaCy/native potentiellement très longue ;
- chemins et processus enfants parfois incompatibles avec le binaire émulé.

Dernier recours, pas recommandé pour ce projet.

### Option D — Toolchains Android ARM64 communautaires

Projets tels que :

```text
ADT (ARM64 Android Development Toolchain)
termux-ndk
ndk-aarch64-linux
```

Ils peuvent couvrir Gradle, aapt2, apksigner ou une partie du NDK sur ARM64.
Leur compatibilité avec python-for-android et les recettes Kivy/spaCy de
Jarvis n'est pas démontrée.

Utile pour des APK Java/Kotlin natifs ; expérimental pour ce projet.

## Recommandation

### Court terme

Mettre en place un workflow **GitHub Actions x86_64** qui :

1. installe Java 17, Android SDK/NDK et Buildozer ;
2. construit `android/buildozer.spec` ;
3. vérifie l'APK (absence de `libllama*`, `libggml*`, dépendances SSH, etc.) ;
4. publie l'APK et son SHA-256 en artefact téléchargeable.

Le téléphone ne fait alors que télécharger et installer l'APK.

### Si le build doit absolument être local

1. Installer OpenJDK 17 arm64.
2. Installer les command-line tools Android.
3. Obtenir un NDK Linux arm64 compatible avec le SDK.
4. Construire une application Kivy minimale, sans spaCy.
5. Ajouter progressivement les recettes natives.
6. Ne passer à Jarvis qu'après un build minimal validé.

Ne pas commencer par le build complet de Jarvis : le risque de confusion entre
un problème de toolchain et un problème de recette serait trop élevé.

## État actuel

```text
APK construite sur le téléphone : non
Toolchain locale installée       : non
Build CI                         : non mis en place
Script VPS                       : supprimé
```

La prochaine action concrète est d'utiliser le workflow GitHub x86_64, pas
d'installer immédiatement un NDK arm64 incomplet. Voir `docs/GITHUB_CI.md`.
