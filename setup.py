"""Record the checkout revision in locally built wheels (uv file installs)."""

import subprocess
from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py


class BuildPy(build_py):
    def run(self):
        super().run()
        revision = Path(self.build_lib) / "kinetiq_cli" / "sc" / "revision.txt"
        revision.unlink(missing_ok=True)
        if not Path(".git").exists():
            return
        try:
            sha = subprocess.check_output(["git", "rev-parse", "HEAD"], timeout=3)
        except (OSError, subprocess.SubprocessError):
            return
        revision.write_bytes(sha.strip())


setup(cmdclass={"build_py": BuildPy})
