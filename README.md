# Lost Pet Tracker
This is our group project for COSC 612.
It is a web application designed to aid in finding lost pets.

Team Members: Benjamin Biscomb, Nimra Shakoor, Amari Harrington, Khasim Raza

# Live Demo
https://youtu.be/Fh1Z0I-cu-Q?si=7p2Jq5dOOSPmyUzO

# Install
1. install Python 3.11 or newer

   Windows: download it from https://www.python.org/downloads and tick "Add python.exe to PATH"

   Arch:
   ```
   sudo pacman -S python
   ```
   Debian:
   ```
   sudo apt install python3 python3-venv
   ```
2. from this folder, run the installer

   Windows:
   ```
   python install.py
   ```
   Arch and Debian:
   ```
   python3 install.py
   ```
   add `--no-ai` to skip the AI (about 1.5 GB).

the installer sets up PostgreSQL if it is missing (or gives the download link), the packages, the AI and the database, then can start the site.

# Run
from `pet-tracker/back-end`, run:

Windows:
```
.venv\Scripts\python server.py
```
Arch and Debian:
```
.venv/bin/python server.py
```
then open http://localhost:8000.

# Other commands
from `pet-tracker/back-end`:

Windows:
```
.venv\Scripts\python make_examples.py
.venv\Scripts\python database.py --add-admin
.venv\Scripts\python database.py --remove-admin
.venv\Scripts\python database.py --reset
```
Arch and Debian:
```
.venv/bin/python make_examples.py
.venv/bin/python database.py --add-admin
.venv/bin/python database.py --remove-admin
.venv/bin/python database.py --reset
```
- `make_examples.py` adds 13 example reports (stop the server first)
- `--add-admin` adds an administrator, who signs in at http://localhost:8000/admin.html
- `--remove-admin` removes one
- `--reset` deletes everything and starts over

# Tests
from this folder, run:

Windows:
```
pet-tracker\back-end\.venv\Scripts\python -m unittest discover tests -v
```
Arch and Debian:
```
pet-tracker/back-end/.venv/bin/python -m unittest discover tests -v
```
they use a separate database. `tests/test-cases.txt` lists every test.

# Email
by default, emails (including codes) only show in the server window. to really send them from Gmail:
1. turn on 2-Step Verification for the Gmail account at https://myaccount.google.com/security. it needs a phone number.
2. make an app password at https://myaccount.google.com/apppasswords
3. in `pet-tracker/back-end/config.ini`, under `[email]`, set `mode = smtp` and `username = ` your Gmail address
4. start the server and type the app password when asked

# Notes
- do not run the project's commands with `sudo`
- settings are in `pet-tracker/back-end/config.ini`
- passwords, the passphrase and the app password are typed when asked and never saved
- town and ZIP data is from GeoNames (CC BY 4.0). photo credits are in the `CREDITS.txt` files
