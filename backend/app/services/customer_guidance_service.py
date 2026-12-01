"""Read-only general guidance, independent of shopping plans and basket state."""

from __future__ import annotations

import re

from app.ai.agents.tools import detect_language_mode, normalize_message_text

SOURCE = "customer_guidance"
_CORNELL = "https://www.vet.cornell.edu/departments-centers-and-institutes/cornell-feline-health-center/health-information/feline-health-topics/"
_CARE = _CORNELL + "choosing-and-caring-your-new-cat"
_FOOD = _CORNELL + "feeding-your-cat"
_ENVIRONMENT = "https://catvets.com/resource/2024-indoor-outdoor-lifestyle-position-statement/"
_BREATHING = _CORNELL + "dyspnea-difficulty-breathing"
_CAT = re.compile(r"\b(?:cats?|kittens?|bill[yi](?:an)?|billiyaan|billi(?:yon|on))\b")
_HUMAN = re.compile(r"\b(?:i (?:feel|am|m) (?:sick|unwell|ill)|i need (?:some )?medicine|meri tab[iy]yat)\b")
_PET_REFERENCE = re.compile(r"\b(?:my (?:pet|kitten|cat)|meri billi|meri cat|usko|usay|uski|my kitten)\b")
_SHOPPING = re.compile(
    r"\b(?:buy|purchase|add to (?:my )?cart|order|sell|store|shopping|listings?|price|budget|in stock|"
    r"catalog|checkout|delivery|pickup|kharid\w*|qeemat|products?|services?|book|booking|appointment|contact)\b"
)
_HEALTH = re.compile(
    r"\b(?:sick|unwell|life threatening|not eating|won t eat|not drinking|vomit\w*|diarrh\w*|bleed\w*|"
    r"pain|injur\w*|fever|treat(?:ment|ing)?|medicine|medicines|medicne|medication|dose|dosage|diagnos\w*|symptoms?|"
    r"throwing up|gagging|can t pee|cannot pee|can t urinate|cannot urinate|dawa(?:i)?|bukhar|ulti|"
    r"khana na(?:hi)?|(?:khana|kha) nahi (?:kha|khati|khata|kha rahi|kha raha|kha rhi|kha rha)|"
    r"tab[iy]yat (?:kharab|khrab)|ilaj|ilaaj)\b"
)
_BREATHING_TROUBLE = re.compile(
    r"\b(?:difficulty breathing|struggling to breathe|trouble breathing|can t breathe|cannot breathe|"
    r"open mouth breathing|saans (?:nahi|nh[iy]) (?:le|aa)|saans lene mein (?:mushkil|dikkat|takleef))\b"
)
_ABOUT = re.compile(
    r"\b(?:about|related|care|routine|bary|baray|bare|information|guide|care tips|basics|tell|bata\w*)\b"
)
_FOOD_WORD = re.compile(r"\b(?:food|diet|feed\w*|khan[aeiy]|khila\w*|pani|water|hydration|wet|dry|milk|doodh)\b")
_LITTER_WORD = re.compile(r"\b(?:litter|toilet|litterbox|tray|cleaning|safai)\b")
_PLAY_WORD = re.compile(r"\b(?:play\w*|toy[s]?|scratch\w*|enrichment|khel\w*|khilon\w*)\b")
_VET_WORD = re.compile(r"\b(?:vet|vets|veterinar\w*|checkups?|check up|vaccin\w*|teek\w*)\b")
_CONTEXTUAL = re.compile(
    r"^(?:aur |and |also |what about |how about |kya |uska |uski |unka |unki |their |its |un ka |un ki )|"
    r"\b(?:my cat|unko|usko|usay|unke|uske|kitten|them|their|its|should)\b"
)
_ROMAN_MARKERS = re.compile(r"\b(?:mjy|mjhe|bary|baray|bare|kya|kia|say related|se related|khana|saans|billi|uski)\b")
_KITTEN = re.compile(r"\b(?:kittens?|billi ka bacha|billi ka bachcha|billi ke bachay)\b")
_ADULT = re.compile(r"\b(?:adult cat|adult cats|adult billi|grown cat)\b")

# Standard information common to cats generally. It is not drawn from product
# descriptions or from an owner's documents, which could contain treatment advice.
_TOPICS = {"overview", "food", "litter", "play", "vet", "health"}
_CATALOG_TERMS = {"food": "cat food", "litter": "cat litter", "play": "cat toys"}


def guidance_catalog_query(text: str, stored: dict | None, *, revision: int = 0) -> str:
    """Resolve a shopping reference to the current care topic without adding an item."""
    if isinstance(stored, dict) and stored.get("revision") == revision:
        subject = _CATALOG_TERMS.get(stored.get("topic"))
        words = normalize_message_text(text)
        roman = detect_language_mode(text) != "english"
        if subject and words in {"how much is it", "price", "qeemat"}:
            return subject + " ki qeemat kya hai?" if roman else "What is the price of " + subject + "?"
        if subject and re.fullmatch(
            r"(?:where can i buy (?:it|that|this)|show me (?:some|options)|"
            r"(?:is )?it (?:available|in stock)|yeh kahan mil\w*)",
            words,
        ):
            return "Kya " + subject + " available hai?" if roman else "Is " + subject + " available?"
    return text


def guidance_reply(
    text: str, stored: dict | None = None, *, revision: int = 0,
) -> tuple[str, dict] | None:
    words = normalize_message_text(text)
    active = stored if isinstance(stored, dict) and stored.get("revision") == revision and stored.get("topic") in _TOPICS else {}
    cat = bool(_CAT.search(words))
    pet_reference = bool(_PET_REFERENCE.search(words))
    if _HUMAN.search(words) and not cat:
        return None

    breathing = bool(_BREATHING_TROUBLE.search(words))
    health = bool(_HEALTH.search(words)) or bool(
        active.get("topic") == "health" and re.search(r"\b(?:what can i (?:give|do)|kya (?:doon|dun|karun))\b", words)
    )
    if (cat or active) and (breathing or health):
        # Product availability can use the catalog. A symptom, dose, or request
        # for treatment goes to veterinary guidance even if it includes "buy".
        explicit_product_lookup = _SHOPPING.search(words) and not breathing and not re.search(
            r"\b(?:dose|dosage|diagnos\w*|which medicine|kons[yi] dawa|kya dawa|symptoms?|treat\b)\b|"
            r"\b(?:my cat|meri billi|meri cat|uski|usko)\b", words
        )
        if explicit_product_lookup:
            return None
        topic = "health"
    else:
        if _SHOPPING.search(words):
            return None
        topic = next((name for name, pattern in (
            ("vet", _VET_WORD), ("food", _FOOD_WORD), ("litter", _LITTER_WORD), ("play", _PLAY_WORD),
        ) if pattern.search(words)), "")
        # A stand-alone "cat food" is a catalog query. An actual question or a
        # short continuation of a cat-care conversation is a guidance turn.
        contextual = bool(active and (len(words.split()) <= 4 or _CONTEXTUAL.search(words)))
        if not topic and active.get("topic") == "food" and (_KITTEN.search(words) or _ADULT.search(words) or words == "adult"):
            topic = "food"
        if topic:
            question = bool(re.search(r"\b(?:how|what|when|why|should|can|guide|bata\w*|kaise|kya|kia|kitna|kitne)\b", words))
            if not ((cat and question) or (active and (cat or contextual or pet_reference))):
                return None
        elif cat and (_ABOUT.search(words) or _KITTEN.search(words) or active) and (
            _ABOUT.search(words) or len(words.split()) <= 4 or _CONTEXTUAL.search(words)
        ):
            topic = "overview"
        elif not cat and active and re.fullmatch(r"(?:tell me more|anything else|aur batao|aur tell|mazeed batao|aur|yes|yeah|haan|han|ji|jee)", words):
            topic = active["topic"]
        else:
            return None

    roman = bool(_ROMAN_MARKERS.search(words)) or detect_language_mode(text) != "english"
    if active and active.get("roman") and len(words.split()) <= 5:
        roman = True
    stage = "kitten" if _KITTEN.search(words) else "adult" if _ADULT.search(words) or words == "adult" else active.get("stage", "")
    continuing = active.get("topic") == topic
    urgent = topic == "health" and (breathing or bool(continuing and active.get("urgent")))
    if topic == "health":
        if urgent:
            reply = ("Agar billi ko saans lene mein mushkil ho rahi hai, foran emergency vet se rabta karein."
                     if roman else "If your cat is having trouble breathing, contact an emergency veterinarian right away.")
            source = _BREATHING
        else:
            reply = ("Afsos, aapki billi ki tabiyat theek nahi lag rahi. Vet se rabta karein aur batayein ke "
                     "symptoms kab se hain aur khanay, pani ya litter box ke istemal mein kya tabdeeli aayi hai. "
                     "Dawa ya dose vet se confirm karein."
                     if roman else "Contact a veterinarian and tell them when the symptoms started and whether your cat's eating, "
                     "drinking, or litter-box habits changed. Ask the vet about any medication or dose.")
            source = _CARE
    elif topic == "food":
        if stage == "kitten":
            reply = ("Kitten ke liye aisa khana chunain jo label par kittens ke liye complete aur balanced ho. "
                     "Saaf pani hamesha available rakhein. Agar kitten abhi doodh se khanay par aa rahi hai, vet se feeding plan poochain."
                     if roman else "Choose a complete, balanced food labelled for kittens and keep fresh water available. "
                     "If your kitten is still weaning, ask your veterinarian for a feeding plan.")
        else:
            reply = ("Billi ki age ke hisaab se complete aur balanced cat food chunain aur saaf pani hamesha rakhein. "
                     "Aapki billi kitten hai ya adult? Is se food ki category chunne mein madad milegi."
                     if roman else "Choose a complete, balanced food for your cat's life stage and keep fresh water available. "
                     "Is your cat a kitten or an adult? That helps narrow down the right type of food.")
        if stage == "adult":
            reply = ("Adult billi ke liye complete aur balanced adult cat food chunain aur saaf pani hamesha rakhein."
                     if roman else "Choose a complete, balanced adult cat food and keep fresh water available.")
        source = _FOOD
    elif topic == "litter":
        reply = ("Litter box ko khanay aur pani se door, ek pur-sukoon jagah par rakhein. Usey saaf rakhein aur "
                 "billi ko asaani se andar jane ki jagah dein."
                 if roman else "Put the litter box in a quiet, accessible spot away from food and water. Scoop it regularly and keep it clean.")
        source = _CARE
    elif topic == "play":
        reply = ("Billi ke saath roz interactive play karein. Scratching post, chhupne ki jagah aur araam ke liye "
                 "mehfooz perch dein."
                 if roman else "Give your cat regular interactive play, a scratching post, a place to hide, and a safe perch to rest on.")
        source = _ENVIRONMENT
    elif topic == "vet":
        reply = ("Vet routine check-up mein billi ki sehat dekh sakta hai aur age aur health history ke mutabiq "
                 "vaccinations ka plan bata sakta hai."
                 if roman else "A routine vet visit helps review your cat's health and set a vaccination plan based on age and health history.")
        source = _CARE
    elif continuing:
        reply = ("Bilkul, cats ki care se shuru karte hain. Ghar mein khanay, pani, litter box aur araam ki jagah alag rakhein, "
                 "aur roz thori der khelain. Aapko khanay, litter training ya routine check-up ke baare mein zyada maloomat chahiye?"
                 if roman else "For a good setup at home, give your cat separate places to eat, drink, use the litter box, and rest. "
                 "Make time for play each day. Would you like more detail on feeding, litter care, or vet visits?")
        source = _CARE
    else:
        reply = ("Billi ki rozmarra care ke liye age ke hisaab se cat food, saaf pani, saaf litter box aur khelne ka waqt zaroori hain. "
                 "Aap khanay, litter box, ya vet check-ups ke baare mein poochna chahte hain?"
                 if roman else "Start with food suited to your cat's age, fresh water, a clean litter box, and regular play. "
                 "Would you like help with feeding, litter care, or vet check-ups?")
        source = _CARE
    return reply + f"\n\n[{'Vet ki guide' if roman else 'Veterinary guidance'}]({source})", {
        "topic": topic, "stage": stage, "roman": roman, "revision": revision, "urgent": urgent,
    }
