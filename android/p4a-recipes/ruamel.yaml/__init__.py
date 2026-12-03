from pythonforandroid.recipe import PythonRecipe


class RuamelYamlRecipe(PythonRecipe):
    setup_extra_args = ["--no-deps"]
    version = "0.18.16"
    url = (
        "https://files.pythonhosted.org/packages/9f/c7/"
        "ee630b29e04a672ecfc9b63227c87fd7a37eb67c1bf30fe95376437f897c/"
        "ruamel.yaml-0.18.16.tar.gz"
    )
    site_packages_name = "ruamel"
    depends = ["setuptools"]
    call_hostpython_via_targetpython = False
    install_in_hostpython = True

recipe = RuamelYamlRecipe()
