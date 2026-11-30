"""
the AI models. all run on this computer, with no account or API key:

    DINOv2 small        how alike two photos look
    CLIP ViT-B/32       species, breed and color guesses
    all-MiniLM-L6-v2    how alike two descriptions are

    python ai.py        download them once

with enabled = false under [ai], or without the AI packages, every function returns None
and the site works without them.
"""

import functools
import io
import sys
from types import SimpleNamespace

import database as db


ENABLED = db.CONFIG["ai"].getboolean("enabled")
ANIMALS_FILE = db.BACKEND_FOLDER / "data" / "animals.txt"

IMAGE_MODEL = "facebook/dinov2-small"
CLIP_MODEL = "openai/clip-vit-base-patch32"
TEXT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
MODEL_VERSION = "dinov2-small, clip-vit-b32"

COLORS = (
    "black", "white", "gray", "silver", "blue", "brown", "chocolate", "tan", "fawn", "cream",
    "golden", "yellow", "orange", "red", "brindle", "merle", "spotted", "striped",
    "tabby", "calico", "tortoiseshell", "tuxedo",
)

# raw similarities are stretched so the low end means "no more alike than unrelated pets"
# and the high end "the same pet". measured on sample photos and texts.
IMAGE_RANGE = (0.2, 0.7)
TEXT_RANGE = (0.4, 0.8)


@functools.cache
def models():
    """loaded once, when first needed. None when AI is off."""
    if not ENABLED:
        return None

    try:
        import torch
        from transformers import AutoImageProcessor, AutoModel, AutoTokenizer, CLIPModel, CLIPProcessor

        return SimpleNamespace(
            torch=torch,
            image_processor=AutoImageProcessor.from_pretrained(IMAGE_MODEL),
            image_model=AutoModel.from_pretrained(IMAGE_MODEL).eval(),
            clip_processor=CLIPProcessor.from_pretrained(CLIP_MODEL),
            clip_model=CLIPModel.from_pretrained(CLIP_MODEL).eval(),
            tokenizer=AutoTokenizer.from_pretrained(TEXT_MODEL),
            text_model=AutoModel.from_pretrained(TEXT_MODEL).eval(),
        )
    except (ImportError, OSError) as error:
        print(f"The AI models could not be loaded, so matching will use the written details only. ({error})")
        return None


def open_image(source):
    """from a file path or bytes, or None if unreadable"""
    from PIL import Image, UnidentifiedImageError

    if isinstance(source, bytes):
        source = io.BytesIO(source)

    try:
        return Image.open(source).convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        return None


def rescale(value, value_range):
    """stretch to 0..1 using the range"""
    low, high = value_range
    return min(1.0, max(0.0, (float(value) - low) / (high - low)))


# ----- photo and text similarity -----

def image_similarity(lost_photos, found_photos):
    """0 to 1, from the closest pair of photos"""
    if models() is None:
        return None

    lost = [embedding for embedding in map(photo_embedding, lost_photos) if embedding is not None]
    found = [embedding for embedding in map(photo_embedding, found_photos) if embedding is not None]
    if not lost or not found:
        return None

    return rescale(max(a @ b for a in lost for b in found), IMAGE_RANGE)


def photo_embedding(path):
    """DINOv2 embedding, cached next to the photo as a .pt file. None if unreadable."""
    ai = models()
    saved = path.with_suffix(".pt")
    if saved.exists():
        return ai.torch.load(saved)

    image = open_image(path)
    if image is None:
        return None

    with ai.torch.no_grad():
        inputs = ai.image_processor(images=image, return_tensors="pt")
        embedding = ai.image_model(**inputs).pooler_output[0]

    embedding = ai.torch.nn.functional.normalize(embedding, dim=0)
    ai.torch.save(embedding, saved)
    return embedding


def text_similarity(text_a, text_b):
    """0 to 1, by meaning"""
    ai = models()
    if ai is None:
        return None

    with ai.torch.no_grad():
        inputs = ai.tokenizer([text_a, text_b], padding=True, truncation=True, return_tensors="pt")
        tokens = ai.text_model(**inputs).last_hidden_state

    # average of the tokens, without padding
    mask = inputs["attention_mask"].unsqueeze(-1)
    sentences = (tokens * mask).sum(dim=1) / mask.sum(dim=1)
    a, b = ai.torch.nn.functional.normalize(sentences, dim=1)
    return rescale(a @ b, TEXT_RANGE)


# ----- species, breed and color guesses -----

def suggest(photo, what, species=""):
    """three likeliest species, or breeds of species, as (name, share) pairs adding up to 1.

    None when AI is off or the photo is unreadable. empty when the species has no breed list.
    """
    image = open_image(photo) if models() else None
    if image is None:
        return None

    if what == "species":
        return species_guesses(image)
    return breed_guesses(image, species)


def describe_photo(path):
    """the AI's own guesses: three species, three breeds of the top species, two colors. None if unreadable."""
    image = open_image(path) if models() else None
    if image is None:
        return None

    species = species_guesses(image)
    return {
        "species": species,
        "breeds": breed_guesses(image, species[0][0]),
        "colors": clip_guesses(image, COLORS, "a photo of a {} pet.")[:2],
    }


def species_guesses(image):
    return top_three(image, list(breed_lists()), "a photo of a {}, a kind of pet.")


def breed_guesses(image, species):
    breeds = breed_lists().get(species.strip().lower())
    if not breeds:
        return []
    return top_three(image, breeds, "a photo of a {}, a type of " + species.strip().lower() + ".")


def top_three(image, labels, template):
    """(label, share) pairs adding up to 1"""
    guesses = clip_guesses(image, labels, template)[:3]
    total = sum(confidence for _, confidence in guesses)
    return [(label, confidence / total) for label, confidence in guesses]


def clip_guesses(image, labels, template):
    """(label, confidence) for every label, best first"""
    ai = models()
    prompts = [template.format(label) for label in labels]

    with ai.torch.no_grad():
        inputs = ai.clip_processor(text=prompts, images=image, return_tensors="pt", padding=True)
        confidences = ai.clip_model(**inputs).logits_per_image.softmax(dim=1)[0]

    return sorted(zip(labels, confidences.tolist(), strict=True), key=lambda guess: guess[1], reverse=True)


@functools.cache
def breed_lists():
    """{species: [breeds]} from data/animals.txt, one "dog: Beagle, Boxer, ..." line each"""
    breeds = {}
    for line in ANIMALS_FILE.read_text(encoding="utf-8").splitlines():
        species, _, names = line.partition(":")
        if species.strip():
            breeds[species.strip().lower()] = [name.strip() for name in names.split(",") if name.strip()]
    return breeds


def main():
    if not ENABLED:
        sys.exit("AI is turned off. Set enabled = true under [ai] in config.ini first.")

    print("Downloading the AI models (about 1 GB, only the first time)...")
    if models() is None:
        sys.exit("The models could not be loaded. Install them with: python install.py")
    print("The AI models are ready.")


if __name__ == "__main__":
    main()
