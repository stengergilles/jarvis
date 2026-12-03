[app]
title = Jarvis spaCy build probe
package.name = spacyprobe
package.domain = org.gstenger
source.dir = .
source.include_exts = py,txt
source.exclude_dirs = p4a-recipes,.buildozer,__pycache__,bin,.p4a-patched
orientation = portrait
fullscreen = 0
version = 0.0.1
android.numeric_version = 1

# Objectif : compiler spaCy et sa pile C/Cython pour arm64-v8a, sans Kivy.
# Ce n'est pas l'APK Jarvis de production.
requirements = python3,setuptools,cython==3.3.1,numpy,blis==1.3.4,cymem==2.0.16,murmurhash==1.0.16,preshed==3.0.15,thinc==8.3.14,spacy==3.8.13,pydantic-core==2.41.4,pydantic==2.12.3,ujson==5.11.0,msgpack==1.1.0,ruamel.yaml==0.18.16,markupsafe==3.0.3,httpx==0.28.1,srsly==3.0.1,weasel==1.0.1,spacy-legacy==3.0.12,spacy-loggers==1.0.5,wasabi==1.1.3,catalogue==2.0.10,confection==1.3.4,typer==0.29.1,rich==14.2.0,shellingham==1.5.4,annotated-doc==0.0.6,typing-extensions==4.16.0,typing-inspection==0.4.5,annotated-types==0.8.0,httpcore==1.0.9,h11==0.16.0,certifi==2026.10.23,idna==3.20,sniffio==1.3.1,anyio==4.16.0,requests==2.34.2,urllib3==2.8.0,charset-normalizer==3.5.2,jinja2==3.1.6,tqdm==4.70.1,packaging==26.3,click==8.5.1,cloudpickle==3.1.2,pygments==2.21.0,markdown-it-py==4.3.0,mdurl==0.1.2

android.api = 35
android.minapi = 28
android.ndk = 28.2.13676358
android.accept_sdk_license = True
android.sdk_path = ~/Tools/android-sdk
android.ndk_path = ~/Tools/android-sdk/ndk/28.2.13676358
android.archs = arm64-v8a
android.permissions = INTERNET
android.allow_backup = False
android.private_storage = True

p4a.local_recipes = p4a-recipes
p4a.bootstrap = service_only
p4a.fork = kivy
# Même commit p4a que l'APK de production 0.2.43.
p4a.commit = 58d21141f17c889bf8585f5665921d72028f8831
# Obligatoire pour un build reproductible : lancer ./prepare-p4a.sh, puis
# décommenter la ligne suivante. Sans elle, Buildozer réinitialise p4a au
# commit épinglé et les deux correctifs de p4a-patches/ sont perdus.
# p4a.source_dir = .p4a-patched
