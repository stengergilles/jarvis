# Données personnelles — architecture et phasage

## Principe

Les **ContentProviders Android** sont la source de vérité pour les contacts,
le calendrier et les SMS. Jarvis les lit avec les permissions Android ; il ne
duplique pas les données dans un second système de synchronisation.

Le cache local est un **index de lecture** destiné à :

- éviter de relire tout le provider à chaque question ;
- permettre une recherche plein texte rapide ;
- conserver un instantané utilisable hors ligne ;
- exposer au modèle des résultats compacts, avec pagination.

Le cache ne remplace jamais une donnée absente du provider : les écritures
(contact, événement, SMS) ne sont pas implémentées dans cette phase.

## Transport LLM

Le backend est une **API compatible OpenAI** :

- OpenRouter ou une API Chat Completions configurée ;
- aucun tunnel SSH, aucun serveur LLM local ;
- aucune clé API dans l'APK : elle est lue dans le stockage privé en `0600` ;
- si l'API est indisponible, le tour échoue explicitement ; aucun repli local.

Les données personnelles envoyées au LLM dépendent de la configuration et des
outils appelés. Il n'y a pas de redaction par défaut. Le journal d'audit reste
local à l'appareil.

## Phase 0.2.5 — lecture directe

Permissions déclarées :

- `READ_CONTACTS` ;
- `READ_CALENDAR` ;
- `READ_SMS` ;
- `RECEIVE_SMS` (préparation de la synchronisation événementielle) ;
- `SEND_SMS` et `CALL_PHONE` restent soumis aux confirmations et à la liste
  des contacts connus plus le numéro de confiance.

Outils :

| Outil | Actions | Source |
|---|---|---|
| `contacts` | `search`, `list` | `ContactsContract.CommonDataKinds.Phone` |
| `calendar` | `list` avec `start`/`end` | `CalendarContract.Events` |
| `sms` | `list`, `search` | `Telephony.Sms` |

Les trois outils sont en **lecture seule**, classés `safe`, et ne peuvent pas
envoyer de SMS, appeler, modifier un contact ou créer un événement.

Depuis la 0.2.9, les demandes simples « numéro/téléphone/coordonnées de X »
et « cherche X dans mes contacts/répertoire » sont routées directement vers
`contacts action=search`, sans dépendre du choix du petit modèle entre
`search` et `list`. La recherche ignore les accents, la casse, l'ordre des
mots et les espaces multiples ; le provider est interrogé avec les valeurs
réelles des constantes Android (`contact_id`, `display_name`, `data1`,
`data2`, `data3`), et `provider_rows` distingue un annuaire vide d'un filtre
trop strict. La 0.2.8 utilisait par erreur les noms Java en majuscules
(`CONTACT_ID`), ce qui provoquait `IllegalArgumentException: invalid column
CONTACT_ID`. Si `READ_CONTACTS` manque, l'outil renvoie une erreur explicite
au lieu de « contact introuvable ». La recherche du contact Josette Stenger
a été validée sur l'appareil. Les demandes mixtes (autre outil, appel, SMS)
ne sont pas exécutées partiellement : elles repartent vers le LLM ou la
clarification multi-action.

Depuis la 0.2.10, une adresse postale ou un e-mail demandé pour un contact
nommé (« l'adresse postale de Josette ») ne déclenche plus l'outil Wi-Fi :
Jarvis répond qu'il sait chercher un nom et un numéro, mais pas ces attributs.
Les adresses réseau restent traitées par `phone wifi` (IP, SSID, passerelle)
et les attributs non supportés restent refusés sans outil.

Depuis la 0.2.13, « liste mes contacts » exécute directement
`contacts action=list`, sans appel au modèle. Les consultations d'agenda
(« mes rendez-vous demain », « mon agenda ») exécutent `calendar action=list`
avec une plage calculée localement, et les lectures de SMS (`lis`,
`affiche`, `derniers`, recherche par numéro) exécutent
`sms action=list/search` en lecture seule. Ces routes ne modifient aucune
donnée. « Combien de contacts/SMS » reste au LLM, car les outils ne renvoient
pas un total fiable.

Depuis la 0.2.7, une demande de lecture de SMS n'est plus détournée vers la
clarification d'envoi. À l'inverse, `envoie` ou `réponds` à un SMS reste une
action `phone` soumise à confirmation et à la liste des contacts connus plus
le numéro de confiance. Un outil masqué est refusé à l'exécution.

La lecture des SMS est une permission restreinte sur Android 15. Selon la
ROM, elle peut nécessiter :

1. l'autorisation via l'interface Android ;
2. `pm grant` depuis un shell root natif ;
3. le rôle d'application SMS par défaut ;
4. une APK `priv-app` via Magisk en dernier recours.

La lecture directe des ContentProviders reste la source de vérité. La source
0.2.20 ajoute un **cache SQLite local** et une synchronisation périodique ;
l'APK 0.2.22 est installée, `/sync` répond, et la lecture depuis le cache
(`source: android-contacts-cache`, `cached: true`) ainsi que la
synchronisation à la reprise ont été validées sur appareil le 2026-11-03
(voir `docs/ANDROID_BRIDGE_CHECKLIST.md`).

## Cache SQLite — implémenté dans la source 0.2.20

Fichier : stockage privé de l'application, `jarvis-personal.sqlite3`
(configurable avec `personal_cache_file`). Le cache est construit par
`jarvis/personal_cache.py`.

Tables :

```text
contacts(id, display_name, numbers_json, updated_at)
events(id, calendar_id, title, start_ms, end_ms, all_day, location,
       description, updated_at)
sms(id, address, body, date_ms, type, read, thread_id, updated_at)
sync_state(source, last_sync_ms, last_cursor)
```

Index : `contacts(display_name)`, `events(start_ms)`, `events(end_ms)`,
`sms(date_ms)`, `sms(address)`, `sms(thread_id)`.

Le cache utilise des écritures atomiques (`BEGIN IMMEDIATE` / `COMMIT`) et
une clé `(source, id)` pour les mises à jour. Un instantané vide est valide :
il est enregistré seulement après une lecture provider réussie. Si une
lecture échoue, l'ancien instantané et `sync_state` restent intacts.

Les outils `contacts`, `calendar` et `sms` utilisent le cache quand il est
frais (`personal_cache_ttl_seconds`, 900 s par défaut). Sinon ils relisent le
provider ; si le provider est indisponible, ils peuvent servir un instantané
périmé en le signalant (`cache_stale: true`). Les résultats indiquent
`source: android-…-cache` et `cached: true`.

## Synchronisation

### Déclencheurs implémentés

- au démarrage de l'application Android ;
- après l'écran de permissions Android ;
- à la reprise de l'application ;
- toutes les 15 minutes quand l'application est active
  (`personal_data_sync_minutes`) ;
- manuellement avec `/sync run`.

La synchronisation est faite par `PersonalDataSync` : lecture des
ContentProviders, remplacement transactionnel de chaque source, puis
écriture de `sync_state` seulement en cas de succès. Une permission refusée
est signalée source par source ; les autres sources continuent.

### Déclencheurs événementiels

La 0.2.29 ajoute le pont Java `JarvisEventBridge` :

- `ContentObserver` sur `ContactsContract.Contacts`, `CalendarContract.Events`
  et `Telephony.Sms` ;
- `BroadcastReceiver` pour `android.provider.Telephony.SMS_RECEIVED`.

Les événements sont regroupés sur 0,75 s puis déclenchent
`PersonalDataSync.sync_all()` en arrière-plan. Ils ne modifient jamais les
providers Android. La validation sur appareil est à faire : modifier un
contact, un événement ou recevoir un SMS, puis vérifier l'horodatage
`Dernier passage` avec `/sync status`. Les déclencheurs de démarrage,
reprise, période et manuel restent actifs.

Android conserve les permissions lors d'une mise à jour si le package et le
certificat sont identiques. La 0.2.29 n'ajoute aucune permission : elle
réutilise `READ_CONTACTS`, `READ_CALENDAR`, `READ_SMS` et `RECEIVE_SMS`.
Vérifier dans Réglages > Applications > Jarvis > Autorisations que les
groupes Contacts, Calendrier et SMS sont accordés.

Pour tester le SMS : relever `sms: N lignes` et l'heure de `Dernier passage`
avec `/sync status`, recevoir un SMS avec l'application ouverte, puis vérifier
que le compteur passe à `N+1` et que l'heure change en quelques secondes. Le
receveur dynamique ne fonctionne que tant que le processus de l'application
est vivant ; après une fermeture par Android, la synchro se fait au prochain
démarrage.

Le compteur `sms` est le nombre de lignes du provider, pas le nombre
d'événements reçus. Il peut donc augmenter de plus d'une ligne pour un seul
SMS : message long découpé en plusieurs parties, message déjà arrivé mais pas
encore synchronisé, ou plusieurs lignes créées par l'application SMS. Une
synchro remplace l'instantané complet ; elle n'ajoute pas simplement un
événement au compteur.

Cas particulier validé sur appareil : un SMS envoyé à soi-même produit une
ligne sortante **et** une ligne entrante. Un passage de `451` à `453` est donc
normal pour un seul SMS auto-envoyé.

Les SMS sont conservés sans limite par défaut
(`personal_cache_retention_days = 0`). Une valeur positive purge les anciens
messages à chaque synchronisation.

## SAF — fichiers partagés

L'outil `files` accepte des chemins logiques `saf:/...` après autorisation
d'une arborescence avec `/saf grant`. Le sélecteur Android
`ACTION_OPEN_DOCUMENT_TREE` accorde une permission persistante limitée au
dossier choisi ; aucune permission de stockage globale n'est demandée.

- `/saf status` : état de l'autorisation ;
- `/saf grant` : ouvre le sélecteur Android ;
- `/saf revoke` : retire l'autorisation ;
- les chemins locaux `~`/`/sdcard` restent limités par `file_roots` ;
- les chemins SAF sont confinés à l'arborescence autorisée et refusent
  `..`, les composants vides et les noms sensibles ;
- lecture/liste = `safe`, écriture/création = `confirm`, suppression =
  `danger`, selon les règles existantes.

Sur un appareil sans SAF configuré, un chemin `saf:/...` est refusé avant
exécution avec un message demandant `/saf grant`. La source 0.2.21 préserve
le préfixe `saf:` dans le routage ; sans ce correctif, `saf:/x.txt` pouvait
être transformé en chemin local `/x.txt`. La source 0.2.22 corrige aussi le
`ClassNotFoundException` sur
`org.kivy.android.PythonActivity$ActivityResultListener` : le listener est
enregistré sur le thread UI et les classes Java imbriquées sont préchargées.
La validation sur appareil (arborescence, lecture, écriture, suppression,
révocation) a été effectuée avec l'APK 0.2.22 le 2026-11-03 dans
`Documents/JarvisTest` (retour utilisateur « saf ok »).

## Mail

Le mail ne passe pas par un serveur Jarvis. Deux options, à choisir lors de la phase
mail :

- **IMAP/SMTP** : le téléphone parle directement au serveur de mail ; le
  stockage des identifiants doit utiliser Android Keystore, jamais un fichier
  en clair ;
- **Gmail API/OAuth** : adapté à Gmail, mais nécessite un projet OAuth et une
  validation Google.

Dans les deux cas, les outils seront en lecture seule au départ
(`mail.search`, `mail.read`) et l'envoi restera soumis à confirmation.

## Calendrier et contacts externes

Les comptes Android (Google, Exchange, DAVx5, etc.) synchronisent déjà les
contacts et le calendrier dans les ContentProviders. Jarvis n'a donc pas
besoin d'un client CalDAV/CardDAV propre : il lit le résultat consolidé. Un
client DAV direct ne sera ajouté que si un compte n'est pas exposé par
Android.

## Maps

Les itinéraires passent par une **Intent** vers l'application Maps. Aucune
instrumentation de l'interface Maps n'est nécessaire. Une API de routage
pourra fournir distance/durée textuelles plus tard.

## Sécurité

- Aucun outil `su`/shell root n'est exposé au modèle.
- Le root sert uniquement à l'installation et aux permissions.
- Les confirmations SMS/appel restent obligatoires même en mode `none`.
- La cible SMS/appel reste limitée aux contacts connus du répertoire et à
  `trusted_phone_number`.
- Les résultats d'outils sont journalisés localement dans `audit.log`.
- Aucun port web local n'est exposé ; l'API est le seul transport LLM.
