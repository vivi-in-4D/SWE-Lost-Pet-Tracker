"""
scoring how well a lost report and a found report match (UC-05).

compare_reports gives the scores and the reasons: one line per part, "+" when it agrees
and "-" when it differs. the reasons never repeat values shown with the reports.
"""

import math
import re

import ai
import database as db


SETTINGS = db.SETTINGS

# a part at or above this counts as agreeing (+ in the reasons)
AGREES = 0.5

# descriptions shorter than this count for less
FULL_TEXT_WORDS = 15

# breed answers that name no breed
VAGUE_BREEDS = {"", "mixed breed", "mixed", "mix", "mutt", "unknown", "not sure", "none"}

# color words for the same coat
SAME_COLORS = {
    "grey": "gray", "silver": "gray", "blue": "gray",
    "yellow": "cream", "gold": "cream", "golden": "cream", "blond": "cream", "blonde": "cream",
    "beige": "cream", "buff": "cream", "apricot": "cream", "wheaten": "cream",
    "ginger": "orange", "red": "orange",
    "chocolate": "brown", "liver": "brown", "tan": "brown", "fawn": "brown", "caramel": "brown",
}


def compare_reports(lost, found):
    """(scores, reasons), or None when too far apart. date order is ignored, since posters get it wrong."""
    days = days_between(lost, found)
    miles = distance_miles(lost, found)
    if not is_in_range(days, miles):
        return None
    return score_match(lost, found, miles, search_radius_miles(days))


def lost_and_found(report_a, report_b):
    """the two reports as (lost, found)"""
    if report_a["posttype"] == "lost":
        return report_a, report_b
    return report_b, report_a


def days_between(lost, found):
    return abs((found["lostorfoundat"] - lost["lostorfoundat"]).total_seconds()) / 86400


def search_radius_miles(days_apart):
    """grows each day apart, up to a cap"""
    radius = SETTINGS["base_radius_miles"] + SETTINGS["radius_growth_miles_per_day"] * days_apart
    return min(radius, SETTINGS["max_radius_miles"])


def is_in_range(days_apart, miles):
    """within three search radii"""
    return miles <= 3 * search_radius_miles(days_apart)


def distance_miles(place_a, place_b):
    """great-circle (haversine) distance"""
    latitude_a = math.radians(place_a["latitude"])
    latitude_b = math.radians(place_b["latitude"])
    latitude_gap = latitude_b - latitude_a
    longitude_gap = math.radians(place_b["longitude"] - place_a["longitude"])

    half_chord = (
        math.sin(latitude_gap / 2) ** 2
        + math.cos(latitude_a) * math.cos(latitude_b) * math.sin(longitude_gap / 2) ** 2
    )
    earth_radius_miles = 3958.8
    return 2 * earth_radius_miles * math.asin(min(1.0, math.sqrt(half_chord)))


def score_match(lost, found, miles, radius):
    """({"score", "attribute", "image", "text"}, reasons). scores run from 0 to 1.

    a part that cannot be scored is None and left out of the overall score.
    """
    reasons = [reason(miles <= radius, "Close by", "Far apart")]
    attribute_scores = []

    comparisons = [
        compare_breeds(lost, found),
        compare_sets("Colors", color_set(lost), color_set(found)),
        compare_sets("Markings", words(" ".join(lost["markings"])), words(" ".join(found["markings"]))),
        compare_sexes(lost, found),
        compare_weights(lost, found),
    ]
    for comparison in comparisons:
        if comparison is not None:
            similarity, line = comparison
            attribute_scores.append(similarity)
            reasons.append(line)

    image_score = ai.image_similarity(photo_files(lost), photo_files(found))
    if image_score is not None:
        reasons.append(reason(image_score >= AGREES, "Photos look alike", "Photos look different"))

    # only when both posters wrote details
    text_score = None
    if lost["description"] and found["description"]:
        text_score = ai.text_similarity(report_text(lost), report_text(found))
    if text_score is not None:
        reasons.append(reason(text_score >= AGREES, "Descriptions alike", "Descriptions differ"))

    scores = {
        "attribute": sum(attribute_scores) / len(attribute_scores) if attribute_scores else None,
        "image": image_score,
        "text": text_score,
    }
    shortest_text = min(len(written_words(lost)), len(written_words(found)))
    weighted_scores = [
        (SETTINGS["distance_weight"], math.exp(-miles ** 2 / (2 * radius ** 2))),
        (SETTINGS["attribute_weight"], scores["attribute"]),
        (SETTINGS["image_weight"], scores["image"]),
        (SETTINGS["text_weight"] * min(1.0, shortest_text / FULL_TEXT_WORDS), scores["text"]),
    ]
    weighted_scores = [(weight, score) for weight, score in weighted_scores if score is not None]

    total_weight = sum(weight for weight, score in weighted_scores)
    weighted_total = sum(weight * score for weight, score in weighted_scores)
    scores["score"] = weighted_total / total_weight if total_weight else 0.0
    return scores, "\n".join(reasons)


def reason(agrees, if_agrees, if_differs):
    """such as "+ Colors agree" or "- Colors differ" """
    return f"+ {if_agrees}" if agrees else f"- {if_differs}"


# ----- the details -----

def compare_sets(label, lost_items, found_items):
    """(similarity, reason), or None if either is empty.

    similarity is the share of the shorter list found in the other, so listing fewer is not a penalty.
    """
    if not lost_items or not found_items:
        return None

    shared = lost_items & found_items
    similarity = len(shared) / min(len(lost_items), len(found_items))

    return similarity, reason(similarity >= AGREES, f"{label} agree", f"{label} differ")


def compare_sexes(lost, found):
    if lost["sex"] not in ("male", "female") or found["sex"] not in ("male", "female"):
        return None
    same = lost["sex"] == found["sex"]
    return float(same), reason(same, "Same sex", "Different sex")


def compare_weights(lost, found):
    if not lost["weight"] or not found["weight"]:
        return None

    similarity = min(lost["weight"], found["weight"]) / max(lost["weight"], found["weight"])
    return similarity, reason(similarity >= 0.8, "Similar weight", "Different weight")


def color_set(report):
    return {SAME_COLORS.get(color, color) for color in report["colors"]}


def same_color_words(colors):
    """every word for the same coats, such as gray, grey and silver"""
    wanted = {SAME_COLORS.get(color, color) for color in colors}
    return sorted(wanted | {word for word, color in SAME_COLORS.items() if color in wanted})


def words(text):
    """words of three or more letters, in lower case"""
    return set(re.findall(r"[a-z0-9]{3,}", (text or "").lower()))


def written_words(report):
    """words of the title and details"""
    return re.findall(r"\w+", f"{report['title']} {report['description'] or ''}")


# ----- breeds -----

def compare_breeds(lost, found):
    """(similarity, reason), or None if either breed is unknown.

    a named breed counts fully. otherwise each AI guess counts by its share.
    the AI's guesses for both photos are compared too, and the closer result is used.
    """
    pairs = [
        (breed_shares(lost), breed_shares(found)),
        (ai_breed_shares(lost), ai_breed_shares(found)),
    ]
    similarities = [
        sum(min(share, found_shares.get(breed, 0)) for breed, share in lost_shares.items())
        for lost_shares, found_shares in pairs
        if lost_shares and found_shares
    ]
    if not similarities:
        return None

    similarity = max(similarities)
    return similarity, reason(similarity >= AGREES, "Breeds agree", "Breeds differ")


def stated_breed(report):
    """the poster's breed, or None when missing or vague"""
    breed = (report["breed"] or "").strip()
    return None if breed.lower() in VAGUE_BREEDS else breed


def breed_shares(report):
    """{breed: share} from the poster's breed, or else from the AI"""
    if stated_breed(report):
        return {stated_breed(report).lower(): 1.0}
    return ai_breed_shares(report)


def ai_breed_shares(report):
    return {breed.lower(): share for breed, share in report["ai_breeds"]}


# ----- text and photos -----

def report_text(report):
    """title and details. breed, colors and markings are compared on their own."""
    return f"{report['title']}. {report['description'] or ''}"


def photo_files(report):
    return [db.UPLOADS_FOLDER / address.removeprefix("/uploads/") for address in report["photos"]]


def percent(score):
    """0 to 1 as a whole percentage"""
    return int(score * 100 + 0.5)
