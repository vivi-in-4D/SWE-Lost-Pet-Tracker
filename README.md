# Lost Pet Tracker
This is our group project for COSC 612.
It is a web application designed to aid in finding lost pets.

Team Members: Benjamin Biscomb, Nimra Shakoor, Amari Harrington, Khasim Raza

# Install
1. install Python 3.11 or newer
   - Windows: https://www.python.org/downloads (tick "Add python.exe to PATH")
   - Debian: `sudo apt install python3 python3-venv`
   - Arch: `sudo pacman -S python`
2. from this folder, run:
   ```
   python install.py
   ```
   on Linux, use `python3`. add `--no-ai` to skip the AI (about 1.5 GB).

the installer sets up PostgreSQL (if missing), the packages, the AI and the database, then can start the site.

# Run
from `pet-tracker/back-end`, run:
```
.venv\Scripts\python server.py
```
on Linux, use `.venv/bin/python`. then open http://localhost:8000.

# Other commands
from `pet-tracker/back-end`:
- `.venv\Scripts\python make_examples.py` adds 13 example reports (stop the server first)
- `.venv\Scripts\python database.py --add-admin` adds an administrator, who signs in at http://localhost:8000/admin.html
- `.venv\Scripts\python database.py --remove-admin` removes one
- `.venv\Scripts\python database.py --reset` deletes everything and starts over

# Tests
from this folder, run:
```
pet-tracker\back-end\.venv\Scripts\python -m unittest discover tests -v
```
they use a separate database. `tests/test-cases.txt` lists every test.

# Email
by default, emails (including codes) only show in the server window. to really send them from Gmail:
1. turn on 2-Step Verification for the Gmail account at https://myaccount.google.com/security. it needs a phone number.
2. make an app password at https://myaccount.google.com/apppasswords
3. in `pet-tracker/back-end/config.ini`, under `[email]`, set `mode = smtp` and `username = ` your Gmail address
4. start the server and type the app password when asked

# Notes
- settings are in `pet-tracker/back-end/config.ini`
- passwords, the passphrase and the app password are typed when asked and never saved
- town and ZIP data is from GeoNames (CC BY 4.0). photo credits are in the `CREDITS.txt` files
