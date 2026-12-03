from pythonforandroid.recipe import PythonRecipe


class PydanticRecipe(PythonRecipe):
    setup_extra_args = ["--no-deps"]
    version = "2.12.3"
    url = (
        "https://files.pythonhosted.org/packages/f3/1e/"
        "4f0a3233767010308f2fd6bd0814597e3f63f1dc98304a9112b8759df4ff/"
        "pydantic-2.12.3.tar.gz"
    )
    site_packages_name = "pydantic"
    depends = ["setuptools", "pydantic-core"]
    call_hostpython_via_targetpython = False
    install_in_hostpython = True

recipe = PydanticRecipe()
