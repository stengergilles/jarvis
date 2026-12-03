from pythonforandroid.recipe import PythonRecipe


class SrslyRecipe(PythonRecipe):
    version = "3.0.1"
    url = (
        "https://files.pythonhosted.org/packages/source/s/srsly/"
        "srsly-{version}.tar.gz"
    )
    site_packages_name = "srsly"
    setup_extra_args = ["--no-deps"]
    # spaCy 3.8.13 lit fr_core_news_md/vocab/key2row via srsly.read_msgpack().
    # srsly 3.0.1 ne passe pas strict_map_key=False ; msgpack 1.1.0 refuse
    # alors les clés entières du modèle. Le patch rend le chargement compatible
    # sans changer les versions épinglées pour Python 3.14.
    patches = ["strict-map-key.patch"]
    depends = ["setuptools", "ujson", "msgpack", "ruamel.yaml"]
    call_hostpython_via_targetpython = False
    install_in_hostpython = True


recipe = SrslyRecipe()
