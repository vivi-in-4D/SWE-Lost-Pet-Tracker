"""
matching tests (MT-xx). MT-01 to MT-09 fix the AI's photo and text scores, so they run
anywhere. MT-10 to MT-14 use the real AI models and real photos, and are skipped when the
models cannot be loaded.
"""

import unittest
from datetime import UTC, datetime, timedelta

from support import SiteTest, ai, ai_available, matching, photo

NOW = datetime.now(UTC)

LOST = {
    "posttype": "lost", "species": "dog", "title": "Lost black dog", "description": "Black dog in a gray harness, shy.",
    "breed": "Mixed Breed", "colors": ["black", "brown"], "markings": [], "sex": "male", "weight": 44.0, "photos": [],
    "ai_breeds": [("Boxer", 0.6), ("Pug", 0.4)], "latitude": 39.2904, "longitude": -76.6122, "lostorfoundat": NOW,
}
FOUND = {
    "posttype": "found", "species": "dog", "title": "Found black dog", "description": "Found near the light rail. Very friendly.",
    "breed": None, "colors": ["black"], "markings": ["white patch on chest"], "sex": "male", "weight": 46.0, "photos": [],
    "ai_breeds": [("Boxer", 0.7), ("Pug", 0.3)], "latitude": 39.4332, "longitude": -76.6546,
    "lostorfoundat": NOW - timedelta(days=2),
}


class MatchingScoreTests(unittest.TestCase):
    """UC-05 F2 to F4 compareReports in matching.py. REQ-07.
    purpose: Checks how a lost and a found report are scored and explained, with the AI's photo and text
        scores fixed.
    setup: No database. Photo similarity is fixed at 1.0 and description similarity at 0.46. The lost
        report is a black and brown Mixed Breed in Baltimore (21201); the found report is a black dog with
        no breed 9.9 miles away, found 2 days earlier.
    """

    def setUp(self):
        self.addCleanup(setattr, ai, "image_similarity", ai.image_similarity)
        self.addCleanup(setattr, ai, "text_similarity", ai.text_similarity)
        ai.image_similarity = lambda lost, found: 1.0
        ai.text_similarity = lambda lost, found: 0.46

    def compare(self, lost_changes=None, found_changes=None):
        return matching.compare_reports(LOST | (lost_changes or {}), FOUND | (found_changes or {}))

    def test_the_same_photo_and_details_score_high(self):
        """MT-01
        input: compareReports(lost report, found report)
        expected: A score of at least 0.8, with "+ Photos look alike"
        reveals: A clear match scored too low to be saved
        """
        scores, reasons = self.compare()
        self.assertGreaterEqual(scores["score"], 0.8)
        self.assertIn("+ Photos look alike", reasons)

    def test_the_order_of_the_dates_is_ignored(self):
        """MT-02
        input: The found report dated 2 days before, then 2 days after, the lost report
        expected: Both pairs are compared and score the same
        reveals: Matches lost because a poster got the date wrong
        """
        before, _ = self.compare()
        after, _ = self.compare(found_changes={"lostorfoundat": NOW + timedelta(days=2)})
        self.assertAlmostEqual(before["score"], after["score"])

    def test_reports_too_far_apart_are_not_compared(self):
        """MT-03
        input: The found report moved to Ocean City, MD (about 100 miles away), on the same day
        expected: None: the pair is not compared
        reveals: Pets matched across the state
        """
        self.assertIsNone(self.compare(found_changes={"latitude": 38.3365, "longitude": -75.0849, "lostorfoundat": NOW}))

    def test_mixed_breed_counts_as_no_breed(self):
        """MT-04
        input: The lost report's breed "Mixed Breed"; both photos guessed Boxer and Pug by the AI
        expected: stated_breed is None, and the reasons say "+ Breeds agree"
        reveals: "Mixed Breed" treated as a breed that matches nothing
        """
        self.assertIsNone(matching.stated_breed(LOST))
        self.assertIn("+ Breeds agree", self.compare()[1])

    def test_descriptions_are_compared_only_when_both_wrote_details(self):
        """MT-05
        input: The lost report with no details
        expected: No description score and no "Descriptions" reason
        reveals: Empty details scored against full ones
        """
        scores, reasons = self.compare(lost_changes={"description": None})
        self.assertIsNone(scores["text"])
        self.assertNotIn("Descriptions", reasons)

    def test_grey_and_silver_agree(self):
        """MT-06
        input: Lost colors grey and white; found color silver
        expected: "+ Colors agree"
        reveals: The same coat called different colors never matching
        """
        reasons = self.compare({"colors": ["grey", "white"]}, {"colors": ["silver"]})[1]
        self.assertIn("+ Colors agree", reasons)

    def test_the_reasons_hold_no_values(self):
        """MT-07
        input: compareReports(lost report, found report)
        expected: Every line starts with "+ " or "- ", with no numbers or colons
        reveals: Reasons repeating details shown elsewhere
        """
        for line in self.compare()[1].splitlines():
            self.assertIn(line[:2], ("+ ", "- "))
            self.assertFalse(any(character.isdigit() or character == ":" for character in line), line)

    def test_a_different_sex_and_weight_count_against(self):
        """MT-08
        input: The found report female and 20 lb, against a male of 44 lb
        expected: "- Different sex" and "- Different weight"
        reveals: Clear differences ignored
        """
        reasons = self.compare(found_changes={"sex": "female", "weight": 20.0})[1]
        self.assertIn("- Different sex", reasons)
        self.assertIn("- Different weight", reasons)

    def test_the_search_radius_grows_3_miles_a_day_up_to_60(self):
        """MT-09
        input: searchRadiusMiles(0), (2) and (30)
        expected: 6, 12 and 60 miles (config.ini: 6, 3 a day, 60 at most)
        reveals: Radius not growing, or growing without limit
        """
        radii = [matching.search_radius_miles(days) for days in (0, 2, 30)]
        self.assertEqual(radii, [6, 12, 60])


class AIMatchingTests(SiteTest):
    """UC-05 View AI-Assisted Potential Matches with the real AI models. REQ-04, REQ-07.
    purpose: Checks the AI's guesses and the match it finds for the same beagle in two different photos.
    setup: The AI models loaded. A verified lost beagle at Parkville, MD (beagle-lost.jpg) and a verified
        found dog at ZIP 21234 with no breed (beagle-found.jpg, the same dog in another photo). Photos:
        tests/photos, from Wikimedia Commons.
    """

    uses_ai = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not ai_available():
            raise unittest.SkipTest("The AI models could not be loaded.")

    def setUp(self):
        super().setUp()
        self.owner = self.client()
        self.submit_and_sign_in(
            self.owner, photos=[("beagle.jpg", photo("beagle-lost.jpg"))], report_title="Lost beagle Richard",
            colors="tan, white, black", location="Parkville, MD", details="Answers to Richard. Loud bark, loves food.",
        )
        self.finder = self.client()
        self.found = self.submit_and_sign_in(
            self.finder, photos=[("dog.jpg", photo("beagle-found.jpg"))], post_type="found", email_address="finder@example.com",
            report_title="Found beagle at the fence", breed="", colors="tan, white", location="21234",
            details="Trying to get through a chain link fence. No collar.",
        )

    def test_the_same_beagle_in_two_photos_is_matched(self):
        """MT-10
        input: The two beagle reports, verified one after the other
        expected: One saved match for the owner, with "+ Photos look alike"
        reveals: The AI missing the same pet in a different photo
        """
        matches = self.owner.get("/api/my").json()["matches"]
        self.assertEqual(len(matches), 1)
        self.assertIn("+ Photos look alike", matches[0]["explanation"])

    def test_the_ai_guesses_dog_as_the_species(self):
        """MT-11
        input: The found report's photo
        expected: Three species guesses adding up to 100%, with dog first
        reveals: Species guesses that are wrong or do not add up
        """
        species = self.found["ai_species"]
        self.assertEqual((len(species), species[0][0]), (3, "dog"))
        self.assertAlmostEqual(sum(share for _, share in species), 1.0)

    def test_the_breed_guesses_come_from_the_guessed_species(self):
        """MT-12
        input: The found report's photo
        expected: Three breed guesses, all from the dog breed list
        reveals: Breeds of the wrong species guessed
        """
        breeds = [breed for breed, _ in self.found["ai_breeds"]]
        self.assertEqual(len(breeds), 3)
        self.assertTrue(set(breeds) <= set(ai.breed_lists()["dog"]), breeds)

    def test_the_photo_gets_a_description(self):
        """MT-13
        input: The found report's photo
        expected: A description such as "Photo of a tan and white dog that may be a Beagle, ..."
        reveals: Photos with no text for screen readers
        """
        self.assertRegex(self.found["ai_description"], r"^Photo of an? .+ dog")

    def test_a_cat_photo_rates_below_the_same_dog(self):
        """MT-14
        input: A third found report with the same details as the found beagle but a cat's photo (tabby.jpg)
        expected: In the owner's Browse ratings the beagle is rated above the cat photo, and the cat's
            reasons say "- Photos look different"
        reveals: Photos not counting in the score
        """
        self.submit_and_sign_in(
            self.client(), photos=[("cat.jpg", photo("tabby.jpg"))], post_type="found", email_address="cat@example.com",
            report_title="Found pet", breed="", colors="tan, white", location="21234",
            details="Trying to get through a chain link fence. No collar.",
        )
        ratings = {item["report"]["title"]: item for item in self.owner.post("/api/browse", data={}).json()["reports"]}
        beagle, cat = ratings["Found beagle at the fence"], ratings["Found pet"]
        self.assertGreater(beagle["scores"]["score"], cat["scores"]["score"])
        self.assertIn("- Photos look different", cat["explanation"])


if __name__ == "__main__":
    unittest.main()
