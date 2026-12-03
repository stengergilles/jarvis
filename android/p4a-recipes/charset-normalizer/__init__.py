from pythonforandroid.recipe import PythonRecipe


class CharsetNormalizerRecipe(PythonRecipe):
    version = "3.5.2"
    url = (
        "https://files.pythonhosted.org/packages/source/c/"
        "charset-normalizer/charset_normalizer-{version}.tar.gz"
    )
    site_packages_name = "charset_normalizer"
    setup_extra_args = ["--no-deps"]
    depends = ["setuptools"]
    call_hostpython_via_targetpython = False
    install_in_hostpython = True


recipe = CharsetNormalizerRecipe()
