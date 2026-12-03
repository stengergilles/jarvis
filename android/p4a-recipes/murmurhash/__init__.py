from pythonforandroid.recipe import CompiledComponentsPythonRecipe


class MurmurhashRecipe(CompiledComponentsPythonRecipe):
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
