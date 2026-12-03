from pythonforandroid.recipe import CompiledComponentsPythonRecipe


class MarkupSafeRecipe(CompiledComponentsPythonRecipe):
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

    version = "3.0.3"
    url = (
        "https://files.pythonhosted.org/packages/7e/99/"
        "7690b6d4034fffd95959cbe0c02de8deb3098cc577c67bb6a24fe5d7caa7/"
        "markupsafe-3.0.3.tar.gz"
    )
    site_packages_name = "markupsafe"
    depends = ["setuptools"]
    call_hostpython_via_targetpython = False
    install_in_hostpython = True

recipe = MarkupSafeRecipe()
