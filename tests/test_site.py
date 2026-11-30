"""
whole-system tests through the website's routes, like a browser (IT-xx).
none of them use the AI models, so they are quick and give the same results everywhere.
"""

import contextlib
import io
import unittest
import zlib
from datetime import datetime, timedelta

from PIL import Image
from support import DatabaseTest, SiteTest, backend, complete_report, db, form, png


class ReportAndSignInTests(SiteTest):
    """UC-01, UC-02 through the website. REQ-01, REQ-02, REQ-03.
    purpose: Checks reporting a pet and signing in with the emailed code, as a browser does it.
    setup: Empty tables. Emails are kept by the test instead of being sent.
    """

    def test_a_report_is_saved_unverified_and_its_code_emailed(self):
        """IT-01
        input: POST /api/reports with the filled-in report form and one photo
        expected: An account number; one email "Your verification code" with the code and account
            number; Browse shows no reports yet
        reveals: Codes not emailed, or reports public before verification
        """
        client = self.client()
        reply = self.submit(client)
        self.assertEqual(reply.status_code, 200, reply.text)
        to, subject, body = self.sent[0]
        self.assertEqual((to, subject), ("owner@example.com", "Your verification code"))
        self.assertIn(reply.json()["account_number"], body)
        self.assertEqual(client.post("/api/browse", data={}).json()["total"], 0)

    def test_the_emailed_code_signs_in_and_makes_the_report_public(self):
        """IT-02
        input: POST /api/signin with the account number and the emailed code
        expected: Signed in; My report shows the report as active; Browse lists it
        reveals: Correct codes refused, or reports staying hidden
        """
        client = self.client()
        report = self.submit_and_sign_in(client)
        self.assertEqual(report["status"], "active")
        self.assertEqual(self.client().post("/api/browse", data={}).json()["total"], 1)

    def test_a_wrong_code_does_not_sign_in(self):
        """IT-03
        input: POST /api/signin with the account number and the code 000000
        expected: Refused on the code field; My report stays empty
        reveals: Any code accepted
        """
        client = self.client()
        number = self.submit(client).json()["account_number"]
        reply = client.post("/api/signin", data={"account_number": number, "code": "000000"})
        self.assertEqual((reply.status_code, reply.json()["field"]), (400, "code"))
        self.assertEqual(client.get("/api/my").json(), {})

    def test_a_second_code_within_a_minute_is_not_sent(self):
        """IT-04
        input: POST /api/code right after the report's first code was emailed
        expected: The usual reply, but no new email
        reveals: Anyone can flood an inbox by asking for codes
        """
        client = self.client()
        number = self.submit(client).json()["account_number"]
        reply = client.post("/api/code", data={"account_number": number})
        self.assertIn("If that account number exists", reply.json()["message"])
        self.assertEqual(len(self.sent), 1)

    def test_a_report_type_other_than_lost_or_found_is_refused(self):
        """IT-05
        input: The report form with post_type "stolen"
        expected: Refused on the post_type field
        reveals: Unknown report types saved as lost pets
        """
        reply = self.submit(self.client(), post_type="stolen")
        self.assertEqual((reply.status_code, reply.json()["field"]), (400, "post_type"))

    def test_a_report_without_colors_is_refused(self):
        """IT-06
        input: The report form with no colors
        expected: Refused: "Enter at least one color."
        reveals: Reports with nothing to compare colors on
        """
        reply = self.submit(self.client(), colors="")
        self.assertEqual((reply.status_code, reply.json()["field"]), (400, "colors"))

    def test_a_title_with_emoji_is_accepted(self):
        """IT-07
        input: The report form titled "Found 🐶 near the park ✨"
        expected: Saved and signed in, with the title unchanged
        reveals: Sign-in failing when an email holds characters the console cannot show
        """
        report = self.submit_and_sign_in(self.client(), report_title="Found 🐶 near the park ✨")
        self.assertEqual(report["title"], "Found 🐶 near the park ✨")

    def test_a_title_with_a_script_is_stored_as_plain_text(self):
        """IT-08
        input: The report form titled "<img src=x onerror=alert(1)>"
        expected: Saved exactly as typed, as text (the pages show it escaped)
        reveals: Input changed or lost on the way in
        """
        report = self.submit_and_sign_in(self.client(), report_title="<img src=x onerror=alert(1)>")
        self.assertEqual(report["title"], "<img src=x onerror=alert(1)>")

    def test_an_unknown_location_is_refused(self):
        """IT-09
        input: The report form with the location "Atlantis"
        expected: Refused on the location field
        reveals: Reports placed nowhere
        """
        reply = self.submit(self.client(), location="Atlantis")
        self.assertEqual((reply.status_code, reply.json()["field"]), (400, "location"))


class PhotoUploadTests(SiteTest):
    """UC-02 F7 uploadPhoto through the website. REQ-03, privacy and security.
    purpose: Checks that only whole photos of a sensible size are accepted, and that they are saved
        without their metadata.
    setup: Empty tables.
    """

    def assert_refused(self, photos, message):
        reply = self.submit(self.client(), photos=photos)
        self.assertEqual(reply.status_code, 400, reply.text)
        self.assertIn(message, reply.json()["error"])

    def stored_photo_path(self):
        with db.connect() as conn:
            row = db.query(conn, "SELECT FilePath FROM Photo", one=True)
        return db.UPLOADS_FOLDER / row["filepath"]

    def test_a_text_file_named_jpg_is_refused(self):
        """IT-10
        input: A text file named evil.jpg
        expected: Refused: "Each photo must be a JPG, PNG or WEBP image."
        reveals: Any file accepted if its name ends in .jpg
        """
        self.assert_refused([("evil.jpg", b"not a photo")], "JPG, PNG or WEBP")

    def test_a_cut_off_jpeg_is_refused(self):
        """IT-11
        input: The first third of a JPEG file
        expected: Refused: "Each photo must be a JPG, PNG or WEBP image."
        reveals: Broken photos saved
        """
        whole = png((400, 300), image_format="JPEG")
        self.assert_refused([("cut.jpg", whole[: len(whole) // 3])], "JPG, PNG or WEBP")

    def test_a_gif_named_png_is_refused(self):
        """IT-12
        input: A GIF image named g.png
        expected: Refused: "Each photo must be a JPG, PNG or WEBP image."
        reveals: Formats the site cannot handle saved
        """
        self.assert_refused([("g.png", png(image_format="GIF"))], "JPG, PNG or WEBP")

    def test_a_photo_under_64_pixels_is_refused(self):
        """IT-13
        input: A 1 x 1 pixel PNG
        expected: Refused: "Each photo must be at least 64 pixels wide and tall."
        reveals: Useless photos saved
        """
        self.assert_refused([("tiny.png", png((1, 1)))], "at least 64 pixels")

    def test_a_photo_over_50_megapixels_is_refused(self):
        """IT-14
        input: A small PNG whose header says 10000 x 8000 pixels (80 megapixels)
        expected: Refused: "Each photo must be under 50 megapixels."
        reveals: Huge images that could exhaust the server's memory
        """
        self.assert_refused([("big.png", png_claiming_size(10000, 8000))], "under 50 megapixels")

    def test_six_photos_are_refused(self):
        """IT-15
        input: Six photos in one report
        expected: Refused: "Choose up to 5 photos."
        reveals: Extra photos silently dropped
        """
        self.assert_refused([(f"{number}.png", png()) for number in range(6)], "up to 5 photos")

    def test_gps_and_camera_data_are_removed_and_the_photo_turned_upright(self):
        """IT-16
        input: A 300 x 200 JPEG with a GPS position, the camera maker "PhoneMaker" and the "rotate" flag
        expected: Saved as a 200 x 300 photo with no metadata
        reveals: A pet owner's home location published with the photo
        """
        exif = Image.Exif()
        exif[0x0112] = 6
        exif[0x010F] = "PhoneMaker"
        exif.get_ifd(0x8825).update({1: "N", 2: (39.0, 24.0, 18.0), 3: "W", 4: (76.0, 36.0, 0.0)})
        reply = self.submit(self.client(), photos=[("gps.jpg", png((300, 200), image_format="JPEG", exif=exif))])
        self.assertEqual(reply.status_code, 200, reply.text)

        path = self.stored_photo_path()
        with Image.open(path) as stored:
            self.assertEqual((len(stored.getexif()), stored.size), (0, (200, 300)))
        self.assertNotIn(b"PhoneMaker", path.read_bytes())

    def test_a_png_named_jpg_is_saved_as_png(self):
        """IT-17
        input: A PNG image named photo.jpg
        expected: Saved, with the file named .png
        reveals: Files named for a format they are not
        """
        reply = self.submit(self.client(), photos=[("photo.jpg", png())])
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertEqual(self.stored_photo_path().suffix, ".png")


def png_claiming_size(width, height):
    """a 1 x 1 PNG whose header says it is width x height. the size check reads only the header."""
    data = bytearray(png((1, 1)))
    header = data.index(b"IHDR")
    data[header + 4:header + 12] = width.to_bytes(4, "big") + height.to_bytes(4, "big")
    data[header + 17:header + 21] = zlib.crc32(data[header:header + 17]).to_bytes(4, "big")
    return bytes(data)


class BrowseTests(SiteTest):
    """UC-04 Search Lost and Found Pet Reports. REQ-06, privacy.
    purpose: Checks searching, sorting, paging and which locations others can see.
    setup: A verified lost beagle at Towson, MD (owner@example.com) and a verified found dog, colored
        silver, at ZIP 21204 (finder@example.com).
    """

    def setUp(self):
        super().setUp()
        self.owner = self.client()
        self.owner_report = self.submit_and_sign_in(self.owner)
        self.finder = self.client()
        self.submit_and_sign_in(
            self.finder, post_type="found", email_address="finder@example.com", report_title="Found silver dog",
            breed="", colors="silver", markings="", details="Found near the library.", location="21204",
        )
        self.guest = self.client()

    def test_signed_out_results_are_sorted_by_last_seen_without_ratings(self):
        """IT-18
        input: POST /api/browse with no filters, signed out
        expected: 2 reports, sorted by last seen, none rated
        reveals: Ratings shown to people with no report to compare
        """
        reply = self.guest.post("/api/browse", data={}).json()
        self.assertEqual((reply["total"], reply["sort"], reply["signed_in"]), (2, "last_seen", False))
        self.assertTrue(all(item["scores"] is None for item in reply["reports"]))

    def test_sorting_by_distance_needs_a_location(self):
        """IT-19
        input: POST /api/browse with sort "distance", signed out, no location
        expected: Refused on the location field
        reveals: Distances measured from nowhere
        """
        reply = self.guest.post("/api/browse", data={"sort": "distance"})
        self.assertEqual((reply.status_code, reply.json()["field"]), (400, "location"))

    def test_searching_grey_finds_silver_and_gray_pets(self):
        """IT-20
        input: POST /api/browse with colors "GREY"
        expected: 1 report: the silver dog
        reveals: Color words for the same coat not matching
        """
        reply = self.guest.post("/api/browse", data={"colors": "GREY"}).json()
        self.assertEqual([item["report"]["title"] for item in reply["reports"]], ["Found silver dog"])

    def test_your_own_report_is_left_out_when_signed_in(self):
        """IT-21
        input: POST /api/browse, signed in as the owner
        expected: Only the found dog, not the owner's own report
        reveals: Posters rated against their own report
        """
        reply = self.owner.post("/api/browse", data={}).json()
        self.assertNotIn(self.owner_report["postid"], [item["report"]["postid"] for item in reply["reports"]])

    def test_others_see_rounded_locations_and_you_see_your_exact_one(self):
        """IT-22
        input: POST /api/browse, signed out; then GET /api/my as the owner
        expected: Browse coordinates have at most 2 decimals; the owner's own report keeps its exact point
        reveals: Posters' home addresses shown to everyone
        """
        for item in self.guest.post("/api/browse", data={}).json()["reports"]:
            self.assertEqual(round(item["report"]["latitude"], 2), item["report"]["latitude"])
        own = self.owner.get("/api/my").json()["report"]
        self.assertNotEqual(round(own["latitude"], 2), own["latitude"])

    def test_results_come_a_page_at_a_time(self):
        """IT-23
        input: reports_per_page set to 1; POST /api/browse with page 2
        expected: Page 2 of 2, holding 1 report
        reveals: Pages missing or repeating reports
        """
        backend.SETTINGS["reports_per_page"] = 1
        try:
            reply = self.guest.post("/api/browse", data={"page": "2"}).json()
        finally:
            backend.SETTINGS["reports_per_page"] = 20
        self.assertEqual((reply["page"], reply["pages"], len(reply["reports"])), (2, 2, 1))

    def test_a_start_date_after_the_end_date_is_refused(self):
        """IT-24
        input: POST /api/browse from 2026-12-01 to 2026-01-01
        expected: Refused: "The start date is after the end date."
        reveals: Empty results with no explanation
        """
        reply = self.guest.post("/api/browse", data={"date_from": "2026-12-01", "date_to": "2026-01-01"})
        self.assertEqual(reply.status_code, 400)


class MatchTests(SiteTest):
    """UC-05, UC-06, UC-07 through the website. REQ-07, REQ-08, REQ-09.
    purpose: Checks that a matching pair is saved, both posters are emailed, and confirming and rejecting
        work.
    setup: A verified lost beagle at Towson, MD (owner@example.com, public phone 410-555-0101) and a
        verified found beagle at ZIP 21204 with the same details (finder@example.com).
    """

    def setUp(self):
        super().setUp()
        self.owner = self.client()
        self.submit_and_sign_in(self.owner, phone_number="410-555-0101", phone_visibility="public")
        self.finder = self.client()
        self.found_report = self.submit_and_sign_in(
            self.finder, post_type="found", email_address="finder@example.com", report_title="Found beagle", location="21204",
        )

    def match_emails(self):
        return {to: body for to, subject, body in self.sent if subject == "Possible match for your pet report"}

    def test_both_posters_are_emailed_about_a_new_match(self):
        """IT-25
        input: The found report is verified after the lost one
        expected: One "Possible match for your pet report" email to each poster
        reveals: Posters never told about a match
        """
        self.assertEqual(set(self.match_emails()), {"owner@example.com", "finder@example.com"})

    def test_the_reasons_are_plus_or_minus_lines_without_values(self):
        """IT-26
        input: GET /api/my as the owner
        expected: One match; every reason line starts with "+ " or "- " and holds no numbers or colons
        reveals: Reasons repeating details shown elsewhere
        """
        matches = self.owner.get("/api/my").json()["matches"]
        self.assertEqual(len(matches), 1)
        for line in matches[0]["explanation"].splitlines():
            self.assertIn(line[:2], ("+ ", "- "))
            self.assertFalse(any(character.isdigit() or character == ":" for character in line), line)

    def test_match_emails_show_phone_numbers_the_american_way(self):
        """IT-27
        input: The match email sent to the finder
        expected: The owner's phone appears as (410) 555-0101
        reveals: Phone numbers shown as raw digits
        """
        self.assertIn("(410) 555-0101", self.match_emails()["finder@example.com"])

    def test_confirming_emails_the_other_poster_your_contacts(self):
        """IT-28
        input: POST /api/my/decide as the owner with decision "confirmed"
        expected: An email "A possible match was confirmed" to the finder, holding owner@example.com
        reveals: Confirmations that reach no one
        """
        self.owner.post("/api/my/decide", data={"other_post_id": self.found_report["postid"], "decision": "confirmed"})
        to, subject, body = self.sent[-1]
        self.assertEqual((to, subject), ("finder@example.com", "A possible match was confirmed"))
        self.assertIn("owner@example.com", body)

    def test_a_rejected_match_stays_hidden_after_an_edit(self):
        """IT-29
        input: POST /api/my/decide as the owner with "rejected", then edit the owner's title
        expected: No matches before or after the edit
        reveals: Rejected matches coming back
        """
        self.owner.post("/api/my/decide", data={"other_post_id": self.found_report["postid"], "decision": "rejected"})
        self.assertEqual(self.owner.get("/api/my").json()["matches"], [])
        self.owner.post("/api/my/update", data=form(report_title="Lost beagle Richard"))
        self.assertEqual(self.owner.get("/api/my").json()["matches"], [])

    def test_the_browse_rating_equals_the_saved_match_score(self):
        """IT-30
        input: POST /api/browse as the owner
        expected: The found beagle's rating equals its match score
        reveals: Browse and Matches disagreeing about the same pair
        """
        rating = self.owner.post("/api/browse", data={}).json()["reports"][0]["scores"]["score"]
        score = self.owner.get("/api/my").json()["matches"][0]["score"]
        self.assertAlmostEqual(rating, score)


class EditCloseDeleteTests(SiteTest):
    """UC-08 Edit, Close or Delete a Report. REQ-10.
    purpose: Checks that posters can change, close and delete their own report.
    setup: A verified lost beagle at Towson, MD (owner@example.com).
    """

    def setUp(self):
        super().setUp()
        self.owner = self.client()
        self.submit_and_sign_in(self.owner)

    def test_an_edit_saves_the_new_details(self):
        """IT-31
        input: POST /api/my/update with the title "Lost beagle Richard" and the colors "tan, white, black"
        expected: My report shows the new title and the colors black, tan and white
        reveals: Edits not saved
        """
        reply = self.owner.post("/api/my/update", data=form(report_title="Lost beagle Richard", colors="tan, white, black"))
        self.assertEqual(reply.status_code, 200, reply.text)
        report = self.owner.get("/api/my").json()["report"]
        self.assertEqual((report["title"], report["colors"]), ("Lost beagle Richard", ["black", "tan", "white"]))

    def test_an_edit_with_a_future_date_is_refused(self):
        """IT-32
        input: POST /api/my/update with the last-seen time 2 days from now
        expected: Refused on the last_seen_at field
        reveals: Impossible dates saved by editing
        """
        future = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M")
        reply = self.owner.post("/api/my/update", data=form(last_seen_at=future))
        self.assertEqual((reply.status_code, reply.json()["field"]), (400, "last_seen_at"))

    def test_a_closed_report_leaves_browse(self):
        """IT-33
        input: POST /api/my/close
        expected: The report is marked closed and Browse finds nothing
        reveals: Found pets still listed as missing
        """
        self.owner.post("/api/my/close")
        self.assertIsNotNone(self.owner.get("/api/my").json()["report"]["resolvedat"])
        self.assertEqual(self.client().post("/api/browse", data={}).json()["total"], 0)

    def test_deleting_removes_the_account_and_its_photos(self):
        """IT-34
        input: POST /api/my/delete
        expected: Signed out; no accounts left; the photo folder is gone
        reveals: Personal data kept after deletion
        """
        with db.connect() as conn:
            folder = db.query(conn, "SELECT split_part(FilePath, '/', 1) AS folder FROM Photo", one=True)["folder"]
        self.owner.post("/api/my/delete")
        self.assertEqual(self.owner.get("/api/my").json(), {})
        with db.connect() as conn:
            self.assertEqual(db.query(conn, "SELECT count(*) AS n FROM Account", one=True)["n"], 0)
        self.assertFalse((db.UPLOADS_FOLDER / folder).exists())


class ModerationTests(SiteTest):
    """Moderation (UC-10 in the documentation changes). REQ-12.
    purpose: Checks that administrators can see, hide and delete reports, that posters cannot, and that
        actions are logged.
    setup: A verified lost report (owner@example.com), an unverified found report (finder@example.com) and
        a signed-in administrator (admin@example.com).
    """

    def setUp(self):
        super().setUp()
        self.owner = self.client()
        self.report = self.submit_and_sign_in(self.owner)
        self.submit(self.client(), post_type="found", email_address="finder@example.com")

        with db.connect() as conn:
            admin_number = backend.create_admin(conn, "admin@example.com")
        self.admin = self.client()
        self.admin.post("/api/code", data={"account_number": admin_number})
        self.admin.post("/api/signin", data={"account_number": admin_number, "code": self.code_for("admin@example.com")})

    def moderate(self, action):
        return self.admin.post("/api/admin/moderate", data={"post_id": self.report["postid"], "action": action})

    def test_an_administrator_sees_every_report(self):
        """IT-35
        input: GET /api/admin as the administrator
        expected: Both reports, including the unverified one
        reveals: Reports hidden from moderators
        """
        self.assertEqual(len(self.admin.get("/api/admin").json()["reports"]), 2)

    def test_a_poster_is_refused_the_admin_page(self):
        """IT-36
        input: GET /api/admin as the owner
        expected: Refused: "This account is not an administrator."
        reveals: Posters moderating others' reports
        """
        self.assertEqual(self.owner.get("/api/admin").status_code, 400)

    def test_hiding_takes_a_report_out_of_browse_and_is_logged(self):
        """IT-37
        input: Moderate with "hide", then with "unhide"
        expected: Browse finds 0 reports while hidden and 1 after; the log shows "unhidden" then "hidden"
        reveals: Hidden reports still public, or actions not logged
        """
        guest = self.client()
        self.moderate("hide")
        self.assertEqual(guest.post("/api/browse", data={}).json()["total"], 0)
        self.moderate("unhide")
        self.assertEqual(guest.post("/api/browse", data={}).json()["total"], 1)
        history = [action["actiontype"] for action in self.admin.get("/api/admin").json()["history"]]
        self.assertEqual(history, ["unhidden", "hidden"])

    def test_deleting_removes_the_account_and_is_logged(self):
        """IT-38
        input: Moderate with "delete"
        expected: The owner's account is gone; the log shows the report and the account deleted
        reveals: Deleted reports or accounts left behind, or no record of it
        """
        self.moderate("delete")
        self.assertEqual(self.owner.get("/api/my").json(), {})
        history = [action["actiontype"] for action in self.admin.get("/api/admin").json()["history"]]
        self.assertEqual(history, ["deleted", "deleted"])


    def test_a_removed_administrator_can_no_longer_moderate_but_the_log_stays(self):
        """IT-39
        input: Hide the report, then remove_admins(conn, "ADMIN@example.com") (database.py --remove-admin)
        expected: 1 account removed; the administrator is refused the admin page; the "hidden" entry is still logged
        reveals: Removed administrators keeping access, or their actions vanishing from the log
        """
        self.moderate("hide")
        with db.connect() as conn:
            self.assertEqual(db.remove_admins(conn, "ADMIN@example.com"), 1)
        self.assertEqual(self.admin.get("/api/admin").status_code, 400)
        with db.connect() as conn:
            logged = db.query(conn, "SELECT ActionType FROM PostModeration", one=True)
        self.assertEqual(logged["actiontype"], "hidden")


class SecurityTests(SiteTest):
    """Security of every page. Privacy and security notes in the README.
    purpose: Checks the headers that limit what browsers will do with the site.
    setup: Empty tables.
    """

    def test_pages_send_security_headers(self):
        """IT-40
        input: GET /index.html
        expected: Content-Security-Policy "default-src 'self'; frame-ancestors 'none'" and
            X-Content-Type-Options "nosniff"
        reveals: Pages open to scripts from other sites or to being framed
        """
        headers = self.client().get("/index.html").headers
        self.assertEqual(headers["content-security-policy"], "default-src 'self'; frame-ancestors 'none'")
        self.assertEqual(headers["x-content-type-options"], "nosniff")

    def test_the_automatic_api_pages_are_off(self):
        """IT-41
        input: GET /docs and GET /openapi.json
        expected: Both not found (404)
        reveals: The whole API described to strangers
        """
        client = self.client()
        self.assertEqual((client.get("/docs").status_code, client.get("/openapi.json").status_code), (404, 404))


class EmailTests(unittest.TestCase):
    """UC-01 and UC-07 email sending. REQ-01, REQ-09.
    purpose: Checks that email fails safely and that test addresses never receive real mail.
    setup: No database. The mail settings are changed for each test and put back after.
    """

    def setUp(self):
        self.addCleanup(backend.EMAIL.update, dict(backend.EMAIL))

    def test_test_addresses_are_never_really_emailed(self):
        """IT-42
        input: smtp mode; send_email("example3@example.com", ...)
        expected: Reported as sent and saved in the outbox, without contacting a mail server
        reveals: Example and test accounts emailing real inboxes
        """
        backend.EMAIL["mode"] = "smtp"
        real_send_smtp = backend.send_smtp
        backend.send_smtp = lambda *parts: self.fail("a mail server was contacted")
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(backend.send_email("example3@example.com", "Code", "Your code is 123456."))
        finally:
            backend.send_smtp = real_send_smtp
        self.assertTrue(any("example3@example.com" in file.name for file in backend.OUTBOX_FOLDER.iterdir()))

    def test_an_email_with_emoji_prints_on_a_plain_console(self):
        """IT-43
        input: console mode; send_email with "🐶" in the subject, printed to a console that cannot show emoji
        expected: Reported as sent, with no error
        reveals: Sign-in failing over characters the console cannot show
        """
        console = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        with contextlib.redirect_stdout(console):
            self.assertTrue(backend.send_email("owner@example.com", "Found 🐶", "A dog 🐶"))

    def test_email_to_an_unreachable_mail_server_fails_safely(self):
        """IT-44
        input: smtp mode with the mail server 127.0.0.1:1; send_email("someone@mail.org", ...)
        expected: Reported as not sent (False), with no crash
        reveals: A mail outage crashing the site
        """
        backend.EMAIL.update({"mode": "smtp", "host": "127.0.0.1", "port": "1", "security": "none", "username": ""})
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(backend.send_email("someone@mail.org", "Hello", "Body"))


class AutomaticDeletionTests(DatabaseTest):
    """Automatic deletion. REQ-02, REQ-10.
    purpose: Checks which accounts the hourly clean-up deletes.
    setup: Accounts and reports made in the test, with their times moved back; undone at the end.
    """

    def make_report(self, account_hash):
        account_id, _ = self.make_account_with_email(account_hash, f"{account_hash}@example.com")
        backend.submit_report(self.conn, account_id, "lost", complete_report())
        return account_id

    def test_a_report_unverified_for_over_24_hours_is_deleted(self):
        """IT-45
        input: An unverified report made 25 hours ago
        expected: Its account is in expired_accounts
        reveals: Unverified reports kept forever
        """
        account_id = self.make_report("hash-old")
        db.query(
            self.conn,
            "UPDATE Post SET CreatedAt = now() - interval '25 hours', LostOrFoundAt = now() - interval '26 hours' "
            "WHERE AccountID = %s",
            (account_id,),
        )
        self.assertIn(account_id, backend.expired_accounts(self.conn))

    def test_an_account_unused_for_over_90_days_is_deleted(self):
        """IT-46
        input: An account last active 91 days ago
        expected: It is in expired_accounts
        reveals: Old personal data kept forever
        """
        account_id = self.make_account("hash-quiet")
        db.query(self.conn, "UPDATE Account SET LastActiveAt = now() - interval '91 days' WHERE AccountID = %s", (account_id,))
        self.assertIn(account_id, backend.expired_accounts(self.conn))

    def test_administrators_are_never_deleted(self):
        """IT-47
        input: An administrator account last active 91 days ago
        expected: It is not in expired_accounts
        reveals: Moderators locked out by the clean-up
        """
        backend.create_admin(self.conn, "admin@example.com")
        db.query(self.conn, "UPDATE Account SET LastActiveAt = now() - interval '91 days'")
        self.assertEqual(backend.expired_accounts(self.conn), [])


class SettingsTests(unittest.TestCase):
    """Settings in config.ini. All requirements that use a setting.
    purpose: Checks that a wrong setting stops the server with a clear message.
    setup: No database. Each test changes one setting in memory and puts it back.
    """

    def assert_stops(self, section, key, value, message):
        original = db.CONFIG[section][key]
        db.CONFIG[section][key] = value
        try:
            with self.assertRaises(SystemExit) as stopped:
                db.read_numbers()
        finally:
            db.CONFIG[section][key] = original
        self.assertIn(message, str(stopped.exception))

    def test_a_weight_that_is_not_a_number_stops_the_server(self):
        """IT-48
        input: text_weight = x
        expected: Stops: "In config.ini, text_weight must be a number."
        reveals: Matching run with a broken setting
        """
        self.assert_stops("matching", "text_weight", "x", "text_weight must be a number")

    def test_a_threshold_over_1_stops_the_server(self):
        """IT-49
        input: match_threshold = 2
        expected: Stops: "In config.ini, match_threshold must be between 0 and 1."
        reveals: No match ever reaching the threshold
        """
        self.assert_stops("matching", "match_threshold", "2", "between 0 and 1")

    def test_a_fractional_page_size_stops_the_server(self):
        """IT-50
        input: reports_per_page = 2.5
        expected: Stops: "In config.ini, reports_per_page must be a whole number."
        reveals: Browse pages of half a report
        """
        self.assert_stops("browse", "reports_per_page", "2.5", "whole number")

    def test_a_blank_inactive_days_means_never(self):
        """IT-51
        input: inactive_days left blank
        expected: inactive_days is None (inactive accounts are never deleted)
        reveals: A blank setting read as 0, deleting every account
        """
        original = db.CONFIG["accounts"]["inactive_days"]
        db.CONFIG["accounts"]["inactive_days"] = ""
        try:
            self.assertIsNone(db.read_numbers()["inactive_days"])
        finally:
            db.CONFIG["accounts"]["inactive_days"] = original


if __name__ == "__main__":
    unittest.main()
