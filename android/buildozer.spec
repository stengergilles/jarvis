[app]
title = Jarvis
package.name = jarvis
package.domain = org.gstenger
source.dir = ..
source.include_exts = py,kv,json,png,jpg,jpeg,atlas,ttf
source.exclude_dirs = .git,.github,.buildozer,lab,poc,vendor,android,docs,tests,scripts,__pycache__,build,dist,jarvis_agent.egg-info,.pytest_cache
source.exclude_patterns = config.json,.env,*.secret,jarvis/_runtime/*
version = 0.2.75
# VersionCode explicite : les APK 0.2.7/0.2.8 utilisent 1026207/1026208.
android.numeric_version = 1026275
# ddgs 9.11.4 évite httpx/fake-useragent/brotli ; primp et lxml sont fournis
# par les recettes locales testées en CI (voir p4a-recipes/).
# spaCy et fr_core_news_md sont ajoutés pour le matcher de frames. Les
# recettes locales de la pile spaCy forcent `--no-deps` à l'installation
# cible : sans cela, p4a copie des wheels numpy/OpenBLAS x86-64 dans l'APK.
# numpy reste non épinglé : la recette p4a utilise le tag git `v2.3.0` ;
# `numpy==2.3.0` forcerait un checkout git `2.3.0` qui n'existe pas.
requirements = python3,setuptools,cython==3.3.1,numpy,kivy==2.3.1,pyjnius,android,certifi==2026.10.23,beautifulsoup4,soupsieve,typing_extensions==4.16.0,typing-inspection==0.4.5,annotated-types==0.8.0,annotated-doc==0.0.6,click==8.5.1,ddgs==9.11.4,primp,lxml,blis==1.3.4,cymem==2.0.16,murmurhash==1.0.16,preshed==3.0.15,thinc==8.3.14,spacy==3.8.13,pydantic-core==2.41.4,pydantic==2.12.3,ujson==5.11.0,msgpack==1.1.0,ruamel.yaml==0.18.16,markupsafe==3.0.3,httpx==0.28.1,srsly==3.0.1,weasel==1.0.1,spacy-legacy==3.0.12,spacy-loggers==1.0.5,wasabi==1.1.3,catalogue==2.0.10,confection==1.3.4,typer==0.29.1,rich==14.2.0,shellingham==1.5.4,httpcore==1.0.9,h11==0.16.0,idna==3.20,sniffio==1.3.1,anyio==4.16.0,requests==2.34.2,urllib3==2.8.0,charset-normalizer==3.5.2,jinja2==3.1.6,tqdm==4.70.1,packaging==26.3,cloudpickle==3.1.2,pygments==2.21.0,markdown-it-py==4.3.0,mdurl==0.1.2,fr_core_news_md==3.8.0
orientation = portrait
fullscreen = 0
android.permissions = INTERNET, ACCESS_NETWORK_STATE, ACCESS_WIFI_STATE, VIBRATE, POST_NOTIFICATIONS, SEND_SMS, READ_SMS, RECEIVE_SMS, READ_CONTACTS, READ_CALENDAR, CALL_PHONE, READ_PHONE_STATE, ACCESS_FINE_LOCATION, ACCESS_COARSE_LOCATION, NEARBY_WIFI_DEVICES, CAMERA
android.api = 35
android.minapi = 28
android.ndk = 28.2.13676358
android.accept_sdk_license = True
# Le SDK/NDK est fourni par l'environnement de build (ANDROID_HOME,
# ANDROID_SDK_ROOT, ANDROID_NDK_HOME). Ne pas coder de chemin local ici.
# L'APK est API-only : aucun runtime LLM local ni tunnel SSH.
android.archs = arm64-v8a
android.allow_backup = False
android.private_storage = True
# Correctifs locaux de recettes python-for-android.
p4a.local_recipes = p4a-recipes
p4a.bootstrap = sdl2
p4a.fork = kivy
# Commit p4a du lab spaCy, identique à celui des APK 0.2.43/0.2.44. Il fige
# les recettes natives et évite qu'un build reparte sur une version non testée.
p4a.commit = 58d21141f17c889bf8585f5665921d72028f8831

# Aucune bibliothèque llama.cpp n'est ajoutée : les appels LLM passent
# uniquement par une API compatible OpenAI.
# Pont Java pour ContentObserver et BroadcastReceiver SMS.
android.add_src = java
