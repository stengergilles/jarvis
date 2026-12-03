from pythonforandroid.recipe import CompiledComponentsPythonRecipe


class MurmurhashRecipe(CompiledComponentsPythonRecipe):
    version = "1.0.16"
    url = (
        "https://files.pythonhosted.org/packages/source/m/murmurhash/"
        "murmurhash-{version}.tar.gz"
    )
    site_packages_name = "murmurhash"
    depends = ["setuptools", "cython"]
    call_hostpython_via_targetpython = False
    install_in_hostpython = True
    hostpython_prerequisites = ["Cython==3.3.1"]

recipe = MurmurhashRecipe()
