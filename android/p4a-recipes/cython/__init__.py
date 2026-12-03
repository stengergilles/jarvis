from pythonforandroid.recipe import CompiledComponentsPythonRecipe


class CythonRecipe(CompiledComponentsPythonRecipe):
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

    version = "3.3.1"
    url = "https://github.com/cython/cython/archive/{version}.tar.gz"
    site_packages_name = "cython"
    depends = ["setuptools"]
    call_hostpython_via_targetpython = False
    install_in_hostpython = True

recipe = CythonRecipe()
