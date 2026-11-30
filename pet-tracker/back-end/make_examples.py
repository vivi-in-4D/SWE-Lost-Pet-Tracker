r"""
add 13 example reports for testing. stop the server first, then in the back-end folder:

    .venv\Scripts\python make_examples.py      (linux: .venv/bin/python make_examples.py)

asks for the database password and server passphrase. each report goes through the site's
own checks, verification and matching. run once after database.py --reset.

posters are example1@example.com to example13@example.com, a test domain, so their emails stay
in dev-outbox and the server window. to sign in as one, use their account number (saved in
example-accounts.txt) and read the code there. photo credits: data/example-photos/CREDITS.txt
"""

import contextlib
import io
import re
import secrets
import sys
from datetime import datetime, timedelta
from types import SimpleNamespace

import backend
import database as db
import server
from PIL import Image, ImageOps

PHOTOS_FOLDER = db.BACKEND_FOLDER / "data" / "example-photos"
ACCOUNTS_FILE = db.BACKEND_FOLDER / "example-accounts.txt"

# (type, title, species, breed, colors, markings, details, place, days ago, pounds, sex, photo, change, phone)
# change: mirror or crop, so a found pet's photo is not the lost one's exact file
EXAMPLES = [
    ("lost", "Lost black dog with a white chest", "dog", "", "black, white", "white chest patch",
     "Wearing a gray harness. Friendly but shy with men.", "Towson, MD", 3, 48, "male", "black-dog.jpg", "", "410-555-0101"),
    ("found", "Found black dog in a gray harness", "dog", "", "black", "white patch on chest",
     "Found running near the light rail station. Very friendly.", "21093", 1, 44, "male", "black-dog.jpg", "mirror", ""),
    ("lost", "Lost beagle Richard", "dog", "Beagle", "tan, white, black", "white tip on tail",
     "Answers to Richard. Loud bark, loves food.", "Parkville, MD", 4, 24, "male", "beagle-lost.jpg", "", ""),
    ("found", "Found beagle at the fence", "dog", "", "tan, white", "",
     "Was trying to get through a chain link fence. No collar.", "21234", 2, 26, "male", "beagle-found.jpg", "", "410-555-0104"),
    ("lost", "Lost orange tabby cat", "cat", "", "orange", "white chin",
     "Indoor cat, slipped out the back door. Green eyes.", "21218", 5, 10, "female", "tabby.jpg", "", ""),
    ("found", "Found orange cat on our porch", "cat", "", "orange, white", "",
     "Sitting on the porch for two days. Green eyes, very calm.", "21212", 2, 9, "female", "tabby.jpg", "crop", ""),
    ("lost", "Lost gray British Shorthair", "cat", "British Shorthair", "gray", "",
     "Copper eyes, round face. Microchipped.", "Catonsville, MD", 6, 12, "male", "gray-cat.jpg", "", ""),
    ("found", "Found white and brown rabbit", "rabbit", "", "white, brown", "brown patches on back",
     "Found in a backyard garden eating lettuce.", "Towson, MD", 1, 4.5, "", "rabbit.jpg", "", ""),
    ("found", "Found husky with blue eyes", "dog", "Siberian Husky", "gray, white", "",
     "Blue eyes, no tags. Pulls hard on a leash.", "Pikesville, MD", 2, 55, "female", "husky.jpg", "", "410-555-0109"),
    ("lost", "Lost golden retriever", "dog", "Golden Retriever", "cream", "",
     "Lost at the beach. Older dog with a gray muzzle.", "Ocean City, MD", 7, 65, "female", "golden.jpg", "", ""),
    ("lost", "Lost blue budgie", "bird", "Budgerigar", "blue, white, black", "",
     "Flew out an open window. Says hello.", "Towson, MD", 2, 0.09, "", "parrot.jpg", "", ""),
    ("found", "Found yellow Labrador", "dog", "Labrador Retriever", "cream", "",
     "Found at the park off the trail. Red collar, no tag.", "Cockeysville, MD", 1, 70, "male", "labrador.jpg", "", ""),
    ("lost", "Lost yellow lab Buddy", "dog", "", "yellow", "",
     "Red collar. Loves tennis balls.", "21093", 3, 68, "male", "labrador.jpg", "crop", "410-555-0113"),
]


def main():
    db.ask_for_password()
    backend.SECRET_KEY = db.ask_for_server_key()
    codes = keep_codes()

    with db.connect() as conn:
        if db.query(conn, "SELECT 1 FROM Email WHERE EmailAddress = %s", (address(1),), one=True):
            sys.exit("The example reports are already in the database.")

    print("Adding the example reports. The AI looks at each photo, so this takes a minute or two.")
    lines = []
    for number, example in enumerate(EXAMPLES, start=1):
        account_number = add_example(number, example, codes)
        lines.append(f"{account_number}  {address(number)}  {example[1]}")
        print(f"{number:2}. {lines[-1]}")

    ACCOUNTS_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Done. The account numbers are saved in {ACCOUNTS_FILE.name}.")


def keep_codes():
    """keep each code by address, and save the emails without printing them"""
    codes = {}
    send_email = backend.send_email

    def save_quietly(to, subject, body):
        code = re.search(r"verification code is (\d{6})", body)
        if code:
            codes[to] = code[1]
        with contextlib.redirect_stdout(io.StringIO()):
            return send_email(to, subject, body)

    backend.send_email = save_quietly
    return codes


def address(number):
    return f"example{number}@example.com"


def add_example(number, example, codes):
    """submit one report the way the site does, then verify it"""
    (post_type, title, species, breed, colors, markings, details,
     place, days_ago, weight, sex, photo, change, phone) = example

    when = datetime.now() - timedelta(days=days_ago, hours=number)
    fields = SimpleNamespace(
        report_title=title, species=species, breed=breed, colors=colors, markings=markings,
        details=details, location=place, weight=weight, sex=sex,
        last_seen_at=when.strftime("%Y-%m-%dT%H:%M"),
    )
    report = server.build_report(fields, backend.LostPetReport() if post_type == "lost" else backend.FoundPetReport())

    folder = db.UPLOADS_FOLDER / secrets.token_hex(16)
    folder.mkdir(parents=True)
    file_path = f"{folder.name}/1.jpg"
    save_photo(PHOTOS_FOLDER / photo, db.UPLOADS_FOLDER / file_path, change)
    report.upload_photo(file_path)

    email = address(number)
    phone_visibility = "public" if number % 2 else "email_only"
    email_visibility = "email_only" if number % 3 else "public"

    with db.connect() as conn:
        account_number = backend.create_report(conn, report, email, email_visibility, phone, phone_visibility)

    with db.connect() as conn:
        account = backend.find_account(conn, account_number)
        backend.verify_auth_code(conn, account["accountid"], codes[email])
        backend.run_matching(conn, account["accountid"])

    return account_number


def save_photo(source, target, change):
    """copy a photo, mirrored or cropped, at most 1280 pixels"""
    image = ImageOps.exif_transpose(Image.open(source)).convert("RGB")
    if change == "mirror":
        image = ImageOps.mirror(image)
    elif change == "crop":
        width, height = image.size
        image = image.crop((width // 10, height // 10, width - width // 20, height - height // 20))

    image.thumbnail((1280, 1280))
    image.save(target, "JPEG", quality=88)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nStopped.")
