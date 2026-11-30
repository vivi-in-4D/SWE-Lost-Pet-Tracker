"""
settings, the database connection and the server key.

    python database.py                  create the database and tables (once)
    python database.py --reset          delete everything and start again
    python database.py --add-admin      add an administrator, who signs in at /admin.html
    python database.py --remove-admin   remove an administrator (their moderation log is kept)
"""

import base64
import configparser
import getpass
import hashlib
import json
import secrets
import shutil
import sys
from pathlib import Path

import psycopg
from cryptography.fernet import Fernet, InvalidToken
from psycopg import sql
from psycopg.rows import dict_row


BACKEND_FOLDER = Path(__file__).resolve().parent
CONFIG_FILE = BACKEND_FOLDER / "config.ini"
KEY_FILE = BACKEND_FOLDER / "server.key"
SCHEMA_FILE = BACKEND_FOLDER.parent.parent / "lost-pet-database.sql"
UPLOADS_FOLDER = BACKEND_FOLDER / "uploads"

MAX_TRIES = 3
MIN_PASSPHRASE_LENGTH = 8

REQUIRED_SETTINGS = {
    "database": ("host", "port", "user", "name"),
    "site": ("port",),
    "email": ("mode",),
    "ai": ("enabled",),
    "matching": (
        "text_weight", "image_weight", "attribute_weight", "distance_weight",
        "match_threshold", "base_radius_miles", "radius_growth_miles_per_day", "max_radius_miles",
    ),
    "accounts": ("code_lifetime_minutes", "unverified_hours", "inactive_days"),
    "browse": ("reports_per_page",),
}
WEIGHTS = ("text_weight", "image_weight", "attribute_weight", "distance_weight")


# ----- settings -----

def read_config():
    config = configparser.ConfigParser()
    if not config.read(CONFIG_FILE, encoding="utf-8"):
        sys.exit(f"The settings file is missing: {CONFIG_FILE}")

    for section, keys in REQUIRED_SETTINGS.items():
        for key in keys:
            if not config.has_option(section, key):
                sys.exit(f"In config.ini, the [{section}] section is missing {key}.")
    return config


def read_numbers():
    """[matching], [accounts] and [browse] as numbers. stops with a message if one is wrong."""
    numbers = {}
    for section in ("matching", "accounts", "browse"):
        for key in REQUIRED_SETTINGS[section]:
            text = CONFIG[section][key].strip()
            if key == "inactive_days" and not text:
                numbers[key] = None  # never delete inactive accounts
                continue

            try:
                numbers[key] = float(text)
            except ValueError:
                sys.exit(f"In config.ini, {key} must be a number.")

            # weights and radius growth may be 0
            if key in WEIGHTS or key == "radius_growth_miles_per_day":
                if numbers[key] < 0:
                    sys.exit(f"In config.ini, {key} must be 0 or more.")
            elif numbers[key] <= 0:
                sys.exit(f"In config.ini, {key} must be more than 0.")

    if not numbers["reports_per_page"].is_integer():
        sys.exit("In config.ini, reports_per_page must be a whole number.")
    if numbers["match_threshold"] > 1:
        sys.exit("In config.ini, match_threshold must be between 0 and 1.")
    if sum(numbers[key] for key in WEIGHTS) == 0:
        sys.exit("In config.ini, at least one weight under [matching] must be more than 0.")
    return numbers


CONFIG = read_config()
DATABASE = CONFIG["database"]
SETTINGS = read_numbers()

# typed in at start-up, kept only in memory
PASSWORD = None


# ----- connecting and running SQL -----

def connect(database_name=None, **options):
    """a connection. in a with block it commits at the end, or rolls back on an error."""
    return psycopg.connect(
        host=DATABASE["host"],
        port=DATABASE["port"],
        user=DATABASE["user"],
        password=PASSWORD,
        dbname=database_name or DATABASE["name"],
        row_factory=dict_row,
        **options,
    )


def query(conn, statement, values=(), one=False):
    """the rows, or only the first with one=True. None when nothing is returned."""
    cursor = conn.execute(statement, values)
    if cursor.description is None:
        return None
    return cursor.fetchone() if one else cursor.fetchall()


def insert(conn, table, **columns):
    """insert one row and return it, such as insert(conn, "PetColor", PostID=1, Color="tan")"""
    statement = sql.SQL("INSERT INTO {} ({}) VALUES ({}) RETURNING *").format(
        sql.Identifier(table.lower()),
        sql.SQL(", ").join(sql.Identifier(name.lower()) for name in columns),
        sql.SQL(", ").join(sql.Placeholder() * len(columns)),
    )
    return conn.execute(statement, list(columns.values())).fetchone()


# ----- shared lookups -----

def two_factor_email(conn, account_id):
    """the email row that gets the account's codes, or None"""
    return query(
        conn,
        """
        SELECT Email.*
        FROM UseFor2FA
        JOIN Email USING (AccountID, ContactID)
        WHERE UseFor2FA.AccountID = %s
        """,
        (account_id,),
        one=True,
    )


def contacts(conn, account_id):
    """rows of type, value and visibility"""
    return query(
        conn,
        """
        SELECT CASE WHEN Email.ContactID IS NULL THEN 'phone' ELSE 'email' END AS type,
               COALESCE(Email.EmailAddress, Phone.PhoneNumber) AS value,
               ContactMethod.Visibility AS visibility
        FROM ContactMethod
        LEFT JOIN Email USING (AccountID, ContactID)
        LEFT JOIN Phone USING (AccountID, ContactID)
        WHERE ContactMethod.AccountID = %s
        ORDER BY ContactMethod.ContactID
        """,
        (account_id,),
    )


def load_report(conn, post_id):
    """a report with colors, markings, photo addresses and AI guesses, or None"""
    report = query(conn, "SELECT * FROM Post WHERE PostID = %s", (post_id,), one=True)
    if report is None:
        return None

    report["colors"] = column(conn, "SELECT Color FROM PetColor WHERE PostID = %s ORDER BY Color", post_id)
    report["markings"] = column(conn, "SELECT Marking FROM PetMarking WHERE PostID = %s ORDER BY Marking", post_id)

    photos = column(conn, "SELECT FilePath FROM Photo WHERE PostID = %s ORDER BY PhotoID", post_id)
    report["photos"] = ["/uploads/" + file_path for file_path in photos]

    report["ai_species"] = ai_guesses(conn, post_id, "species")
    report["ai_breeds"] = ai_guesses(conn, post_id, "breed")

    descriptions = column(
        conn,
        "SELECT AIDescription FROM PhotoAIDescription WHERE PostID = %s ORDER BY PhotoID LIMIT 1",
        post_id,
    )
    report["ai_description"] = descriptions[0] if descriptions else None
    return report


def ai_guesses(conn, post_id, name):
    """(value, share) pairs, likeliest first, averaged over the photos"""
    rows = query(
        conn,
        """
        SELECT AttributeValue AS value, sum(Confidence) AS share FROM AIAttribute
        WHERE PostID = %s AND AttributeName = %s
        GROUP BY AttributeValue ORDER BY share DESC
        """,
        (post_id, name),
    )
    total = sum(row["share"] for row in rows)
    return [(row["value"], row["share"] / total) for row in rows]


def column(conn, statement, post_id):
    """the first value of each row"""
    return [next(iter(row.values())) for row in query(conn, statement, (post_id,))]


# ----- the password and passphrase -----

def ask_for_password():
    """ask for the database password (hidden) and check it works"""
    global PASSWORD

    print(
        f"Connecting to the database {DATABASE['name']} on {DATABASE['host']}:{DATABASE['port']} "
        f"as the user {DATABASE['user']}. These are set in config.ini."
    )
    for _ in range(MAX_TRIES):
        PASSWORD = getpass.getpass("Database password: ")
        try:
            with connect("postgres"):
                return
        except psycopg.OperationalError:
            print("Could not log in to the database. Check the password and that PostgreSQL is running.")

    sys.exit("Stopped after three failed tries.")


def ask_for_server_key():
    """ask for the passphrase and return the key it unlocks"""
    stored = load_stored_key()
    if stored is None:
        sys.exit(
            f"The server key file is missing: {KEY_FILE}\n"
            "To make a new one, run python database.py --reset. This deletes every report."
        )

    for _ in range(MAX_TRIES):
        key = unlock_server_key(stored, getpass.getpass("Server passphrase: "))
        if key is not None:
            return key
        print("That passphrase is not correct.")

    sys.exit("Stopped after three failed tries.")


def choose_passphrase():
    """ask for a new passphrase twice (hidden)"""
    while True:
        passphrase = getpass.getpass("Choose a server passphrase: ")
        if len(passphrase) < MIN_PASSPHRASE_LENGTH:
            print(f"Use at least {MIN_PASSPHRASE_LENGTH} characters.")
            continue

        if getpass.getpass("Type it again: ") == passphrase:
            return passphrase
        print("The two passphrases did not match. Try again.")


# ----- the server key -----
# a random key, saved in server.key encrypted with a key made from the passphrase.
# scrypt is deliberately slow, so guessing passphrases from a copy of the file is slow too.

def passphrase_cipher(passphrase, kdf_salt):
    key = hashlib.scrypt(passphrase.encode(), salt=kdf_salt, n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=32)
    return Fernet(base64.urlsafe_b64encode(key))


def create_server_key(passphrase):
    """make, save and return a new key"""
    secret_key = secrets.token_bytes(32)
    kdf_salt = secrets.token_bytes(16)
    stored = {
        "kdf_salt": base64.b64encode(kdf_salt).decode(),
        "encrypted_key": passphrase_cipher(passphrase, kdf_salt).encrypt(secret_key).decode(),
    }
    KEY_FILE.write_text(json.dumps(stored, indent=2), encoding="utf-8")
    return secret_key


def load_stored_key():
    """server.key, or None when missing"""
    if not KEY_FILE.exists():
        return None
    return json.loads(KEY_FILE.read_text(encoding="utf-8"))


def unlock_server_key(stored, passphrase):
    """the key, or None for a wrong passphrase"""
    cipher = passphrase_cipher(passphrase, base64.b64decode(stored["kdf_salt"]))
    try:
        return cipher.decrypt(stored["encrypted_key"].encode())
    except InvalidToken:
        return None


# ----- creating the database -----

def create_database_if_missing():
    with connect("postgres", autocommit=True) as server:
        if not query(server, "SELECT 1 FROM pg_database WHERE datname = %s", (DATABASE["name"],), one=True):
            server.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DATABASE["name"])))


def has_reports(conn):
    if query(conn, "SELECT to_regclass('post') AS name", one=True)["name"] is None:
        return False
    return query(conn, "SELECT count(*) AS total FROM Post", one=True)["total"] > 0


def create_tables(passphrase):
    """tables from the schema file, a new server key, and no old photos"""
    with connect() as conn:
        conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))

    create_server_key(passphrase)
    shutil.rmtree(UPLOADS_FOLDER, ignore_errors=True)


def remove_admins(conn, email):
    """delete the administrator accounts whose codes go to email. returns how many."""
    rows = query(
        conn,
        """
        DELETE FROM Account WHERE AccountID IN (
            SELECT Admin.AccountID
            FROM Admin
            JOIN UseFor2FA USING (AccountID)
            JOIN Email USING (AccountID, ContactID)
            WHERE lower(Email.EmailAddress) = lower(%s)
        )
        RETURNING AccountID
        """,
        (email.strip(),),
    )
    return len(rows)


# ----- the command -----

def add_admin():
    # imported here, since backend.py imports this file
    import backend

    ask_for_password()
    backend.SECRET_KEY = ask_for_server_key()
    email = input("Email address for the new administrator: ")
    try:
        with connect() as conn:
            account_number = backend.create_admin(conn, email)
    except backend.ValidationError as error:
        sys.exit(error.message)

    print(
        f"The administrator account is ready. Its account number is {account_number}.\n"
        f"Sign in at {backend.SITE_ADDRESS}/admin.html with that number and a code sent to {email.strip()}."
    )


def remove_admin():
    ask_for_password()
    email = input("Email address of the administrator to remove: ")
    with connect() as conn:
        removed = remove_admins(conn, email)

    if not removed:
        sys.exit(f"No administrator receives codes at {email.strip()}.")
    print(f"The administrator for {email.strip()} is removed. Their moderation history is kept.")


def main():
    if "--add-admin" in sys.argv:
        return add_admin()
    if "--remove-admin" in sys.argv:
        return remove_admin()

    ask_for_password()
    create_database_if_missing()

    with connect() as conn:
        if has_reports(conn) and "--reset" not in sys.argv:
            sys.exit(
                "The database already holds reports.\n"
                "To delete them and start again, run: python database.py --reset"
            )

    create_tables(choose_passphrase())
    print(f"Database '{DATABASE['name']}' is ready. Start the site with: python server.py")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nStopped.")
