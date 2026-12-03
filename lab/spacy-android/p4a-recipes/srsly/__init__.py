from pythonforandroid.recipe import PythonRecipe


class SrslyRecipe(PythonRecipe):
    version = "3.0.1"
    url = (
        "https://files.pythonhosted.org/packages/source/s/srsly/"
        "srsly-{version}.tar.gz"
    )
    site_packages_name = "srsly"
    depends = ["setuptools", "ujson", "msgpack", "ruamel.yaml"]
    call_hostpython_via_targetpython = False
    install_in_hostpython = True


recipe = SrslyRecipe()
