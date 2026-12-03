"""Point d'entrée Android/Buildozer.

Buildozer cherche un `main.py` à la racine de `source.dir`. Ce fichier reste
volontairement minimal : le cœur et l'UI restent dans le paquet `jarvis`.
"""

from jarvis.gui.app import main

if __name__ == "__main__":
    raise SystemExit(main())
