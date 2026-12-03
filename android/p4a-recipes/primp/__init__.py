from os.path import join

from pythonforandroid.logger import info
from pythonforandroid.recipe import RustCompiledComponentsRecipe


class PrimpRecipe(RustCompiledComponentsRecipe):
    version = "v1.1.3"
    url = "https://github.com/deedy5/primp/archive/refs/tags/{version}.tar.gz"

    def _add_python_link_flags(self, env):
        # PyO3/maturin ne lie pas libpython pour une extension abi3. Sur
        # Android, le linker ne résout pas les symboles Python depuis le
        # processus hôte : il faut une dépendance ELF explicite, comme pour
        # cryptography, bcrypt et pynacl. Sans elle, primp.abi3.so échoue au
        # dlopen avec « cannot locate symbol PyExc_TypeError ».
        env["RUSTFLAGS"] = env.get("RUSTFLAGS", "") + (
            " -Clink-arg=-Wl,--no-as-needed"
            f" -Clink-arg=-lpython{self.python_major_minor_version}"
        )
        return env

    def get_recipe_env_post(self, arch, **kwargs):
        env = super().get_recipe_env(arch, **kwargs)
        env["ANDROID_NDK_HOME"] = self.ctx.ndk.llvm_prebuilt_dir
        return self._add_python_link_flags(env)

    def get_recipe_env_pre(self, arch, **kwargs):
        env = super().get_recipe_env(arch, **kwargs)
        env["ANDROID_NDK_HOME"] = self.ctx.ndk_dir
        return self._add_python_link_flags(env)

    def build_arch(self, arch):
        # Depuis primp 1.1.x, le pyproject Python est dans
        # crates/primp-python ; la racine n'est qu'un workspace Cargo.
        root = super().get_build_dir(arch.arch)
        python_crate = join(root, "crates", "primp-python")
        original_get_build_dir = self.get_build_dir
        self.get_build_dir = lambda _arch: python_crate
        try:
            self.get_recipe_env = self.get_recipe_env_pre
            prebuild_ = super().build_arch
            try:
                prebuild_(arch)
            except Exception:
                info("primp first build failed, retrying with NDK post env")
                self.get_recipe_env = self.get_recipe_env_post
                prebuild_(arch)
        finally:
            self.get_build_dir = original_get_build_dir


recipe = PrimpRecipe()
