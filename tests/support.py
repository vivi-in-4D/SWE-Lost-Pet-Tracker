r"""
shared setup for the tests. run them all from the repo folder:

    pet-tracker\back-end\.venv\Scripts\python -m unittest discover tests -v     (windows)
    pet-tracker/back-end/.venv/bin/python -m unittest discover tests -v         (linux)

they use a separate database, lostpet_test, on the PostgreSQL server in config.ini. it is
built from lost-pet-database.sql, so it has the same tables as the real database, and it
starts empty. the real database, photos and emails are never touched, and no real email
is sent. the database password is asked once, hidden.
"""

import atexit
import io
import re
import secrets
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pet-tracker" / "back-end"))

import database as db  # noqa: E402

# photos and emails go to a throwaway folder. set before server.py is imported.
TEMP_FOLDER = Path(tempfile.mkdtemp(prefix="lostpet-tests-"))
atexit.register(shutil.rmtree, TEMP_FOLDER, ignore_errors=True)
db.UPLOADS_FOLDER = TEMP_FOLDER / "uploads"
db.UPLOADS_FOLDER.mkdir()

import ai  # noqa: E402
import backend  # noqa: E402
import matching  # noqa: E402, F401  (for the tests)

backend.OUTBOX_FOLDER = TEMP_FOLDER / "outbox"
backend.EMAIL["mode"] = "console"

PHOTOS_FOLDER = Path(__file__).resolve().parent / "photos"
TEST_DATABASE = "lostpet_test"
ready = False


def set_up_database():
    """once per run: the password, then lostpet_test with fresh tables"""
    global ready
    if ready:
        return
    if db.DATABASE["name"] == TEST_DATABASE:
        sys.exit("config.ini names lostpet_test as the real database. Use another name for it.")

    db.DATABASE["name"] = TEST_DATABASE
    if db.PASSWORD is None:
        db.ask_for_password()

    db.create_database_if_missing()
    reset_database()

    # a random key in memory, so no server passphrase is needed
    backend.SECRET_KEY = secrets.token_bytes(32)
    ready = True


def reset_database():
    """empty every table, and forget wrong code guesses"""
    with db.connect() as conn:
        conn.execute(db.SCHEMA_FILE.read_text(encoding="utf-8"))
    backend.failed_attempts.clear()


def ai_available():
    """True when the AI models load. only the matching tests need them."""
    return ai.models() is not None


class DatabaseTest(unittest.TestCase):
    """each test runs in its own transaction, undone at the end. tables start empty."""

    @classmethod
    def setUpClass(cls):
        set_up_database()
        reset_database()

    def setUp(self):
        self.conn = db.connect()

    def tearDown(self):
        self.conn.rollback()
        self.conn.close()

    def make_account(self, account_hash="hash-901"):
        return backend.create_account(self.conn, account_hash)

    def make_account_with_email(self, account_hash="hash-901", email="owner@gsu.edu"):
        """an account whose codes go to email. returns (account id, contact id)."""
        account_id = self.make_account(account_hash)
        contact_id = backend.add_email(self.conn, account_id, email, "email_only")
        backend.set_two_factor_email(self.conn, account_id, contact_id)
        return account_id, contact_id

    def post_status(self, account_id):
        row = db.query(self.conn, "SELECT Status FROM Post WHERE AccountID = %s", (account_id,), one=True)
        return row["status"] if row else None


class SiteTest(unittest.TestCase):
    """uses the website through its routes, like a browser. tables are emptied before each test.

    emails are kept in self.sent as (to, subject, body) instead of being sent. the AI is off
    unless the class sets uses_ai.
    """

    @classmethod
    def setUpClass(cls):
        set_up_database()
        import server

        cls.server = server

    # only the AI tests turn this on. the rest run without the models: faster, less memory.
    uses_ai = False

    def setUp(self):
        # cleanups run even if setUp fails later, so nothing stays replaced
        self.sent = []
        self.addCleanup(setattr, backend, "send_email", backend.send_email)
        backend.send_email = lambda to, subject, body: self.sent.append((to, subject, body)) or True

        if not self.uses_ai:
            self.addCleanup(setattr, ai, "models", ai.models)
            ai.models = lambda: None

        reset_database()

    def client(self):
        """a browser of its own, with its own sign-in cookie"""
        from fastapi.testclient import TestClient

        return TestClient(self.server.app)

    def submit(self, client, photos=None, **fields):
        """post a report. photos are (file name, bytes). returns the reply."""
        photos = [("dog.png", png())] if photos is None else photos
        files = [("photo", (name, data, "application/octet-stream")) for name, data in photos]
        return client.post("/api/reports", data=form(**fields), files=files)

    def submit_and_sign_in(self, client, photos=None, **fields):
        """post a report and sign in with its emailed code. returns the report."""
        reply = self.submit(client, photos, **fields)
        self.assertEqual(reply.status_code, 200, reply.text)
        email = form(**fields)["email_address"]
        number = reply.json()["account_number"]
        signed_in = client.post("/api/signin", data={"account_number": number, "code": self.code_for(email)})
        self.assertEqual(signed_in.status_code, 200, signed_in.text)
        return client.get("/api/my").json()["report"]

    def code_for(self, address):
        """the newest code emailed to an address"""
        for to, _, body in reversed(self.sent):
            code = re.search(r"verification code is (\d{6})", body)
            if to == address and code:
                return code[1]
        return None


def form(**fields):
    """the report form, filled in. any field can be changed."""
    filled = {
        "post_type": "lost",
        "email_address": "owner@example.com",
        "email_visibility": "email_only",
        "report_title": "Lost tan beagle",
        "species": "dog",
        "breed": "Beagle",
        "weight": "24",
        "sex": "male",
        "location": "Towson, MD",
        "last_seen_at": (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"),
        "colors": "tan, white",
        "markings": "white tip on tail",
        "details": "Friendly, wears a red collar.",
    }
    filled.update(fields)
    return filled


def png(size=(200, 160), color=(160, 110, 60), image_format="PNG", **save_options):
    """a plain photo as bytes"""
    from PIL import Image

    data = io.BytesIO()
    Image.new("RGB", size, color).save(data, image_format, **save_options)
    return data.getvalue()


def photo(name):
    """a real pet photo from tests/photos, as bytes"""
    return (PHOTOS_FOLDER / name).read_bytes()


def complete_report(post_type="lost"):
    """a report object with every required field filled in"""
    report = backend.LostPetReport() if post_type == "lost" else backend.FoundPetReport()
    report.set_pet_info("Lost dog", "dog", "Beagle")
    report.set_location(33.75, -84.39)
    report.set_last_seen_time(datetime.now().astimezone() - timedelta(days=1))
    report.add_color("brown")
    report.upload_photo("uploads/dog.jpg")
    return report
