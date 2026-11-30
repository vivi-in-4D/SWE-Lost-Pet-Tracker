"""
reports, accounts, codes, email, locations, matching, moderation and browsing.
server.py calls these. matching.py scores the pairs.
"""

import functools
import getpass
import hashlib
import hmac
import math
import re
import secrets
import smtplib
import ssl
import sys
import time
import zipfile
from datetime import UTC, date, datetime
from email.message import EmailMessage

import ai
import database as db
import matching


# unlocked with the server passphrase at start-up, kept only in memory
SECRET_KEY = None

SITE_ADDRESS = f"http://localhost:{db.CONFIG['site']['port']}"
SETTINGS = db.SETTINGS
OUTBOX_FOLDER = db.BACKEND_FOLDER / "dev-outbox"

SESSION_MINUTES = 30
MAX_WRONG_GUESSES = 5
CODE_WAIT_SECONDS = 60

EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
PHONE_PATTERN = re.compile(r"\+?[0-9]{7,15}")
PHOTO_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")
MAX_POUNDS = 3000
VISIBILITY_CHOICES = ("public", "email_only")

# public locations are rounded to 2 decimals, about half a mile
PUBLIC_DECIMALS = 2


# ----- validation -----

class ValidationError(Exception):
    """an input was not accepted. field is the form field it came from."""

    def __init__(self, message, field=None):
        super().__init__(message)
        self.message = message
        self.field = field


def check_text(value, field, label, max_length, required=True):
    """the trimmed text, or None when empty and not required"""
    if not isinstance(value, str) or not value.strip():
        if required:
            raise ValidationError(f"{label} is required.", field)
        return None

    text = value.strip()
    if len(text) > max_length:
        raise ValidationError(f"{label} can be at most {max_length} characters.", field)
    return text


def check_number(value, field, label, lowest, highest, required=True):
    """the value as a number from lowest to highest, or None when empty and not required"""
    if value is None or value == "":
        if required:
            raise ValidationError(f"{label} is required.", field)
        return None

    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValidationError(f"{label} must be a number.", field) from None

    if not math.isfinite(number) or not lowest <= number <= highest:
        raise ValidationError(f"{label} must be between {lowest} and {highest}.", field)
    return number


def check_date(text, field, label):
    """a YYYY-MM-DD date, or None when empty"""
    if not text:
        return None

    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValidationError(f"{label} is not a valid date.", field) from None


# ----- pet reports -----

class PetReport:
    """a report being filled in. each method checks its input."""

    post_type = None

    def __init__(self):
        self.title = None
        self.species = None
        self.breed = None
        self.description = None
        self.weight = None
        self.sex = None
        self.latitude = None
        self.longitude = None
        self.lost_or_found_at = None
        self.colors = []
        self.markings = []
        self.photos = []

    def set_pet_info(self, title, species, breed=None):
        self.title = check_text(title, "report_title", "A report title", 100)
        self.species = known_species(check_text(species, "species", "The species", 50))
        self.breed = check_text(breed, "breed", "The breed", 100, required=False)

    def set_location(self, latitude, longitude):
        self.latitude = check_number(latitude, "location", "Latitude", -90, 90)
        self.longitude = check_number(longitude, "location", "Longitude", -180, 180)

    def set_pet_details(self, weight=None, sex=None):
        weight = check_number(weight, "weight", "Weight in pounds", 0, MAX_POUNDS, required=False)
        if weight == 0:
            raise ValidationError("Weight must be greater than 0 pounds.", "weight")

        sex = check_text(sex, "sex", "Sex", 30, required=False)
        if sex is not None:
            sex = sex.lower()
            if sex not in ("male", "female", "unknown"):
                raise ValidationError("Sex must be male, female or unknown.", "sex")

        self.weight = weight
        self.sex = sex

    def set_last_seen_time(self, when, now=None):
        """a datetime or ISO text. no time zone means local time."""
        if isinstance(when, str):
            when = parse_date(when)

        if not isinstance(when, datetime):
            raise ValidationError("The date and time are required.", "last_seen_at")

        when = when.astimezone()
        if when > (now or datetime.now(UTC)):
            raise ValidationError("The date and time cannot be in the future.", "last_seen_at")

        self.lost_or_found_at = when

    def add_color(self, color):
        color = check_text(color, "colors", "A color", 30).lower()
        if color in self.colors:
            raise ValidationError(f"The color '{color}' is listed twice.", "colors")
        self.colors.append(color)

    def add_marking(self, marking):
        marking = check_text(marking, "markings", "A marking", 255)
        if marking in self.markings:
            raise ValidationError(f"The marking '{marking}' is listed twice.", "markings")
        self.markings.append(marking)

    def upload_photo(self, file_path):
        file_path = check_text(file_path, "photo", "A photo", 500)
        if not file_path.lower().endswith(PHOTO_EXTENSIONS):
            raise ValidationError("Photos must be JPG, PNG or WEBP images.", "photo")
        self.photos.append(file_path)


class LostPetReport(PetReport):
    post_type = "lost"


class FoundPetReport(PetReport):
    post_type = "found"


def known_species(species):
    """lower case, and singular when the plural was typed, such as "Cats" to "cat" """
    species = " ".join(species.lower().split())
    singular = species.removesuffix("s")
    if species not in ai.breed_lists() and singular in ai.breed_lists():
        return singular
    return species


def parse_date(text):
    try:
        return datetime.fromisoformat(text.strip())
    except ValueError:
        return None


def create_report(conn, report, email, email_visibility, phone="", phone_visibility="email_only"):
    """make an account with its contacts and report, then email the first code. returns the account number."""
    account_number = new_account_number()
    account_id = create_account(conn, hash_account_number(account_number))

    email_contact_id = add_email(conn, account_id, email, email_visibility)
    set_two_factor_email(conn, account_id, email_contact_id)

    if phone and phone.strip():
        add_phone(conn, account_id, phone, phone_visibility)

    submit_report(conn, account_id, report.post_type, report)
    email_new_code(conn, account_id, account_number, first_time=True)
    return account_number


def submit_report(conn, account_id, post_type, report):
    """save a report as unverified. returns the PostID."""
    if post_type not in ("lost", "found") or post_type != report.post_type:
        raise ValidationError("The report type must be 'lost' or 'found'.", "post_type")

    if not db.query(conn, "SELECT 1 FROM Account WHERE AccountID = %s", (account_id,), one=True):
        raise ValidationError("The account does not exist.")

    if db.query(conn, "SELECT 1 FROM Post WHERE AccountID = %s", (account_id,), one=True):
        raise ValidationError("This account already has a report.")

    required = {
        "report_title": report.title,
        "location": report.latitude,
        "last_seen_at": report.lost_or_found_at,
        "photo": report.photos,
    }
    missing = [field for field, value in required.items() if value in (None, [])]
    if missing:
        raise ValidationError("Still needed: " + ", ".join(missing) + ".", missing[0])

    post = db.insert(
        conn,
        "Post",
        AccountID=account_id,
        PostType=post_type,
        Title=report.title,
        Description=report.description,
        Species=report.species,
        Breed=report.breed,
        Weight=report.weight,
        Sex=report.sex,
        Latitude=report.latitude,
        Longitude=report.longitude,
        PlaceID=nearest_zip(report.latitude, report.longitude),
        LostOrFoundAt=report.lost_or_found_at,
    )
    save_details(conn, post["postid"], report)
    return post["postid"]


def save_details(conn, post_id, report):
    """colors, markings and new photos"""
    for color in report.colors:
        db.insert(conn, "PetColor", PostID=post_id, Color=color)

    for marking in report.markings:
        db.insert(conn, "PetMarking", PostID=post_id, Marking=marking)

    for file_path in report.photos:
        db.insert(conn, "Photo", PostID=post_id, FilePath=file_path)


def load_report(conn, post_id):
    """a report with its town name, or None"""
    report = db.load_report(conn, post_id)
    if report is not None:
        report["place"] = place_name(report["placeid"])
    return report


def own_post(conn, account_id):
    """the account's report, or None"""
    row = db.query(conn, "SELECT PostID FROM Post WHERE AccountID = %s", (account_id,), one=True)
    return load_report(conn, row["postid"]) if row else None


def public_copy(report):
    """the report with its location rounded, for other posters to see"""
    return report | {
        "latitude": round(report["latitude"], PUBLIC_DECIMALS),
        "longitude": round(report["longitude"], PUBLIC_DECIMALS),
    }


# ----- accounts -----

def keyed_hash(*parts):
    """HMAC-SHA256 with the server's secret key. account numbers, codes and sessions are only stored this way."""
    if SECRET_KEY is None:
        raise RuntimeError("The server key is locked. Start the site with: python server.py")

    text = ":".join(str(part) for part in parts)
    return hmac.new(SECRET_KEY, text.encode(), hashlib.sha256).hexdigest()


def new_account_number():
    return str(secrets.randbelow(9_000_000_000) + 1_000_000_000)


def hash_account_number(account_number):
    digits_only = re.sub(r"\D", "", account_number or "")
    return keyed_hash("account", digits_only)


def find_account(conn, account_number):
    return db.query(
        conn,
        "SELECT * FROM Account WHERE AccountNumHash = %s",
        (hash_account_number(account_number),),
        one=True,
    )


def create_account(conn, account_num_hash):
    """returns the AccountID"""
    check_text(account_num_hash, None, "An account number hash", 255)

    if db.query(conn, "SELECT 1 FROM Account WHERE AccountNumHash = %s", (account_num_hash,), one=True):
        raise ValidationError("That account number is already in use.")

    return db.insert(conn, "Account", AccountNumHash=account_num_hash)["accountid"]


def add_email(conn, account_id, email_address, visibility):
    """returns the ContactID"""
    email_address = check_text(email_address, "email_address", "An email address", 255)
    if not EMAIL_PATTERN.fullmatch(email_address):
        raise ValidationError("Enter an email address like name@example.com.", "email_address")

    return add_contact(conn, account_id, visibility, "Email", EmailAddress=email_address)


def add_phone(conn, account_id, phone_number, visibility):
    """returns the ContactID"""
    phone_number = check_text(phone_number, "phone_number", "A phone number", 30)
    digits = re.sub(r"[\s().-]", "", phone_number)
    if not PHONE_PATTERN.fullmatch(digits):
        raise ValidationError("Enter a phone number with 7 to 15 digits.", "phone_number")

    return add_contact(conn, account_id, visibility, "Phone", PhoneNumber=digits)


def add_contact(conn, account_id, visibility, table, **details):
    if visibility not in VISIBILITY_CHOICES:
        raise ValidationError("Visibility must be 'public' or 'email_only'.", "email_visibility")

    contact_id = db.insert(conn, "ContactMethod", AccountID=account_id, Visibility=visibility)["contactid"]
    db.insert(conn, table, AccountID=account_id, ContactID=contact_id, **details)
    return contact_id


def set_two_factor_email(conn, account_id, contact_id):
    """the email that gets the account's codes"""
    if not db.query(
        conn,
        "SELECT 1 FROM Email WHERE AccountID = %s AND ContactID = %s",
        (account_id, contact_id),
        one=True,
    ):
        raise ValidationError("Codes can only be sent to one of the account's email addresses.")

    if db.two_factor_email(conn, account_id):
        raise ValidationError("This account already has a verification email.")

    db.insert(conn, "UseFor2FA", AccountID=account_id, ContactID=contact_id)


def record_activity(conn, account_id):
    db.query(conn, "UPDATE Account SET LastActiveAt = now() WHERE AccountID = %s", (account_id,))


# ----- verification codes -----

# wrong guesses per (account, code), kept in memory
failed_attempts = {}


def hash_code(account_id, code):
    return keyed_hash("code", account_id, (code or "").strip())


def issue_auth_code(conn, account_id, code_hash, used_at=None):
    """save a code's hash. returns the CodeID."""
    check_text(code_hash, None, "A code hash", 255)
    return db.insert(conn, "AuthCode", AccountID=account_id, CodeHash=code_hash, UsedAt=used_at)["codeid"]


def email_new_code(conn, account_id, account_number, first_time=False):
    """email a new 6-digit code. at most one a minute per account, so nobody can flood an inbox."""
    if code_sent_recently(conn, account_id):
        return

    seed = keyed_hash("seed", account_number, time.time_ns(), secrets.token_hex(4))
    code = str(int(seed, 16) % 1_000_000).zfill(6)
    issue_auth_code(conn, account_id, hash_code(account_id, code))

    body = (
        f"Your verification code is {code}.\n"
        f"It expires in {SETTINGS['code_lifetime_minutes']:g} minutes.\n"
    )
    if first_time:
        body += (
            f"\nYour account number: {account_number}\n"
            "Keep this number. It is required to view or manage your report at "
            f"{SITE_ADDRESS}/my-reports.html\n"
        )

    recipient = db.two_factor_email(conn, account_id)
    send_email(recipient["emailaddress"], "Your verification code", body)


def code_sent_recently(conn, account_id):
    return db.query(
        conn,
        "SELECT 1 FROM AuthCode WHERE AccountID = %s AND CreatedAt > now() - %s * interval '1 second'",
        (account_id, CODE_WAIT_SECONDS),
        one=True,
    ) is not None


def verify_auth_code(conn, account_id, code):
    """True if code is the newest one, unused and not expired.

    a correct code is used up and activates the account. five wrong guesses retire the code.
    """
    newest_code = db.query(
        conn,
        """
        SELECT AuthCode.*,
               now() - CreatedAt <= %s::float * interval '1 minute' AS fresh
        FROM AuthCode
        WHERE AccountID = %s
        ORDER BY CreatedAt DESC, CodeID DESC
        LIMIT 1
        """,
        (SETTINGS["code_lifetime_minutes"], account_id),
        one=True,
    )
    if newest_code is None or newest_code["usedat"] is not None or not newest_code["fresh"]:
        return False

    code_id = newest_code["codeid"]
    if not hmac.compare_digest(newest_code["codehash"], hash_code(account_id, code)):
        attempts = failed_attempts.get((account_id, code_id), 0) + 1
        failed_attempts[(account_id, code_id)] = attempts
        if attempts >= MAX_WRONG_GUESSES:
            mark_code_used(conn, account_id, code_id)
        return False

    mark_code_used(conn, account_id, code_id)
    activate_account(conn, account_id)
    return True


def mark_code_used(conn, account_id, code_id):
    db.query(
        conn,
        "UPDATE AuthCode SET UsedAt = now() WHERE AccountID = %s AND CodeID = %s",
        (account_id, code_id),
    )


def activate_account(conn, account_id):
    """email verified, report public"""
    db.query(
        conn,
        """
        UPDATE Email
        SET VerifiedAt = COALESCE(Email.VerifiedAt, now())
        FROM UseFor2FA
        WHERE UseFor2FA.AccountID = Email.AccountID
          AND UseFor2FA.ContactID = Email.ContactID
          AND Email.AccountID = %s
        """,
        (account_id,),
    )
    db.query(
        conn,
        "UPDATE Post SET Status = 'active' WHERE AccountID = %s AND Status = 'unverified'",
        (account_id,),
    )
    record_activity(conn, account_id)


# ----- sign-in -----

def make_session(account_id):
    """cookie value: account id, expiry time and signature"""
    expires = int(time.time()) + SESSION_MINUTES * 60
    signature = keyed_hash("session", account_id, expires)
    return f"{account_id}.{expires}.{signature}"


def read_session(cookie):
    """the account id from a genuine, unexpired cookie, or None"""
    try:
        account_id, expires, signature = (cookie or "").split(".")
        is_genuine = hmac.compare_digest(signature, keyed_hash("session", account_id, expires))
        if is_genuine and int(expires) > time.time():
            return int(account_id)
    except ValueError:
        pass
    return None


# ----- email -----
# console mode prints each email and saves it in dev-outbox. smtp mode sends it.

EMAIL = db.CONFIG["email"]

# typed in at start-up, kept only in memory
EMAIL_PASSWORD = None

# reserved test domains never receive mail, so their emails always stay in dev-outbox
TEST_DOMAINS = ("example.com", "example.net", "example.org")
TEST_DOMAIN_ENDINGS = (".example", ".invalid", ".test", ".localhost")


def is_test_address(address):
    domain = address.rpartition("@")[2].strip().lower()
    return domain in TEST_DOMAINS or domain.endswith(TEST_DOMAIN_ENDINGS)


def send_email(to, subject, body):
    """True when sent, or saved in console mode or for a test address"""
    if EMAIL["mode"] == "smtp" and not is_test_address(to):
        return send_smtp(to, subject, body)

    message = f"To: {to}\nSubject: {subject}\n\n{body}\n"
    try:
        print(message, flush=True)
    except UnicodeEncodeError:
        # console can't show some characters, such as emoji
        print(message.encode("ascii", "replace").decode(), flush=True)

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    unique_part = f"{time.time_ns() % 1_000_000:06d}"
    safe_address = re.sub(r"[^\w@.-]", "_", to)
    try:
        OUTBOX_FOLDER.mkdir(exist_ok=True)
        (OUTBOX_FOLDER / f"{timestamp}-{unique_part}-{safe_address}.txt").write_text(message, encoding="utf-8")
    except OSError:
        return False
    return True


def send_smtp(to, subject, body):
    message = EmailMessage()
    message["From"] = EMAIL["sender"] or EMAIL["username"]
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)

    try:
        with smtp_connection() as server:
            server.send_message(message)
    except (smtplib.SMTPException, OSError) as error:
        print(f"The email to {to} could not be sent: {error}", flush=True)
        return False
    return True


def smtp_connection():
    """a logged-in connection. security is starttls, ssl or none."""
    port = int(EMAIL["port"])
    context = ssl.create_default_context()

    if EMAIL["security"] == "ssl":
        server = smtplib.SMTP_SSL(EMAIL["host"], port, context=context, timeout=20)
    else:
        server = smtplib.SMTP(EMAIL["host"], port, timeout=20)
        if EMAIL["security"] == "starttls":
            server.starttls(context=context)

    # one login method only: login() retries another after a wrong password,
    # and gmail hangs up on the retry, hiding the real error
    if EMAIL["username"]:
        server.ehlo()
        server.user, server.password = EMAIL["username"], EMAIL_PASSWORD
        server.auth("PLAIN", server.auth_plain)
    return server


def ask_for_email_password():
    """in smtp mode, ask for the mail password (hidden) and check it works"""
    global EMAIL_PASSWORD

    if EMAIL["mode"] != "smtp":
        return

    sender = EMAIL["sender"] or EMAIL["username"]
    if not sender:
        sys.exit("Fill in username under [email] in config.ini, or set mode = console.")

    print(f"Emails will be sent from {sender} through {EMAIL['host']}:{EMAIL['port']}.")
    for _ in range(db.MAX_TRIES):
        if EMAIL["username"]:
            EMAIL_PASSWORD = getpass.getpass("Email password: ")
        try:
            with smtp_connection():
                return
        except (smtplib.SMTPException, OSError) as error:
            print(f"The mail server login failed: {error}")

    sys.exit("Stopped after three failed tries.")


def phone_text(number):
    """a US number as "(410) 555-0101". others unchanged."""
    us = re.fullmatch(r"\+?1?(\d{3})(\d{3})(\d{4})", number)
    return f"({us[1]}) {us[2]}-{us[3]}" if us else number


def contact_lines(contacts):
    if not contacts:
        return "  (none shared)"

    lines = []
    for contact in contacts:
        if contact["type"] == "phone":
            lines.append(f"  Phone: {phone_text(contact['value'])}")
        else:
            lines.append(f"  Email: {contact['value']}")
    return "\n".join(lines)


# ----- locations -----
# towns and ZIP codes from the GeoNames US file (data/US.zip, CC BY 4.0, geonames.org)

PLACES_FILE = db.BACKEND_FOLDER / "data" / "US.zip"


@functools.cache
def place_index():
    """lookups by ZIP code, town, state name and map square (whole degrees, for nearest ZIP)"""
    zip_codes = {}
    towns = {}
    state_codes = {}
    squares = {}

    with zipfile.ZipFile(PLACES_FILE) as archive:
        rows = archive.read("US.txt").decode("utf-8").splitlines()

    for row in rows:
        fields = row.split("\t")
        zip_code, town, state_name, state_code = fields[1:5]
        if not fields[9] or not fields[10]:
            continue

        point = (float(fields[9]), float(fields[10]))
        zip_codes[zip_code] = {"point": point, "name": f"{town}, {state_code} {zip_code}"}
        towns.setdefault(town.lower(), {}).setdefault(state_code.lower(), []).append(point)
        state_codes[state_name.lower()] = state_code.lower()
        squares.setdefault(square(*point), []).append({"latitude": point[0], "longitude": point[1], "zip": zip_code})

    return {"zip_codes": zip_codes, "towns": towns, "state_codes": state_codes, "squares": squares}


def square(latitude, longitude):
    return math.floor(latitude), math.floor(longitude)


def locate(text):
    """(latitude, longitude) for coordinates, a ZIP code or a US town, or None.

    such as "39.29, -76.61", "21201", "Towson", "Portland, ME" or "Portland, Maine".
    a town in several states picks the one with the most ZIP codes.
    """
    text = (text or "").strip().lower()

    coordinates = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)", text)
    if coordinates:
        return float(coordinates[1]), float(coordinates[2])

    places = place_index()

    zip_code = re.search(r"\b\d{5}\b", text)
    if zip_code:
        place = places["zip_codes"].get(zip_code[0])
        return place["point"] if place else None

    parts = [part.strip() for part in text.split(",")]
    town = parts[0]
    state = parts[1] if len(parts) > 1 else ""
    state = places["state_codes"].get(state, state)

    town_by_state = places["towns"].get(town, {})
    if state:
        points = town_by_state.get(state)
    elif town_by_state:
        points = max(town_by_state.values(), key=len)
    else:
        points = None

    if not points:
        return None

    latitude = sum(point[0] for point in points) / len(points)
    longitude = sum(point[1] for point in points) / len(points)
    return latitude, longitude


def nearest_zip(latitude, longitude):
    """the nearest ZIP code, or None when none is within about a degree"""
    here = {"latitude": latitude, "longitude": longitude}
    row, col = square(latitude, longitude)
    squares = place_index()["squares"]
    nearby = [
        place
        for row_step in (-1, 0, 1)
        for col_step in (-1, 0, 1)
        for place in squares.get((row + row_step, col + col_step), [])
    ]
    if not nearby:
        return None
    return min(nearby, key=lambda place: matching.distance_miles(here, place))["zip"]


def place_name(zip_code):
    """such as "Towson, MD 21204", or None"""
    place = place_index()["zip_codes"].get(zip_code or "")
    return place["name"] if place else None


# ----- matching -----

def run_matching(conn, account_id):
    """compare the account's active report with each candidate of the other type.

    pairs at or above the threshold are saved and both posters emailed once.
    saved pairs that no longer qualify are removed.
    """
    post = own_post(conn, account_id)
    if post is None or post["status"] != "active" or post["resolvedat"]:
        return

    describe_photos(conn, post)
    own_report = own_post(conn, account_id)
    kept_pairs = set()

    for other_report in find_candidates(conn, own_report):
        lost, found = matching.lost_and_found(own_report, other_report)
        compared = matching.compare_reports(lost, found)
        if compared is None:
            continue

        scores, reasons = compared
        saved = save_match(conn, lost["postid"], found["postid"], scores, reasons)
        if saved is None:
            continue

        kept_pairs.add((lost["postid"], found["postid"]))
        if not saved["notified"]:
            both_emailed = notify(conn, lost, found, scores["score"], reasons)
            update_notified(conn, lost["postid"], found["postid"], both_emailed)

    remove_stale_matches(conn, own_report, kept_pairs)


def find_candidates(conn, report):
    """active, open reports of the other type and the same species"""
    rows = db.query(
        conn,
        """
        SELECT PostID FROM Post
        WHERE PostType <> %s
          AND Status = 'active'
          AND ResolvedAt IS NULL
          AND lower(Species) = lower(%s)
        """,
        (report["posttype"], report["species"]),
    )
    return [load_report(conn, row["postid"]) for row in rows]


def save_match(conn, lost_id, found_id, scores, reasons):
    """save or update a pair at or above the threshold, or delete it. returns the row, or None."""
    pair = (lost_id, found_id)
    if scores["score"] < SETTINGS["match_threshold"]:
        db.query(conn, "DELETE FROM Match WHERE LostID = %s AND FoundID = %s", pair)
        return None

    return db.query(
        conn,
        """
        INSERT INTO Match (LostID, FoundID, ImageScore, TextScore, AttributeScore, Score, Explanation)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (LostID, FoundID) DO UPDATE
            SET ImageScore = EXCLUDED.ImageScore,
                TextScore = EXCLUDED.TextScore,
                AttributeScore = EXCLUDED.AttributeScore,
                Score = EXCLUDED.Score,
                Explanation = EXCLUDED.Explanation
        RETURNING *
        """,
        (*pair, scores["image"], scores["text"], scores["attribute"], scores["score"], reasons),
        one=True,
    )


def remove_stale_matches(conn, report, kept_pairs):
    """delete saved matches that no longer qualify. rejections are kept."""
    own_column = "LostID" if report["posttype"] == "lost" else "FoundID"
    rows = db.query(
        conn,
        f"""
        SELECT LostID, FoundID FROM Match
        WHERE {own_column} = %s AND 'rejected' NOT IN (LostDecision, FoundDecision)
        """,
        (report["postid"],),
    )
    for row in rows:
        pair = (row["lostid"], row["foundid"])
        if pair not in kept_pairs:
            db.query(conn, "DELETE FROM Match WHERE LostID = %s AND FoundID = %s", pair)


def update_notified(conn, lost_id, found_id, both_emailed):
    """mark notified once both posters are emailed. a failed email is tried again next run."""
    if both_emailed:
        db.query(conn, "UPDATE Match SET Notified = true WHERE LostID = %s AND FoundID = %s", (lost_id, found_id))


def notify(conn, lost, found, score, reasons):
    """email both posters. True only if both were sent."""
    lost_poster_emailed = send_match_email(conn, lost, found, score, reasons)
    found_poster_emailed = send_match_email(conn, found, lost, score, reasons)
    return lost_poster_emailed and found_poster_emailed


def send_match_email(conn, own_report, other_report, score, reasons):
    recipient = db.two_factor_email(conn, own_report["accountid"])
    if recipient is None:
        return False

    body = build_match_email(own_report, other_report, score, reasons, db.contacts(conn, other_report["accountid"]))
    return send_email(recipient["emailaddress"], "Possible match for your pet report", body)


def build_match_email(own_report, other_report, score, reasons, other_contacts):
    miles = matching.distance_miles(own_report, public_copy(other_report))
    return (
        f"A {other_report['posttype']}-pet report may match your report \"{own_report['title']}\".\n\n"
        f"Possible match: \"{other_report['title']}\" ({matching.percent(score)}% match, {miles:.1f} miles away)\n\n"
        f"Why it was suggested (+ agrees, - differs):\n{reasons}\n\n"
        f"The other poster's contact details:\n{contact_lines(other_contacts)}\n\n"
        f"Compare the two reports at {SITE_ADDRESS}/matches.html\n"
        "This is only a suggestion. You decide whether it is the same animal.\n"
    )


# ----- the signed-in poster's page -----

def my_page(conn, account_id):
    """report, contacts and matches, best match first"""
    report = own_post(conn, account_id)
    if report is None:
        return {}

    return {"report": report, "contacts": db.contacts(conn, account_id), "matches": list_matches(conn, report)}


def list_matches(conn, report):
    """best first, without rejected or closed ones. confirming shows all of the other poster's contacts."""
    if report["posttype"] == "lost":
        own_column, other_column, own_decision = "LostID", "FoundID", "LostDecision"
    else:
        own_column, other_column, own_decision = "FoundID", "LostID", "FoundDecision"

    rows = db.query(
        conn,
        f"""
        SELECT Match.{other_column} AS otherpostid, Score, Explanation, {own_decision} AS decision
        FROM Match
        JOIN Post ON Post.PostID = Match.{other_column}
        WHERE Match.{own_column} = %s
          AND {own_decision} <> 'rejected'
          AND Post.Status = 'active'
          AND Post.ResolvedAt IS NULL
        ORDER BY Score DESC
        """,
        (report["postid"],),
    )

    matches = []
    for row in rows:
        other_report = load_report(conn, row["otherpostid"])
        if row["decision"] == "confirmed":
            contacts = db.contacts(conn, other_report["accountid"])
        else:
            contacts = public_contacts(conn, other_report["accountid"])

        public_report = public_copy(other_report)
        matches.append({
            "score": row["score"],
            "explanation": row["explanation"],
            "decision": row["decision"],
            "report": public_report,
            "miles": matching.distance_miles(report, public_report),
            "contacts": contacts,
        })
    return matches


def decide_match(conn, account_id, other_post_id, decision):
    """confirmed or rejected. confirming emails the other poster your contacts."""
    if decision not in ("confirmed", "rejected"):
        raise ValidationError("The decision must be confirmed or rejected.")

    own_report = own_post(conn, account_id)
    other_report = load_report(conn, other_post_id)
    if own_report is None or other_report is None:
        raise ValidationError("That match no longer exists.")

    lost, found = matching.lost_and_found(own_report, other_report)
    own_decision = "LostDecision" if own_report["posttype"] == "lost" else "FoundDecision"
    updated = db.query(
        conn,
        f"UPDATE Match SET {own_decision} = %s WHERE LostID = %s AND FoundID = %s RETURNING Score",
        (decision, lost["postid"], found["postid"]),
        one=True,
    )
    if updated is None:
        raise ValidationError("That match no longer exists.")

    recipient = db.two_factor_email(conn, other_report["accountid"])
    if decision == "confirmed" and recipient:
        body = (
            f"The poster of \"{own_report['title']}\" believes it may describe the same animal as "
            f"your report \"{other_report['title']}\".\n\n"
            f"Their contact details:\n{contact_lines(db.contacts(conn, account_id))}\n\n"
            f"See the match at {SITE_ADDRESS}/matches.html\n"
        )
        send_email(recipient["emailaddress"], "A possible match was confirmed", body)


def public_contacts(conn, account_id):
    return [contact for contact in db.contacts(conn, account_id) if contact["visibility"] == "public"]


# ----- editing, closing and deleting -----

def update_report(conn, account_id, report):
    """replace the details, add new photos, match again"""
    post = own_post(conn, account_id)
    if post is None:
        raise ValidationError("This account has no report.")

    if report.lost_or_found_at > post["createdat"]:
        raise ValidationError("The date and time cannot be after the report was first posted.", "last_seen_at")

    db.query(
        conn,
        """
        UPDATE Post
        SET Title = %s, Description = %s, Species = %s, Breed = %s, Weight = %s, Sex = %s,
            Latitude = %s, Longitude = %s, PlaceID = %s, LostOrFoundAt = %s
        WHERE PostID = %s
        """,
        (report.title, report.description, report.species, report.breed, report.weight,
         report.sex, report.latitude, report.longitude,
         nearest_zip(report.latitude, report.longitude), report.lost_or_found_at, post["postid"]),
    )
    db.query(conn, "DELETE FROM PetColor WHERE PostID = %s", (post["postid"],))
    db.query(conn, "DELETE FROM PetMarking WHERE PostID = %s", (post["postid"],))
    save_details(conn, post["postid"], report)

    record_activity(conn, account_id)
    run_matching(conn, account_id)


def close_report(conn, account_id):
    """pet is home. closed reports leave search and matching."""
    db.query(conn, "UPDATE Post SET ResolvedAt = now() WHERE AccountID = %s AND ResolvedAt IS NULL", (account_id,))
    record_activity(conn, account_id)


def delete_account(conn, account_id):
    """delete the account and everything in it. returns its photo folders, to remove after commit."""
    rows = db.query(
        conn,
        """
        SELECT DISTINCT split_part(FilePath, '/', 1) AS folder
        FROM Photo JOIN Post USING (PostID)
        WHERE Post.AccountID = %s
        """,
        (account_id,),
    )
    db.query(conn, "DELETE FROM Account WHERE AccountID = %s", (account_id,))
    return [db.UPLOADS_FOLDER / row["folder"] for row in rows]


def expired_accounts(conn):
    """never verified in time, or inactive too long. admins are kept. blank inactive_days means never."""
    rows = db.query(
        conn,
        """
        SELECT Account.AccountID
        FROM Account LEFT JOIN Post USING (AccountID)
        WHERE NOT EXISTS (SELECT 1 FROM Admin WHERE Admin.AccountID = Account.AccountID)
          AND (
              (Post.Status = 'unverified' AND Post.CreatedAt < now() - %s::float * interval '1 hour')
              OR Account.LastActiveAt < now() - %s::float * interval '1 day'
          )
        """,
        (SETTINGS["unverified_hours"], SETTINGS["inactive_days"]),
    )
    return [row["accountid"] for row in rows]


# ----- moderation -----
# an admin is an account with a row in Admin. it signs in like a poster but has no report.

MODERATION_ACTIONS = {"hide": "hidden", "unhide": "unhidden", "delete": "deleted"}


def create_admin(conn, email):
    """returns the new account number"""
    account_number = new_account_number()
    account_id = create_account(conn, hash_account_number(account_number))
    contact_id = add_email(conn, account_id, email, "email_only")
    set_two_factor_email(conn, account_id, contact_id)
    db.insert(conn, "Admin", AccountID=account_id)
    return account_number


def is_admin(conn, account_id):
    return db.query(conn, "SELECT 1 FROM Admin WHERE AccountID = %s", (account_id,), one=True) is not None


def admin_page(conn):
    """every report with all contacts, newest first, and the latest moderation"""
    rows = db.query(conn, "SELECT PostID, AccountID FROM Post ORDER BY CreatedAt DESC")
    reports = [
        {"report": load_report(conn, row["postid"]), "contacts": db.contacts(conn, row["accountid"])}
        for row in rows
    ]
    history = db.query(
        conn,
        """
        SELECT ActionAt, ActionType, 'report ' || PostID AS target FROM PostModeration
        UNION ALL
        SELECT ActionAt, ActionType, 'account ' || AccountID FROM AccountModeration
        ORDER BY ActionAt DESC LIMIT 20
        """,
    )
    return {"reports": reports, "history": history}


def moderate(conn, admin_id, post_id, action):
    """hide, unhide or delete (the whole account), and log it. returns photo folders to remove after commit."""
    if action not in MODERATION_ACTIONS:
        raise ValidationError("Choose hide, unhide or delete.")

    post = db.query(conn, "SELECT AccountID, Status FROM Post WHERE PostID = %s", (post_id,), one=True)
    if post is None:
        raise ValidationError("That report no longer exists.")

    folders = []
    if action == "hide":
        if post["status"] != "active":
            raise ValidationError("Only active reports can be hidden.")
        db.query(conn, "UPDATE Post SET Status = 'hidden' WHERE PostID = %s", (post_id,))
    elif action == "unhide":
        if post["status"] != "hidden":
            raise ValidationError("That report is not hidden.")
        db.query(conn, "UPDATE Post SET Status = 'active' WHERE PostID = %s", (post_id,))
    else:
        folders = delete_account(conn, post["accountid"])
        db.insert(conn, "AccountModeration", AdminID=admin_id, AccountID=post["accountid"], ActionType="deleted")

    db.insert(conn, "PostModeration", AdminID=admin_id, PostID=post_id, ActionType=MODERATION_ACTIONS[action])
    return folders


# ----- AI descriptions of photos -----

def describe_photos(conn, report):
    """save the AI's species, breed and color guesses and a description for each new photo"""
    rows = db.query(
        conn,
        "SELECT PhotoID, FilePath FROM Photo WHERE PostID = %s AND NOT AIReviewStatus",
        (report["postid"],),
    )
    for row in rows:
        guess = ai.describe_photo(db.UPLOADS_FOLDER / row["filepath"])
        if guess is None:
            continue

        for name, key in (("species", "species"), ("breed", "breeds"), ("color", "colors")):
            for value, confidence in guess[key]:
                db.insert(
                    conn,
                    "AIAttribute",
                    PostID=report["postid"],
                    AttributeName=name,
                    AttributeValue=value,
                    Confidence=confidence,
                    ModelVersion=ai.MODEL_VERSION,
                )

        db.insert(
            conn,
            "PhotoAIDescription",
            PostID=report["postid"],
            PhotoID=row["photoid"],
            AIDescription=photo_description(guess),
        )
        db.query(
            conn,
            "UPDATE Photo SET AIReviewStatus = true, ModelVersion = %s WHERE PostID = %s AND PhotoID = %s",
            (ai.MODEL_VERSION, report["postid"], row["photoid"]),
        )


def photo_description(guess):
    """such as "Photo of a tan and white dog that may be a Beagle, a Basset Hound or a Harrier." """
    colors = in_words([color for color, _ in guess["colors"]])
    sentence = "Photo of " + with_article(f"{colors} {guess['species'][0][0]}")

    breeds = [with_article(breed) for breed, _ in guess["breeds"]]
    if breeds:
        sentence += " that may be " + in_words(breeds, "or")
    return sentence + "."


def with_article(word):
    return ("an " if word[:1].lower() in "aeiou" else "a ") + word


def in_words(items, last_word="and"):
    """such as "a, b or c" """
    if len(items) < 2:
        return "".join(items)
    return ", ".join(items[:-1]) + f" {last_word} " + items[-1]


# ----- browsing -----

# match, image, text and attribute rate against the signed-in poster's report
AI_SORTS = ("match", "image", "text", "attribute")
SORTS = AI_SORTS + ("distance", "last_seen")


def search_reports(conn, post_type="", species="", breed="", sex="", colors="",
                   date_from="", date_to="", min_weight="", max_weight="",
                   center=None, radius_miles="", own_report=None, sort="", page="1"):
    """one page of active reports that pass every filter given. all filters are optional.

    center: (latitude, longitude). reports more than radius_miles away are left out.
    own_report: the signed-in poster's report. left out, rated against, and the center
    when no location is typed. default sort: AI match when signed in, else last seen.
    """
    conditions = ["Status = 'active'", "ResolvedAt IS NULL"]
    values = []

    def require(condition, value):
        conditions.append(condition)
        values.append(value)

    if post_type in ("lost", "found"):
        require("PostType = %s", post_type)

    if own_report is not None:
        require("PostID <> %s", own_report["postid"])

    if species.strip():
        require("lower(Species) = %s", known_species(species))

    if breed.strip():
        require("Breed ILIKE %s", f"%{breed.strip()}%")

    if sex in ("male", "female"):
        require("Sex = %s", sex)

    color_list = [color.strip().lower() for color in colors.split(",") if color.strip()]
    if color_list:
        require("PostID IN (SELECT PostID FROM PetColor WHERE Color = ANY(%s))", matching.same_color_words(color_list))

    first_day = check_date(date_from, "date_from", "The start date")
    last_day = check_date(date_to, "date_to", "The end date")
    if first_day and last_day and first_day > last_day:
        raise ValidationError("The start date is after the end date.", "date_from")
    if first_day:
        require("LostOrFoundAt::date >= %s", first_day)
    if last_day:
        require("LostOrFoundAt::date <= %s", last_day)

    lightest = check_number(min_weight, "min_weight", "The minimum weight", 0, MAX_POUNDS, required=False)
    heaviest = check_number(max_weight, "max_weight", "The maximum weight", 0, MAX_POUNDS, required=False)
    if lightest is not None:
        require("Weight >= %s", lightest)
    if heaviest is not None:
        require("Weight <= %s", heaviest)

    rows = db.query(
        conn,
        "SELECT PostID FROM Post WHERE " + " AND ".join(conditions) + " ORDER BY LostOrFoundAt DESC",
        values,
    )
    reports = [load_report(conn, row["postid"]) for row in rows]

    if center is not None:
        radius = check_number(radius_miles, "radius", "The search distance", 1, 500)
        here = {"latitude": center[0], "longitude": center[1]}
        reports = [report for report in reports if matching.distance_miles(here, public_copy(report)) <= radius]
    elif own_report is not None:
        center = (own_report["latitude"], own_report["longitude"])

    if sort not in SORTS or (sort in AI_SORTS and own_report is None):
        sort = "match" if own_report is not None else "last_seen"
    if sort == "distance" and center is None:
        raise ValidationError("Type a location to sort by distance.", "location")

    results = [rated_result(report, own_report, center) for report in reports]
    sort_results(results, sort)

    per_page = int(SETTINGS["reports_per_page"])
    pages = max(1, math.ceil(len(results) / per_page))
    page = min(int(check_number(page, "page", "The page", 1, 1_000_000, required=False) or 1), pages)

    shown = results[(page - 1) * per_page:page * per_page]
    for result in shown:
        result["contacts"] = public_contacts(conn, result["report"]["accountid"])

    return {
        "reports": shown,
        "total": len(results),
        "page": page,
        "pages": pages,
        "sort": sort,
        "signed_in": own_report is not None,
    }


def rated_result(report, own_report, center):
    """a public copy of the report, its miles from the center, and match scores against own_report
    (the same scores as matching) when it could match: the other type and the same species"""
    result = {"report": public_copy(report), "miles": None, "scores": None, "explanation": None}
    if center is not None:
        result["miles"] = matching.distance_miles({"latitude": center[0], "longitude": center[1]}, result["report"])

    could_match = (
        own_report is not None
        and report["posttype"] != own_report["posttype"]
        and report["species"].lower() == own_report["species"].lower()
    )
    if could_match:
        compared = matching.compare_reports(*matching.lost_and_found(own_report, report))
        if compared is None:
            result["explanation"] = "- Too far from your report to be rated"
        else:
            result["scores"], result["explanation"] = compared
    return result


def sort_results(results, sort):
    """in place. ratings highest first, unrated last."""
    if sort == "last_seen":
        results.sort(key=lambda result: result["report"]["lostorfoundat"], reverse=True)
    elif sort == "distance":
        results.sort(key=lambda result: result["miles"])
    else:
        key = "score" if sort == "match" else sort

        def rating(result):
            value = result["scores"][key] if result["scores"] else None
            return value is None, -(value or 0)

        results.sort(key=rating)
