from pythonforandroid.recipe import CompiledComponentsPythonRecipe


class MsgPackRecipe(CompiledComponentsPythonRecipe):
    def install_python_package(self, arch, name=None, env=None, is_dir=True):
        # ``setup_extra_args`` est aussi passé à ``setup.py build_ext`` par
        # p4a ; on n'ajoute donc ``--no-deps`` qu'à l'installation cible.
        extra = list(self.setup_extra_args)
        self.setup_extra_args = extra + ["--no-deps"]
        try:
            super().install_python_package(
                arch, name=name, env=env, is_dir=is_dir
            )
        finally:
            self.setup_extra_args = extra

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
