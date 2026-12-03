from os.path import basename, join

from pythonforandroid.logger import shprint
from pythonforandroid.recipe import PythonRecipe
from pythonforandroid.util import current_directory


class FrCoreNewsMdRecipe(PythonRecipe):
    """Modèle français spaCy, distribué uniquement sous forme de wheel.

    ``PythonRecipe`` standard appelle ``pip install .`` dans un répertoire
    décompressé, ce qui ne fonctionne pas pour une wheel sans ``setup.py``.
    On installe donc la wheel téléchargée directement, sans dépendances :
    spaCy et sa pile sont déjà construits par les recettes p4a.
    """

    version = "3.8.0"
    url = (
        "https://files.pythonhosted.org/packages/00/e1/"
        "ff779a8c435bb0663941c22791a895548b35631b39415984338439c86147/"
        "fr_core_news_md-3.8.0-py3-none-any.whl"
    )
    site_packages_name = "fr_core_news_md"
    depends = ["spacy"]
    call_hostpython_via_targetpython = False
    install_in_hostpython = False
    hostpython_prerequisites = []
    setup_extra_args = ["--no-deps"]

    def install_python_package(self, arch, name=None, env=None, is_dir=True):
        if env is None:
            env = self.get_recipe_env(arch)
        filename = basename(self.url)
        wheel = join(self.ctx.packages_path, self.name, filename)
        with current_directory(join(self.ctx.packages_path, self.name)):
            shprint(
                self._host_recipe.pip,
                "install",
                wheel,
                "--compile",
                "--no-deps",
                "--target",
                self.ctx.get_python_install_dir(arch.arch),
                _env=env,
            )


recipe = FrCoreNewsMdRecipe()
