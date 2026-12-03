from pythonforandroid.archs import Archx86_64
from pythonforandroid.recipe import CompiledComponentsPythonRecipe


class BlisRecipe(CompiledComponentsPythonRecipe):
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

    version = "1.3.4"
    url = (
        "https://files.pythonhosted.org/packages/source/b/blis/blis-{version}.tar.gz"
    )
    depends = ["setuptools", "cython", "numpy"]
    hostpython_prerequisites = ["numpy", "Cython==3.3.1"]
    call_hostpython_via_targetpython = False
    install_in_hostpython = True

    def get_recipe_env(self, arch=None, with_flags_in_cc=False):
        env = super().get_recipe_env(arch, with_flags_in_cc)

        # BLIS needs an explicit architecture; generic is the safe choice for
        # Android targets. On x86_64 hosts the host build can use x86_64.
        if isinstance(arch, Archx86_64):
            env["BLIS_ARCH"] = "x86_64"
        else:
            env["BLIS_ARCH"] = "generic"

        if "CC" in env:
            cli = env["CC"].split()[0]
            ccache_bin = cli if "ccache" in cli else ""
            env["BLIS_COMPILER"] = " ".join(
                [ccache_bin, arch.get_clang_exe(with_target=True)]
            )

        return env

    def get_hostrecipe_env(self, arch=None):
        env = super().get_hostrecipe_env(arch)
        env["BLIS_COMPILER"] = "/usr/bin/gcc"
        return env


recipe = BlisRecipe()
