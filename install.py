"""
install the python packages and AI models.

    python install.py           on windows
    python3 install.py          on linux
    python install.py --no-ai   skip the AI packages and models (about 1.5 GB)

the packages go in a virtual environment at pet-tracker/back-end/.venv.
"""

import shutil
import subprocess
import sys
import venv
from pathlib import Path


BACKEND_FOLDER = Path(__file__).resolve().parent / "pet-tracker" / "back-end"
VENV_FOLDER = BACKEND_FOLDER / ".venv"
CPU_TORCH_INDEX = "https://download.pytorch.org/whl/cpu"
ON_WINDOWS = sys.platform == "win32"


def main():
    if sys.version_info < (3, 11):
        sys.exit("Python 3.11 or newer is required.")

    with_ai = "--no-ai" not in sys.argv

    print(f"Making the virtual environment in {VENV_FOLDER} ...")
    venv.create(VENV_FOLDER, with_pip=True)
    python = VENV_FOLDER / ("Scripts/python.exe" if ON_WINDOWS else "bin/python")

    run(python, "-m", "pip", "install", "--upgrade", "pip")
    run(python, "-m", "pip", "install", "-r", "requirements.txt")

    if with_ai:
        # CPU PyTorch: much smaller, runs anywhere
        run(python, "-m", "pip", "install", "--extra-index-url", CPU_TORCH_INDEX, "-r", "requirements-ai.txt")
        run(python, "ai.py")

    print_next_steps(python, with_ai)


def run(*command):
    print("\n> " + " ".join(str(part) for part in command))
    if subprocess.run(command, cwd=BACKEND_FOLDER).returncode != 0:
        sys.exit("Installing stopped because the command above failed.")


def print_next_steps(python, with_ai):
    if shutil.which("psql") is None:
        print("\nPostgreSQL was not found on the PATH. Install it first (see README.md).")

    if not with_ai:
        print("\nThe AI was skipped. Set enabled = false under [ai] in config.ini.")

    python = python.relative_to(BACKEND_FOLDER)
    print(
        "\nDone. Next:\n"
        f"  1. Check the settings in {BACKEND_FOLDER / 'config.ini'}\n"
        f"  2. cd {BACKEND_FOLDER}\n"
        f"  3. {python} database.py     (once: creates the tables and the server passphrase)\n"
        f"  4. {python} server.py       (starts the site)\n"
    )


if __name__ == "__main__":
    main()
