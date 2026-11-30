"""
installs postgresql if missing, the packages, the AI models and sets up the database.

    python install.py           windows
    python3 install.py          linux
    python install.py --no-ai   skip the AI (about 1.5 GB)
"""

import platform
import shlex
import shutil
import subprocess
import sys
import venv
from pathlib import Path

BACKEND_FOLDER = Path(__file__).resolve().parent / "pet-tracker" / "back-end"
VENV_FOLDER = BACKEND_FOLDER / ".venv"
ON_WINDOWS = sys.platform == "win32"
PYTHON = VENV_FOLDER / ("Scripts/python.exe" if ON_WINDOWS else "bin/python")
CPU_TORCH_INDEX = "https://download.pytorch.org/whl/cpu"
DOWNLOAD_PAGE = "https://www.postgresql.org/download/"

POSTGRES_COMMANDS = {
    "windows": [
        ["winget", "install", "--id", "PostgreSQL.PostgreSQL.18", "--exact", "--interactive"],
    ],
    "debian": [
        ["sudo", "apt", "update"],
        ["sudo", "apt", "install", "-y", "postgresql"],
        ["sudo", "-iu", "postgres", "psql", "-c", r"\password postgres"],
    ],
    "arch": [
        ["sudo", "pacman", "-S", "--noconfirm", "postgresql"],
        ["sudo", "-iu", "postgres", "initdb", "-D", "/var/lib/postgres/data", "--locale=C.UTF-8",
         "--encoding=UTF8", "--auth-local=peer", "--auth-host=scram-sha-256", "--pwprompt"],
        ["sudo", "systemctl", "enable", "--now", "postgresql"],
    ],
}


def main():
    if sys.version_info < (3, 11):
        sys.exit("Python 3.11 or newer is needed.")

    install_postgres()
    install_packages(with_ai="--no-ai" not in sys.argv)

    print("\nSetting up the database.")
    subprocess.run([PYTHON, "database.py"], check=False, cwd=BACKEND_FOLDER)

    if input("\nStart the site now? (y/n) ").strip().lower() == "y":
        subprocess.run([PYTHON, "server.py"], check=False, cwd=BACKEND_FOLDER)
    else:
        print(f"To start it later, from {BACKEND_FOLDER} run: {PYTHON.relative_to(BACKEND_FOLDER)} server.py")


def install_postgres():
    if shutil.which("psql") or Path("C:/Program Files/PostgreSQL").exists():
        return

    commands = POSTGRES_COMMANDS.get(system_name())
    if not commands:
        sys.exit(f"PostgreSQL is missing. Install it from {DOWNLOAD_PAGE} and run this again.")

    print("PostgreSQL is missing. These commands install it:")
    for command in commands:
        print("  " + shlex.join(command))
    if input("Run them now? (y/n) ").strip().lower() != "y":
        sys.exit(f"Install PostgreSQL from {DOWNLOAD_PAGE} and run this again.")

    for command in commands:
        run(*command)


def system_name():
    if ON_WINDOWS:
        return "windows" if shutil.which("winget") else None
    try:
        release = platform.freedesktop_os_release()
    except OSError:
        return None
    names = {release.get("ID")} | set(release.get("ID_LIKE", "").split())
    return next((name for name in ("debian", "arch") if name in names), None)


def install_packages(with_ai):
    print(f"Making the virtual environment in {VENV_FOLDER}")
    venv.create(VENV_FOLDER, with_pip=True)

    run(PYTHON, "-m", "pip", "install", "--upgrade", "pip")
    run(PYTHON, "-m", "pip", "install", "-r", "requirements.txt")

    if with_ai:
        # CPU PyTorch: much smaller, runs anywhere
        run(PYTHON, "-m", "pip", "install", "--extra-index-url", CPU_TORCH_INDEX, "-r", "requirements-ai.txt")
        run(PYTHON, "ai.py")


def run(*command):
    print("\n> " + " ".join(str(part) for part in command))
    if subprocess.run(command, check=False, cwd=BACKEND_FOLDER).returncode != 0:
        sys.exit("Stopped because the command above failed.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nStopped.")
