from pythonforandroid.recipe import CompiledComponentsPythonRecipe


class UJsonRecipe(CompiledComponentsPythonRecipe):
    version = "5.11.0"
    url = (
        "https://files.pythonhosted.org/packages/43/d9/"
        "3f17e3c5773fb4941c68d9a37a47b1a79c9649d6c56aefbed87cc409d18a/"
        "ujson-5.11.0.tar.gz"
    )
    site_packages_name = "ujson"
    depends = ["setuptools"]
    hostpython_prerequisites = ["setuptools", "setuptools_scm"]
    call_hostpython_via_targetpython = False
    install_in_hostpython = True

    def get_recipe_env(self, arch=None, with_flags_in_cc=False):
        env = super().get_recipe_env(arch, with_flags_in_cc)
        env["SETUPTOOLS_SCM_PRETEND_VERSION"] = self.version
        env["UJSON_BUILD_NO_STRIP"] = "1"
        return env

    def get_hostrecipe_env(self, arch=None):
        env = super().get_hostrecipe_env(arch)
        env["SETUPTOOLS_SCM_PRETEND_VERSION"] = self.version
        env["UJSON_BUILD_NO_STRIP"] = "1"
        return env


recipe = UJsonRecipe()
