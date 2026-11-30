"""
the web server.

    python server.py               start the site

administrators are added with python database.py --add-admin.
settings are in config.ini. it asks for the database password, the server passphrase
and, in smtp mode, the email password.

routes:

    GET  /api/animals        species and breed lists
    POST /api/reports        submit a lost or found report
    POST /api/suggest        suggest a species or breed from a photo
    POST /api/code           email a new code
    POST /api/signin         check a code and sign in
    POST /api/signout        sign out
    GET  /api/my             the signed-in poster's report and matches
    POST /api/my/update      edit the report
    POST /api/my/close       mark the pet as found
    POST /api/my/delete      delete the report and account
    POST /api/my/decide      confirm or reject a match
    POST /api/browse         search active reports
    GET  /api/admin          every report and the latest moderation
    POST /api/admin/moderate hide, unhide or delete a report

everything else comes from the front-end folder.
"""

import io
import re
import secrets
import shutil
import sys
import threading
import time
from typing import Annotated

import psycopg
import uvicorn
from fastapi import FastAPI, File, Form, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps
from pydantic import BaseModel

import ai
import backend
import database as db


FRONTEND_FOLDER = db.BACKEND_FOLDER.parent / "front-end"
SESSION_COOKIE = "session"
CLEANUP_SECONDS = 60 * 60

MAX_PHOTOS = 5
MAX_PHOTO_BYTES = 10 * 1024 * 1024
MAX_PHOTO_PIXELS = 50_000_000
MIN_PHOTO_SIDE = 64
PHOTO_EXTENSIONS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}

# no automatic API pages, since this is a public site
app = FastAPI(title="Lost Pet Tracker", docs_url=None, redoc_url=None, openapi_url=None)


class ReportFields(BaseModel):
    report_title: str = ""
    species: str = ""
    breed: str = ""
    weight: str = ""
    sex: str = ""
    location: str = ""
    last_seen_at: str = ""
    colors: str = ""
    markings: str = ""
    details: str = ""


class NewReport(ReportFields):
    post_type: str = "lost"
    email_address: str = ""
    email_visibility: str = "email_only"
    phone_number: str = ""
    phone_visibility: str = "email_only"


@app.middleware("http")
async def security_headers(request, call_next):
    """browsers load nothing from other sites, never guess file types, and never show the site in a frame"""
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


# ----- routes -----

@app.post("/api/reports")
def submit_report(fields: Annotated[NewReport, Form()], photo: Annotated[list[UploadFile], File()] = ()):
    """save a report as unverified and email a code"""
    if fields.post_type not in ("lost", "found"):
        raise backend.ValidationError("The report type must be 'lost' or 'found'.", "post_type")

    blank = backend.FoundPetReport() if fields.post_type == "found" else backend.LostPetReport()
    report = build_report(fields, blank)

    account_number = store_photos_then(
        photo,
        report,
        lambda conn: backend.create_report(
            conn,
            report,
            fields.email_address,
            fields.email_visibility,
            fields.phone_number,
            fields.phone_visibility,
        ),
    )
    return {
        "account_number": account_number,
        "message": "Report received. A verification code has been sent to your email address.",
    }


@app.get("/api/animals")
def animals():
    return {"breeds": ai.breed_lists()}


@app.post("/api/suggest")
def suggest(photo: Annotated[UploadFile, File()], what: str = Form("breed"), species: str = Form("")):
    """the AI's three likeliest species or breeds for a photo"""
    guesses = ai.suggest(photo.file.read(MAX_PHOTO_BYTES), what, species)
    if guesses is None:
        raise backend.ValidationError("Suggestions are not available for that photo.", "photo")
    if not guesses:
        raise backend.ValidationError("Breed suggestions need a species that has a breed list, such as dog or cat.", "species")

    return {"suggestions": [{"name": name, "share": share} for name, share in guesses]}


@app.post("/api/code")
def request_code(account_number: str = Form("")):
    """same reply whether or not the account exists"""
    with db.connect() as conn:
        account = backend.find_account(conn, account_number)
        if account:
            backend.email_new_code(conn, account["accountid"], account_number)

    return {"message": "If that account number exists, a code has been sent to its email address."}


@app.post("/api/signin")
def sign_in(response: Response, account_number: str = Form(""), code: str = Form("")):
    """a correct code activates the report, runs matching and signs in"""
    code_accepted = False

    with db.connect() as conn:
        account = backend.find_account(conn, account_number)
        if account:
            code_accepted = backend.verify_auth_code(conn, account["accountid"], code)
        if code_accepted:
            backend.run_matching(conn, account["accountid"])

    # after the block, so a wrong guess is still saved
    if not code_accepted:
        raise backend.ValidationError("That code is incorrect, expired or already used. Ask for a new one.", "code")

    response.set_cookie(
        SESSION_COOKIE,
        backend.make_session(account["accountid"]),
        max_age=backend.SESSION_MINUTES * 60,
        httponly=True,
        samesite="lax",
    )
    return {"message": "You are signed in."}


@app.post("/api/signout")
def sign_out(response: Response):
    response.delete_cookie(SESSION_COOKIE)
    return {"message": "You are signed out."}


@app.get("/api/my")
def my_page(request: Request):
    """empty when signed out"""
    account_id = backend.read_session(request.cookies.get(SESSION_COOKIE))
    if account_id is None:
        return {}

    with db.connect() as conn:
        return backend.my_page(conn, account_id)


@app.post("/api/my/update")
def update_report(request: Request, fields: Annotated[ReportFields, Form()], photo: Annotated[list[UploadFile], File()] = ()):
    account_id = signed_in_account(request)
    report = build_report(fields, backend.PetReport())
    store_photos_then(photo, report, lambda conn: backend.update_report(conn, account_id, report))
    return {"message": "Your report is updated."}


@app.post("/api/my/close")
def close_report(request: Request):
    account_id = signed_in_account(request)
    with db.connect() as conn:
        backend.close_report(conn, account_id)

    return {"message": "Your report is marked as found. Welcome home!"}


@app.post("/api/my/delete")
def delete_report(request: Request, response: Response):
    account_id = signed_in_account(request)
    with db.connect() as conn:
        folders = backend.delete_account(conn, account_id)

    remove_folders(folders)
    response.delete_cookie(SESSION_COOKIE)
    return {"message": "Your report and account are deleted."}


@app.post("/api/my/decide")
def decide_match(request: Request, other_post_id: int = Form(...), decision: str = Form("")):
    account_id = signed_in_account(request)
    with db.connect() as conn:
        backend.decide_match(conn, account_id, other_post_id, decision)

    return {"message": "Thank you. Your answer is saved."}


@app.post("/api/browse")
def browse_reports(
    request: Request,
    post_type: str = Form(""),
    species: str = Form(""),
    breed: str = Form(""),
    sex: str = Form(""),
    colors: str = Form(""),
    location: str = Form(""),
    radius: str = Form("10"),
    date_from: str = Form(""),
    date_to: str = Form(""),
    min_weight: str = Form(""),
    max_weight: str = Form(""),
    sort: str = Form(""),
    page: str = Form("1"),
):
    """one page of results. signed-in posters also see ratings against their own report."""
    center = find_location(location) if location.strip() else None

    account_id = backend.read_session(request.cookies.get(SESSION_COOKIE))
    with db.connect() as conn:
        own_report = backend.own_post(conn, account_id) if account_id else None
        return backend.search_reports(
            conn,
            post_type=post_type,
            species=species,
            breed=breed,
            sex=sex,
            colors=colors,
            date_from=date_from,
            date_to=date_to,
            min_weight=min_weight,
            max_weight=max_weight,
            center=center,
            radius_miles=radius,
            own_report=own_report,
            sort=sort,
            page=page,
        )


@app.get("/api/admin")
def admin_page(request: Request):
    """empty when signed out"""
    if backend.read_session(request.cookies.get(SESSION_COOKIE)) is None:
        return {}

    with db.connect() as conn:
        signed_in_admin(request, conn)
        return backend.admin_page(conn)


@app.post("/api/admin/moderate")
def moderate(request: Request, post_id: int = Form(...), action: str = Form("")):
    with db.connect() as conn:
        admin_id = signed_in_admin(request, conn)
        folders = backend.moderate(conn, admin_id, post_id, action)

    remove_folders(folders)
    messages = {
        "hide": "The report is hidden.",
        "unhide": "The report is visible again.",
        "delete": "The report and its account are deleted.",
    }
    return {"message": messages[action]}


# ----- errors -----
# every error reaches the page as {"error": "...", "field": "..."}

@app.exception_handler(backend.ValidationError)
async def input_rejected(request, error):
    return JSONResponse({"error": error.message, "field": error.field}, status_code=400)


@app.exception_handler(psycopg.Error)
async def database_error(request, error):
    if isinstance(error, (psycopg.errors.IntegrityError, psycopg.errors.DataError)):
        return JSONResponse({"error": "The database did not accept that information.", "field": None}, status_code=400)
    return JSONResponse({"error": "The database could not be reached.", "field": None}, status_code=500)


# ----- helpers -----

def signed_in_account(request):
    account_id = backend.read_session(request.cookies.get(SESSION_COOKIE))
    if account_id is None:
        raise backend.ValidationError("You are signed out. Sign in again to continue.")
    return account_id


def signed_in_admin(request, conn):
    account_id = signed_in_account(request)
    if not backend.is_admin(conn, account_id):
        raise backend.ValidationError("This account is not an administrator.")
    return account_id


def build_report(fields, report):
    """fill a PetReport from the form. each setter checks its input."""
    report.set_pet_info(fields.report_title, fields.species, fields.breed)
    report.set_location(*find_location(fields.location))
    report.set_pet_details(fields.weight, fields.sex)
    report.set_last_seen_time(fields.last_seen_at)
    report.description = fields.details.strip() or None

    for color in split_list(fields.colors, r",|;|/|&|\band\b"):
        report.add_color(color)
    if not report.colors:
        raise backend.ValidationError("Enter at least one color.", "colors")

    for marking in split_list(fields.markings, r",|;"):
        report.add_marking(marking)

    return report


def find_location(text):
    place = backend.locate(text)
    if place is None:
        raise backend.ValidationError(
            "That location could not be found. Type a US town and state such as "
            "New York, NY, a ZIP code such as 10001, or coordinates such as 40.75, -73.99.",
            "location",
        )
    return place


def split_list(text, separators):
    """such as "Tan and white" to ["Tan", "white"]"""
    parts = re.split(separators, text, flags=re.IGNORECASE)
    return [part.strip() for part in parts if part.strip()]


def store_photos_then(uploads, report, action):
    """save the photos in a new folder, then return action(conn). the folder is removed if anything fails."""
    folder = db.UPLOADS_FOLDER / secrets.token_hex(16)
    try:
        save_photos(uploads, report, folder)
        with db.connect() as conn:
            return action(conn)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def save_photos(uploads, report, folder):
    chosen = [upload for upload in uploads if upload.filename]
    if len(chosen) > MAX_PHOTOS:
        raise backend.ValidationError(f"Choose up to {MAX_PHOTOS} photos.", "photo")

    for number, upload in enumerate(chosen, start=1):
        data = upload.file.read(MAX_PHOTO_BYTES + 1)
        if not data or len(data) > MAX_PHOTO_BYTES:
            raise backend.ValidationError("Each photo must be under 10 MB and not empty.", "photo")

        image = open_photo(data)
        file_path = f"{folder.name}/{number}{PHOTO_EXTENSIONS[image.format]}"
        report.upload_photo(file_path)

        # saving a fresh copy drops the metadata, such as where the photo was taken.
        # exif_transpose first turns sideways phone photos upright.
        folder.mkdir(parents=True, exist_ok=True)
        ImageOps.exif_transpose(image).save(db.UPLOADS_FOLDER / file_path, image.format, quality=90)


def open_photo(data):
    """the photo, fully read, or a message when it is not a whole JPG, PNG or WEBP of a sensible size"""
    too_large = backend.ValidationError("Each photo must be under 50 megapixels.", "photo")
    try:
        image = Image.open(io.BytesIO(data))
        if image.width * image.height > MAX_PHOTO_PIXELS:
            raise too_large
        image.load()
    except backend.ValidationError:
        raise
    except Image.DecompressionBombError:
        raise too_large from None
    except Exception:
        image = None

    if image is None or image.format not in PHOTO_EXTENSIONS:
        raise backend.ValidationError("Each photo must be a JPG, PNG or WEBP image.", "photo")
    if min(image.size) < MIN_PHOTO_SIDE:
        raise backend.ValidationError(f"Each photo must be at least {MIN_PHOTO_SIDE} pixels wide and tall.", "photo")
    return image


def remove_folders(folders):
    for folder in folders:
        shutil.rmtree(folder, ignore_errors=True)


def clean_up_forever():
    """every hour, delete accounts never verified or inactive too long"""
    while True:
        try:
            folders = []
            with db.connect() as conn:
                for account_id in backend.expired_accounts(conn):
                    folders += backend.delete_account(conn, account_id)
            remove_folders(folders)
        except psycopg.Error as error:
            print(f"Automatic deletion failed and will be tried again in an hour: {error}")

        time.sleep(CLEANUP_SECONDS)


# ----- pages and photos -----

db.UPLOADS_FOLDER.mkdir(exist_ok=True)
app.mount("/uploads", StaticFiles(directory=db.UPLOADS_FOLDER), name="uploads")
app.mount("/", StaticFiles(directory=FRONTEND_FOLDER, html=True), name="pages")


def main():
    port = int(db.CONFIG["site"]["port"])

    db.ask_for_password()
    backend.SECRET_KEY = db.ask_for_server_key()
    backend.ask_for_email_password()

    if ai.ENABLED:
        print("Loading the AI models...")
        ai.models()

    threading.Thread(target=clean_up_forever, daemon=True).start()

    print(f"The site is running at http://localhost:{port}. Press Ctrl+C to stop it.")
    uvicorn.run(app, host="127.0.0.1", port=port)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nStopped.")
