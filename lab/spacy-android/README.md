# Lab — build Android de spaCy 3.8.13 (arm64-v8a)

Date : 2026-11-11  
Statut : **expérience isolée, intégrée à la source Jarvis ; version 0.2.45
installée via le build de propreté `0.2.45-20261112-162445` et validée sur
les étapes 1–5 ; le build initial `0.2.45-20261112-082843` avait déjà
validé ces étapes ; correctif `srsly`/`msgpack`
`0.2.45-20261113-071559` installé et testé (parser OK, prénoms minuscules
en échec) ; correctif frame/validation `0.2.45-20261113-093348` vérifié
hors appareil, installé et validé sur l'appareil le 2026-11-13 ; 0.2.45
corrigée promue référence APK de production**. Les APK 0.2.43 et 0.2.44 restent les
artefacts historiques.

## Objectif

Vérifier si spaCy et sa pile native (Cython, thinc, blis, cymem, preshed,
murmurhash, numpy, pydantic-core) peuvent être compilés pour Android avec
python-for-android/Buildozer, sans Kivy et sans dépendre d'une wheel Android
inexistante.

L'APK de laboratoire ne contient **pas** le modèle français
`fr_core_news_md` (62,1 Mio) et ne fait que tester les imports Python/natifs
au lancement. Un test sur appareil a exécuté spaCy et la tokenisation ; l'APK
r4 affiche le résultat et garde le thread Python vivant pour éviter l'arrêt
brutal de `start.c`. La source Jarvis ajoute le modèle à l'APK 0.2.45
construite ; voir « Intégration Jarvis » ci-dessous.

## Résultat

Build propre sur le VPS, architecture `arm64-v8a`, bootstrap `service_only` :

```text
APK              : spacyprobe-0.0.1-arm64-v8a-debug.apk
Taille           : 41 622 066 octets (environ 40 Mo)
SHA-256          : fcdb934e03592abbbcffd82387da9174498fe4142001643b24a17a370401411b
Package          : org.gstenger.spacyprobe
versionCode      : 1
minSdk / target  : 28 / 35
ABI              : arm64-v8a uniquement
```

Le premier APK (r1) plantait au lancement avec
`NullPointerException: Context.getResources()` : dans le bootstrap
`service_only`, `mActivity` était encore nul au moment de l'unpack des assets.
Le patch affecte maintenant `mActivity = this` avant cet appel.

Le lancement de r2 a ensuite montré que spaCy fonctionnait bien
(`spacy 3.8.13`, tokenisation de « Bonjour, ceci est un test. »), mais
`start.c` appelait `exit()` quand `main()` retournait, ce qui provoquait un
`SIGABRT` dans un thread HWUI. L'APK r3 garde le thread Python vivant, mais
son `TextView.setText()` restait noir : pyjnius 1.7 refuse un `str` Python
pour un paramètre `CharSequence` à la résolution de méthode. L'APK r4
(`jarvis-spacy-probe-0.0.1-r4-arm64-v8a-debug.apk`) passe un
`java.lang.String` explicite. r4 a été installé sur le Pixel 7 Pro : le
`TextView` blanc affiche bien `spaCy 3.8.13 OK` et les tokens, sans crash.
L'application reste volontairement vivante ; il faut la forcer à s'arrêter.

### Modèle

Le modèle utilisé est `fr_core_news_md` **3.8.0** : un pipeline spaCy
**français**, pas un LLM. Il est étiqueté `lang=fr` et n'est **pas
multilingue** au sens utile : il peut tokeniser d'autres langues, mais les
POS, lemmes, dépendances et entités sont entraînés sur le français. Sources :
UD French Sequoia v2.8, WikiNER, les lookups spaCy et les vecteurs fastText
français d'Explosion (OSCAR/Wikipedia). Composants : tok2vec, morphologizer,
parser, attribute_ruler, lemmatizer, ner ; vecteurs statiques 300d
(20 000 vecteurs, 500 000 clés). Pour d'autres langues, il faut un autre
parser ou renvoyer le prompt au LLM ; le matcher de frame actuel est de toute
façon français (lexiques et règles).

### Coût mémoire du parser

Mesures faites dans le venv Linux sur le Pixel 7 Pro (12 Go), avec
`fr_core_news_md` et `fr_core_news_sm` ; ce sont des RSS, pas des PSS Android.
Le RSS est stable après chargement, il ne s'agit donc pas d'une fuite :

```text
Import spaCy seul                         ~96 Mio
fr_core_news_md complet                  ~520 Mio (pic ~529 Mio)
fr_core_news_md sans NER                 ~510 Mio
fr_core_news_md sans NER + lemmatizer    ~389 Mio (lemmes vides)
fr_core_news_sm complet                  ~295 Mio (3 faux replays / 58)
fr_core_news_sm sans NER + lemmatizer    ~167 Mio (lemmes vides)
```

Le paquet de 62,1 Mio n'est donc pas représentatif de l'empreinte mémoire :
spaCy charge les poids, les vecteurs statiques (20 000 × 300) et les tables de
lookup. Le lemmatiseur à lui seul semble coûter environ 120 Mio. `sm` n'est
pas acceptable tel quel : il produit 3 faux replays sur le fixture, ce qui
viole la règle « précision d'abord ». Les variantes sans lemmatiseur ne sont
pas utilisables directement, car le frame s'appuie sur les lemmes.

Le garde-fou mémoire de Jarvis (`jarvis/memory_guard.py`) réserve déjà
600 Mio pour ce parser, 900 Mio pour le LLM local de secours et 512 Mio de
sécurité, soit 2048 Mio de marge libre, sans override de configuration. Il
refuse le démarrage si Android signale une pression mémoire, si l'appareil
est low-RAM ou si la marge `availMem - threshold` est insuffisante. Le
préflight est rejoué avant le préchauffage et avant chaque
démarrage/fallback du moteur local. L'APK de production **0.2.45** embarque
ce garde-fou et spaCy ; le build de propreté `0.2.45-20261112-162445` est
installé et les étapes 1–5 sont validées ; le build initial avait déjà
validé ces étapes.

Vérifications dans le bundle `lib/arm64-v8a/libpybundle.so` :

- une seule métadonnée numpy : `numpy-2.3.0.dist-info` ;
- aucun `numpy.libs` ni bibliothèque OpenBLAS x86-64 ;
- tous les `.so` du bundle sont **ARM aarch64** ;
- `charset_normalizer` est purement Python (aucun `md.so`/`cd.so` hôte) ;
- versions présentes : spaCy `3.8.13`, thinc `8.3.14`, blis `1.3.4`,
  cymem `2.0.16`, preshed `3.0.15`, murmurhash `1.0.16`, numpy `2.3.0`,
  pydantic `2.12.3`, pydantic-core `2.41.4`, srsly `3.0.1`,
  charset-normalizer `3.5.2`.

## Recettes locales

Les recettes natives et les paquets qui ne doivent pas être installés depuis
une wheel hôte sont dans `p4a-recipes/` :

```text
compilées : blis, cymem, murmurhash, preshed, thinc, spacy, cython,
            ujson, msgpack, ruamel.yaml, markupsafe
pures     : pydantic, charset-normalizer, srsly
```

Points importants :

- **Cython 3.3.1** est obligatoire. Cython 3.2.4 échoue sur cymem 2.0.16 :
  `'critical_section' is not a valid cython language construct`.
- Les recettes natives de spaCy déclarent
  `hostpython_prerequisites = ["Cython==3.3.1"]`, car pyjnius/android
  rétrogradent sinon le hostpython vers Cython 3.0.12/3.2.
- numpy, pydantic-core et httpx utilisent les recettes intégrées à p4a.
- `charset-normalizer` est une recette pure : sans elle, p4a installe la wheel
  hôte et copie `md.cpython-314-x86_64-linux-gnu.so` et
  `cd.cpython-314-x86_64-linux-gnu.so` dans l'APK.
- `srsly` est aussi une recette pure ; ses dépendances natives sont déjà
  couvertes par les recettes `ujson`, `msgpack` et `ruamel.yaml`. Cela rend
  l'installation déterministe et évite de dépendre de la résolution
  automatique des modules p4a.

## Correctifs p4a obligatoires

Le fichier `p4a-patches/0001-service-only-runtime-and-target-fixes.patch`
contient trois corrections, appliquées au commit p4a épinglé
`58d21141f17c889bf8585f5665921d72028f8831` :

1. **Démarrage de `PythonActivity`** — dans le bootstrap `service_only`,
   `mActivity` était encore `null` quand `PythonUtil.unpackAsset(mActivity, ...)`
   appelait `getResources()`, d'où le crash au lancement. Le patch affecte
   `mActivity = this` avant l'unpack.
2. **Orientation `service_only`** — `common/build/build.py` lit
   `args.orientation` et `args.manifest_orientation`, mais le bootstrap
   `service_only` ne définit pas `--orientation`. Le patch fournit des
   valeurs par défaut.
3. **Installation cible sans dépendances** — `PythonRecipe.install_python_package`
   exécute `pip install . --target ...` sans `--no-deps`. spaCy installe alors
   numpy 2.5.4 et une OpenBLAS x86-64 dans le bundle Android. Le patch ajoute
   `--no-deps` uniquement à l'installation cible ; l'isolation de build de pip
   continue d'installer ses dépendances de build.

Ne pas utiliser `PIP_NO_DEPS=1` comme solution globale : p4a ne propage pas
les variables d'environnement arbitraires via `Arch.get_env`, et si la
variable atteint pip, elle s'applique aussi à l'isolation de build. Le build
échoue alors sur hatchling : `ModuleNotFoundError: No module named 'pathspec'`.

## Préparation et build

```bash
cd lab/spacy-android
./prepare-p4a.sh
# Décommenter dans buildozer.spec :
# p4a.source_dir = .p4a-patched
buildozer -v android debug
```

`prepare-p4a.sh` clone p4a au commit épinglé et applique le patch. Il est
destructif uniquement dans le clone généré `.p4a-patched`.

Si un ancien `build/venv` a été corrompu par une mise à jour de pip pendant un
build précédent, le supprimer avant de relancer :

```bash
rm -rf .buildozer/android/platform/build-arm64-v8a/build/venv
```

## Vérification du bundle

```bash
APK=bin/spacyprobe-0.0.1-arm64-v8a-debug.apk
unzip -p "$APK" lib/arm64-v8a/libpybundle.so | gzip -dc > /tmp/spacy-bundle.tar
mkdir -p /tmp/spacy-bundle
tar -xf /tmp/spacy-bundle.tar -C /tmp/spacy-bundle --no-same-owner --no-same-permissions
chmod -R u+rwX /tmp/spacy-bundle
find /tmp/spacy-bundle -name '*.so' -type f -print0 | xargs -0 file | grep -E 'x86-64|x86_64'
```

La dernière commande doit ne rien afficher.

## Intégration Jarvis

Le parseur spaCy est intégré dans la source :

- `jarvis/frame.py` importe spaCy paresseusement, charge le modèle au premier
  usage et fournit la normalisation et les corrections de lemmes ;
- `jarvis/composite.py` construit les frames composites ordonnés et
  `jarvis/composite_memory.py` persiste les règles, constructions et
  prédicats dans l'overlay SQLite ; le frame est construit à
  `/memory validate` pour une règle avec slots ; les règles composites sont
  strictes ;
- les recettes spaCy sont dans `android/p4a-recipes/`, le modèle
  `fr_core_news_md==3.8.0` a sa recette wheel, et `android/buildozer.spec`
  épingle le commit p4a `58d21141f17c889bf8585f5665921d72028f8831`.

Les recettes compilées ajoutent `--no-deps` seulement à l'installation
cible : `setup_extra_args` est aussi passé à `setup.py build_ext` par p4a,
où `--no-deps` échoue. Le build de production utilise `sdl2`, alors que le
lab a validé `service_only` ; le build combiné et la recette du modèle ont
été validés par le build `0.2.45-20261112-162445`, installé et validé sur
les étapes 1–5. Le build initial `0.2.45-20261112-082843` avait déjà validé
ces étapes. Le correctif `srsly`/`msgpack` `0.2.45-20261113-071559` a été
installé et a validé le parser, mais les prénoms minuscules échouaient au
frame. Le build `0.2.45-20261113-093348` construit le frame à la validation
et corrige ce point ; il est vérifié hors appareil, installé et validé sur
l'appareil le 2026-11-13. La version **0.2.45 corrigée** est promue référence
APK de production.

## Limites

- L'import spaCy, la tokenisation et l'affichage `TextView` ont été validés
  sur appareil avec r2 puis r4.
- Le modèle français n'est pas dans l'APK de laboratoire ; il est ajouté à la
  configuration de production et présent dans l'APK 0.2.45 construite
  (`fr_core_news_md` 3.8.0, spaCy 3.8.13).
- Le coût du parser reste celui mesuré dans `lab/replay-probe-v1/` :
  modèle 62,1 Mio, chargement ~4-5 s, RSS stable ~520 Mio (pic ~529 Mio),
  parse chaud ~5-7 ms. Le build Android ne rend pas ce coût acceptable sans
  garde-fou. `fr_core_news_sm` descend à ~295 Mio mais introduit 3 faux
  replays ; il reste rejeté.
- Les trois correctifs p4a du lab restent nécessaires pour `service_only` ;
  la production `sdl2` utilise les recettes locales avec `--no-deps`
  uniquement à l'installation cible. Le build combiné est validé par
  `0.2.45-20261112-162445`, installé et validé sur les étapes 1–5 ; le build
  initial `0.2.45-20261112-082843` avait déjà validé ces étapes. Le
  correctif `srsly`/`msgpack` `0.2.45-20261113-071559` a été installé et a
  validé le parser ; le build `0.2.45-20261113-093348` corrige les prénoms
  minuscules et la construction du frame à la validation.
- Le lab ne modifie ni le VPS ni le service en production. La 0.2.45
  corrigée est promue référence APK ; la wheel Linux 0.2.45 est installée
  dans le venv de production `~/.venvs/jarvis`.
