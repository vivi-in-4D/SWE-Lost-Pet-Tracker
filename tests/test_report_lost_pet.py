"""
unit tests for UC-02 Report a Lost Pet (REQ-03, REQ-04).
test IDs UT-02-xx match tests/test-cases.txt.
F2 to F7 check a PetReport object only, so they need no database.
"""

import unittest
from datetime import datetime, timedelta

from support import DatabaseTest, backend, complete_report

ValidationError = backend.ValidationError


class SubmitLostReportTests(DatabaseTest):
    """UC-02 F1 submitLostReport(accountID, postType). REQ-03.
    purpose: Checks that a complete report is saved as unverified, once per account, for an existing
        account and a valid type.
    setup: account hash-901. The report is complete: "Lost dog", dog, Beagle, 33.75, -84.39, yesterday,
        brown, uploads/dog.jpg.
    """

    def setUp(self):
        super().setUp()
        self.account_id = self.make_account("hash-901")

    def test_a_complete_report_is_saved_as_unverified(self):
        """UT-02-01
        input: submit_report(conn, account, "lost", complete report)
        expected: Accepted: the Post row has status unverified
        reveals: Reports public before verification
        """
        backend.submit_report(self.conn, self.account_id, "lost", complete_report())
        self.assertEqual(self.post_status(self.account_id), "unverified")

    def test_a_second_report_for_the_same_account_is_rejected(self):
        """UT-02-02
        input: submit_report(conn, account, "lost", complete report) twice
        expected: Second call rejected: "This account already has a report."
        reveals: Several reports on one account
        """
        backend.submit_report(self.conn, self.account_id, "lost", complete_report())
        with self.assertRaisesRegex(ValidationError, "already has a report"):
            backend.submit_report(self.conn, self.account_id, "lost", complete_report())

    def test_an_account_that_does_not_exist_is_rejected(self):
        """UT-02-03
        input: submit_report(conn, 99999, "lost", complete report)
        expected: Rejected: "The account does not exist."
        reveals: Reports with no owner
        """
        with self.assertRaisesRegex(ValidationError, "does not exist"):
            backend.submit_report(self.conn, 99999, "lost", complete_report())

    def test_a_report_type_other_than_lost_or_found_is_rejected(self):
        """UT-02-04
        input: submit_report(conn, account, "stolen", complete report)
        expected: Rejected: "The report type must be 'lost' or 'found'."
        reveals: Unknown report types saved
        """
        with self.assertRaisesRegex(ValidationError, "lost' or 'found"):
            backend.submit_report(self.conn, self.account_id, "stolen", complete_report())

    def test_a_missing_report_type_is_rejected(self):
        """UT-02-05
        input: submit_report(conn, account, None, complete report)
        expected: Rejected: "The report type must be 'lost' or 'found'."
        reveals: Crash on a missing type
        """
        with self.assertRaisesRegex(ValidationError, "lost' or 'found"):
            backend.submit_report(self.conn, self.account_id, None, complete_report())

    def test_a_report_without_a_photo_is_rejected(self):
        """UT-02-06
        input: submit_report(conn, account, "lost", report without photos)
        expected: Rejected: "Still needed: photo."
        reveals: Reports with no photo to match on
        """
        report = complete_report()
        report.photos = []
        with self.assertRaisesRegex(ValidationError, "Still needed: photo"):
            backend.submit_report(self.conn, self.account_id, "lost", report)


class SetPetInfoTests(unittest.TestCase):
    """UC-02 F2 setPetInfo(title, species, breed). REQ-03, REQ-04.
    purpose: Checks the title (1 to 100 characters), the required species and the optional breed.
    """

    def setUp(self):
        self.report = backend.LostPetReport()

    def test_a_title_species_and_breed_are_accepted(self):
        """UT-02-07
        input: set_pet_info("Lost dog", "dog", "Beagle")
        expected: Accepted: title, species and breed stored
        reveals: Valid reports refused
        """
        self.report.set_pet_info("Lost dog", "dog", "Beagle")
        self.assertEqual((self.report.title, self.report.species, self.report.breed), ("Lost dog", "dog", "Beagle"))

    def test_a_title_of_100_characters_is_accepted(self):
        """UT-02-08
        input: set_pet_info(100 x's, "dog", "Beagle")
        expected: Accepted (boundary: 100 characters)
        reveals: Off-by-one at the title limit
        """
        self.report.set_pet_info("x" * 100, "dog", "Beagle")
        self.assertEqual(len(self.report.title), 100)

    def test_a_missing_breed_is_accepted(self):
        """UT-02-09
        input: set_pet_info("Dog", "dog", None)
        expected: Accepted: breed stays empty
        reveals: Breed wrongly required
        """
        self.report.set_pet_info("Dog", "dog", None)
        self.assertIsNone(self.report.breed)

    def test_an_empty_title_is_rejected(self):
        """UT-02-10
        input: set_pet_info("", "dog", "Beagle")
        expected: Rejected: "A report title is required."
        reveals: Reports with no title
        """
        with self.assertRaisesRegex(ValidationError, "title is required"):
            self.report.set_pet_info("", "dog", "Beagle")

    def test_a_title_of_101_characters_is_rejected(self):
        """UT-02-11
        input: set_pet_info(101 x's, "dog", "Beagle")
        expected: Rejected: "A report title can be at most 100 characters."
        reveals: Database error on long titles
        """
        with self.assertRaisesRegex(ValidationError, "at most 100"):
            self.report.set_pet_info("x" * 101, "dog", "Beagle")

    def test_a_missing_title_is_rejected(self):
        """UT-02-12
        input: set_pet_info(None, "dog", "Beagle")
        expected: Rejected: "A report title is required."
        reveals: Crash on a missing title
        """
        with self.assertRaisesRegex(ValidationError, "title is required"):
            self.report.set_pet_info(None, "dog", "Beagle")

    def test_a_blank_species_is_rejected(self):
        """UT-02-13
        input: set_pet_info("Dog", " ", "Beagle")
        expected: Rejected: "The species is required."
        reveals: Blank species accepted
        """
        with self.assertRaisesRegex(ValidationError, "species is required"):
            self.report.set_pet_info("Dog", " ", "Beagle")

    def test_a_missing_species_is_rejected(self):
        """UT-02-14
        input: set_pet_info("Dog", None, "Beagle")
        expected: Rejected: "The species is required."
        reveals: Crash on a missing species
        """
        with self.assertRaisesRegex(ValidationError, "species is required"):
            self.report.set_pet_info("Dog", None, "Beagle")

    def test_a_plural_species_is_stored_singular(self):
        """UT-02-15
        input: set_pet_info("Lost cat", "Cats", None)
        expected: Accepted: species stored as "cat"
        reveals: Plural species never matching singular ones
        """
        self.report.set_pet_info("Lost cat", "Cats", None)
        self.assertEqual(self.report.species, "cat")


class SetLocationTests(unittest.TestCase):
    """UC-02 F3 setLocation(latitude, longitude). REQ-03.
    purpose: Checks that latitude is from -90 to 90 and longitude from -180 to 180, both required.
    """

    def setUp(self):
        self.report = backend.LostPetReport()

    def test_a_normal_location_is_accepted(self):
        """UT-02-16
        input: set_location(33.75, -84.39)
        expected: Accepted: both stored
        reveals: Valid places refused
        """
        self.report.set_location(33.75, -84.39)
        self.assertEqual((self.report.latitude, self.report.longitude), (33.75, -84.39))

    def test_the_lowest_corner_is_accepted(self):
        """UT-02-17
        input: set_location(-90, -180)
        expected: Accepted (lowest boundary)
        reveals: Off-by-one at the lowest limits
        """
        self.report.set_location(-90, -180)
        self.assertEqual((self.report.latitude, self.report.longitude), (-90, -180))

    def test_the_highest_corner_is_accepted(self):
        """UT-02-18
        input: set_location(90, 180)
        expected: Accepted (highest boundary)
        reveals: Off-by-one at the highest limits
        """
        self.report.set_location(90, 180)
        self.assertEqual((self.report.latitude, self.report.longitude), (90, 180))

    def test_a_latitude_below_minus_90_is_rejected(self):
        """UT-02-19
        input: set_location(-90.1, -84.39)
        expected: Rejected: "Latitude must be between -90 and 90."
        reveals: Impossible latitudes stored
        """
        with self.assertRaisesRegex(ValidationError, "Latitude"):
            self.report.set_location(-90.1, -84.39)

    def test_a_latitude_above_90_is_rejected(self):
        """UT-02-20
        input: set_location(90.1, -84.39)
        expected: Rejected: "Latitude must be between -90 and 90."
        reveals: Impossible latitudes stored
        """
        with self.assertRaisesRegex(ValidationError, "Latitude"):
            self.report.set_location(90.1, -84.39)

    def test_a_missing_latitude_is_rejected(self):
        """UT-02-21
        input: set_location(None, -84.39)
        expected: Rejected: "Latitude is required."
        reveals: Reports with no location
        """
        with self.assertRaisesRegex(ValidationError, "Latitude is required"):
            self.report.set_location(None, -84.39)

    def test_a_longitude_below_minus_180_is_rejected(self):
        """UT-02-22
        input: set_location(33.75, -180.1)
        expected: Rejected: "Longitude must be between -180 and 180."
        reveals: Impossible longitudes stored
        """
        with self.assertRaisesRegex(ValidationError, "Longitude"):
            self.report.set_location(33.75, -180.1)

    def test_a_longitude_above_180_is_rejected(self):
        """UT-02-23
        input: set_location(33.75, 180.1)
        expected: Rejected: "Longitude must be between -180 and 180."
        reveals: Impossible longitudes stored
        """
        with self.assertRaisesRegex(ValidationError, "Longitude"):
            self.report.set_location(33.75, 180.1)

    def test_a_missing_longitude_is_rejected(self):
        """UT-02-24
        input: set_location(33.75, None)
        expected: Rejected: "Longitude is required."
        reveals: Reports with no location
        """
        with self.assertRaisesRegex(ValidationError, "Longitude is required"):
            self.report.set_location(33.75, None)


class SetPetDetailsTests(unittest.TestCase):
    """UC-02 F4 setPetDetails(weight in pounds, sex). REQ-03.
    purpose: Checks the optional weight (over 0, up to 3000 pounds) and sex (male, female or unknown).
    """

    def setUp(self):
        self.report = backend.LostPetReport()

    def test_a_weight_and_sex_are_accepted(self):
        """UT-02-25
        input: set_pet_details(12.5, "male")
        expected: Accepted: 12.5 lb, male
        reveals: Valid details refused
        """
        self.report.set_pet_details(12.5, "male")
        self.assertEqual((self.report.weight, self.report.sex), (12.5, "male"))

    def test_a_tiny_weight_and_unknown_sex_are_accepted(self):
        """UT-02-26
        input: set_pet_details(0.1, "unknown")
        expected: Accepted: 0.1 lb, unknown
        reveals: Small animals refused
        """
        self.report.set_pet_details(0.1, "unknown")
        self.assertEqual((self.report.weight, self.report.sex), (0.1, "unknown"))

    def test_no_weight_and_no_sex_are_accepted(self):
        """UT-02-27
        input: set_pet_details(None, None)
        expected: Accepted: both stay empty
        reveals: Optional fields wrongly required
        """
        self.report.set_pet_details(None, None)
        self.assertEqual((self.report.weight, self.report.sex), (None, None))

    def test_a_weight_of_0_is_rejected(self):
        """UT-02-28
        input: set_pet_details(0, "male")
        expected: Rejected: "Weight must be greater than 0 pounds."
        reveals: Zero weights stored
        """
        with self.assertRaisesRegex(ValidationError, "greater than 0"):
            self.report.set_pet_details(0, "male")

    def test_a_negative_weight_is_rejected(self):
        """UT-02-29
        input: set_pet_details(-3, "male")
        expected: Rejected: "Weight in pounds must be between 0 and 3000."
        reveals: Negative weights stored
        """
        with self.assertRaisesRegex(ValidationError, "between 0 and 3000"):
            self.report.set_pet_details(-3, "male")

    def test_a_weight_over_3000_pounds_is_rejected(self):
        """UT-02-30
        input: set_pet_details(3001, "male")
        expected: Rejected: "Weight in pounds must be between 0 and 3000."
        reveals: Impossible weights stored
        """
        with self.assertRaisesRegex(ValidationError, "between 0 and 3000"):
            self.report.set_pet_details(3001, "male")

    def test_a_sex_other_than_male_female_or_unknown_is_rejected(self):
        """UT-02-31
        input: set_pet_details(12.5, "neutered")
        expected: Rejected: "Sex must be male, female or unknown."
        reveals: Unknown values stored, or a confusing message
        """
        with self.assertRaisesRegex(ValidationError, "male, female or unknown"):
            self.report.set_pet_details(12.5, "neutered")


class SetLastSeenTimeTests(unittest.TestCase):
    """UC-02 F5 setLastSeenTime(lostAt). REQ-03.
    purpose: Checks that the last-seen time is required and not in the future.
    """

    def setUp(self):
        self.report = backend.LostPetReport()
        self.now = datetime.now().astimezone()

    def test_yesterday_is_accepted(self):
        """UT-02-32
        input: set_last_seen_time(now - 1 day)
        expected: Accepted: the time is stored
        reveals: Past times refused
        """
        self.report.set_last_seen_time(self.now - timedelta(days=1))
        self.assertEqual(self.report.lost_or_found_at, self.now - timedelta(days=1))

    def test_tomorrow_is_rejected(self):
        """UT-02-33
        input: set_last_seen_time(now + 1 day)
        expected: Rejected: "The date and time cannot be in the future."
        reveals: Future times stored
        """
        with self.assertRaisesRegex(ValidationError, "future"):
            self.report.set_last_seen_time(self.now + timedelta(days=1))

    def test_a_missing_time_is_rejected(self):
        """UT-02-34
        input: set_last_seen_time(None)
        expected: Rejected: "The date and time are required."
        reveals: Reports with no time
        """
        with self.assertRaisesRegex(ValidationError, "required"):
            self.report.set_last_seen_time(None)


class AddColorAndMarkingTests(unittest.TestCase):
    """UC-02 F6 addColor(color), addMarking(marking). REQ-03.
    purpose: Checks colors (1 to 30 characters, no repeats) and markings (not blank).
    """

    def setUp(self):
        self.report = backend.LostPetReport()

    def test_a_color_is_accepted(self):
        """UT-02-35
        input: add_color("brown")
        expected: Accepted: colors are ["brown"]
        reveals: Colors not stored
        """
        self.report.add_color("brown")
        self.assertEqual(self.report.colors, ["brown"])

    def test_the_same_color_twice_is_rejected(self):
        """UT-02-36
        input: add_color("brown") twice
        expected: Second call rejected: "The color 'brown' is listed twice."
        reveals: Repeated colors
        """
        self.report.add_color("brown")
        with self.assertRaisesRegex(ValidationError, "listed twice"):
            self.report.add_color("brown")

    def test_an_empty_color_is_rejected(self):
        """UT-02-37
        input: add_color("")
        expected: Rejected: "A color is required."
        reveals: Empty colors stored
        """
        with self.assertRaisesRegex(ValidationError, "required"):
            self.report.add_color("")

    def test_a_color_of_31_characters_is_rejected(self):
        """UT-02-38
        input: add_color(31 c's)
        expected: Rejected: "A color can be at most 30 characters."
        reveals: Database error on long colors
        """
        with self.assertRaisesRegex(ValidationError, "at most 30"):
            self.report.add_color("c" * 31)

    def test_a_marking_is_accepted(self):
        """UT-02-39
        input: add_marking("white spot on tail")
        expected: Accepted: markings are ["white spot on tail"]
        reveals: Markings not stored
        """
        self.report.add_marking("white spot on tail")
        self.assertEqual(self.report.markings, ["white spot on tail"])

    def test_a_blank_marking_is_rejected(self):
        """UT-02-40
        input: add_marking(" ")
        expected: Rejected: "A marking is required."
        reveals: Blank markings stored
        """
        with self.assertRaisesRegex(ValidationError, "required"):
            self.report.add_marking(" ")


class UploadPhotoTests(unittest.TestCase):
    """UC-02 F7 uploadPhoto(filePath). REQ-03.
    purpose: Checks that photo paths end in .jpg, .jpeg, .png or .webp and are at most 500 characters.
    """

    def setUp(self):
        self.report = backend.LostPetReport()

    def test_a_jpg_path_is_accepted(self):
        """UT-02-41
        input: upload_photo("uploads/dog.jpg")
        expected: Accepted: photos are ["uploads/dog.jpg"]
        reveals: Valid photos refused
        """
        self.report.upload_photo("uploads/dog.jpg")
        self.assertEqual(self.report.photos, ["uploads/dog.jpg"])

    def test_an_exe_path_is_rejected(self):
        """UT-02-42
        input: upload_photo("uploads/dog.exe")
        expected: Rejected: "Photos must be JPG, PNG or WEBP images."
        reveals: Programs stored as photos
        """
        with self.assertRaisesRegex(ValidationError, "JPG, PNG or WEBP"):
            self.report.upload_photo("uploads/dog.exe")

    def test_a_heic_path_is_rejected(self):
        """UT-02-43
        input: upload_photo("uploads/dog.heic")
        expected: Rejected: "Photos must be JPG, PNG or WEBP images."
        reveals: Photos the site cannot show stored
        """
        with self.assertRaisesRegex(ValidationError, "JPG, PNG or WEBP"):
            self.report.upload_photo("uploads/dog.heic")

    def test_a_missing_path_is_rejected(self):
        """UT-02-44
        input: upload_photo(None)
        expected: Rejected: "A photo is required."
        reveals: Crash on a missing path
        """
        with self.assertRaisesRegex(ValidationError, "required"):
            self.report.upload_photo(None)

    def test_a_path_of_501_characters_is_rejected(self):
        """UT-02-45
        input: upload_photo(497 p's + ".jpg") (501 characters)
        expected: Rejected: "A photo can be at most 500 characters."
        reveals: Database error on long paths
        """
        with self.assertRaisesRegex(ValidationError, "at most 500"):
            self.report.upload_photo("p" * 497 + ".jpg")


if __name__ == "__main__":
    unittest.main()
