from pythonforandroid.recipe import CompiledComponentsPythonRecipe


class MsgPackRecipe(CompiledComponentsPythonRecipe):
    version = "1.1.0"
    url = (
        "https://files.pythonhosted.org/packages/cb/d0/"
        "7555686ae7ff5731205df1012ede15dd9d927f6227ea151e901c7406af4f/"
        "msgpack-1.1.0.tar.gz"
    )
    site_packages_name = "msgpack"
    depends = ["setuptools"]
    call_hostpython_via_targetpython = False
    install_in_hostpython = True

recipe = MsgPackRecipe()
