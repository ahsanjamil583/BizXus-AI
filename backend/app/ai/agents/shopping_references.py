"""Resolve customer product references using the authorized live catalog only.

No LLM-supplied IDs, cross-tenant lookup, cart mutation or payment side effects.
The existing basket proposal/confirmation layer remains the only writer.
"""
import re
from dataclasses import dataclass

from app.ai.agents.tools import (
    PRICE_PHRASE,
    PRODUCT_FAMILY_SYNONYMS,
    expand_family_tokens,
    extract_requested_attributes,
    find_best_variant_match,
    format_price,
    normalize_message_text,
    tokenize,
    unavailable_catalog_reply,
)
from app.core.item_views import customer_item_view


@dataclass
class ReferenceResolution:
    items: list[dict]
    focus_id: str | None = None
    comparison_ids: list[str] | None = None
    update_context: bool = False
    reply: str | None = None
    offer_marketplace: bool = False


REFERENCE = re.compile(r"\b(?:it|its|this(?: item| product| mobile| shirt| one)?|that (?:item|product|one)|these|those|both|them|yeh|ye|iska|iski|iske|is ki|is ka|is ke|iss|dono|in dono|us ki|us ka|wohi|wahi|usi)\b")
ORDINAL = re.compile(r"\b(?:first|second|third|fourth|fifth|last|1st|2nd|3rd|4th|5th|pehla|pehli|pehle|pehlay|dusra|doosra|dusri|doosri|dusre|doosray|teesra|teesri|teesre|tisra|tisri|tisre|chautha|chauthi|panchwa|paanchwa|akhri|aakhri)(?: (?:one|item|product|products|wala|wali|wale))?\b")
ORDINALS = {word: i for i, words in enumerate((
    "first 1st pehla pehli pehle pehlay",
    "second 2nd dusra doosra dusri doosri dusre doosray",
    "third 3rd teesra teesri teesre tisra tisri tisre",
    "fourth 4th chautha chauthi",
    "fifth 5th panchwa paanchwa",
)) for word in words.split()}
ORDINALS.update({"last": -1, "akhri": -1, "aakhri": -1})
COMPARE = re.compile(r"\b(?:compare|comparison|versus|vs|difference|farq|muqabla|better|cheaper|cheapest|sasta|sasti|behtar)\b")
CHEAPER = re.compile(r"\b(?:cheaper|cheapest|sasta|sasti|lowest price|less expensive)\b")
MARKET = re.compile(r"\b(?:marketplace|other (?:business(?:es)?|stores?|shops?|pharmac(?:y|ies)|restaurants?)|another (?:business|store|shop|pharmacy|restaurant)|different (?:business|store|shop)|elsewhere|dusri (?:shop|dukan|pharmacy)|doosri (?:shop|dukan|pharmacy))\b")
DETAIL = re.compile(r"\b(?:details?|specifications?|specs|description|pack size|ingredients|features|variants?|options?|colou?rs?|sizes?|warranty|information)\b")
PRODUCT_QUERY = re.compile(r"\b(?:do you (?:have|sell|stock)|is .+ available|price of|cost of|looking for|i (?:want|need)|can i (?:buy|get)|find me|show me|have any|sell|chahiye|milta|milti|available hai|price|qeemat|kitne ka|kitni ki)\b")
BROWSE = re.compile(r"\b(?:all products|all items|your products|your catalog|your menu|what (?:do you have|is available)|show (?:me )?(?:the )?(?:catalog|menu|products|items|services)|available products|available services|kya available|kya milta)\b")
ACTION = re.compile(r"\b(?:add|buy|order|purchase|book|reserve|remove|delete|quantity|cart|basket|checkout|chahiye|kharid|daal|dal|shamil|hata|mangwa)\b")
NOISE = set("a an the this that it its these those product products item items one ones your my you me do have has is are was be can could please tell show what which how much many available availability stock price prices cost costs details detail compare comparison versus vs difference between and or with about of for to in on at from add buy order purchase book reserve remove delete quantity cart basket checkout need want get give another other different color colour colors colours size sizes variant variants options information specs specifications features description warranty cheaper cheapest better first second third fourth fifth last yeh ye iska iski iske is us ka ki ke hai hain kya mujhe mjhe chahiye bata batao dein do kitna kitni kitne qeemat daal dal shamil dono farq aur wala wali wale pehla pehli pehle pehlay dusra doosra dusri doosri dusre doosray teesra teesri teesre sasta sasti behtar black white red blue green large medium small xl xxl two three four five six seven eight nine ten aik ek ak teen char chaar panch paanch cheh chay saat dozen pieces units bottles does want would like business shop store seller sell sells offer carry milta milti milte same spec".split())
STATUS = {"in_stock": "In stock", "low_stock": "Low stock", "out_of_stock": "Out of stock", "not_tracked": "Stock not tracked"}


def _id(item):
    return str(item["_id"])


NOISE.update({"mein", "main", "mai", "wohi", "wahi", "usi"})


def _terms(text):
    return {word.rstrip('s') if len(word) > 4 and word.endswith('s') else word for word in normalize_message_text(text).split() if len(word) > 2 and not word.isdigit() and word not in NOISE}


def _requested_category(text):
    terms = _terms(text)
    return next((family for family in PRODUCT_FAMILY_SYNONYMS if terms == _terms(family)), None)


def reference_search_terms(message):
    """Catalog lookup terms for items outside the default catalog window."""
    category = _requested_category(message)
    if category:
        return sorted(PRODUCT_FAMILY_SYNONYMS[category])
    return sorted(_terms(message), key=lambda term: (-len(term), term))[:8]


def _catalog_text(item):
    return " ".join([str(item.get("name", "")), str(item.get("description", "")), " ".join(map(str, item.get("tags") or []))])


def _named_items(text, items):
    """Full names take precedence; partial names must match actual name words."""
    exact = []
    partial = []
    words = _terms(text)
    for item in items:
        name = normalize_message_text(item.get("name", ""))
        if name and re.search(r"\b" + re.escape(name) + r"\b", text):
            exact.append(item)
        elif words & _terms(name):
            partial.append(item)
    # Keep genuinely distinct partial mentions alongside full names for comparisons.
    if exact:
        remaining = words - set().union(*(_terms(item.get("name", "")) for item in exact))
        partial = [item for item in partial if remaining & _terms(item.get("name", ""))]
    exact.sort(key=lambda item: text.find(normalize_message_text(item.get("name", ""))))
    if not exact and partial:
        scores = [len(words & _terms(item.get("name", ""))) for item in partial]
        # Multiple distinguishing name words beat a single common brand/family.
        # Preserve ties rather than choosing an arbitrary product.
        if max(scores) > 1:
            partial = [item for item, score in zip(partial, scores, strict=True) if score == max(scores)]
    return exact + partial, bool(exact)


def _enrich(item, text):
    return {**item, "agentMatchScore": 250, "agentMatchedVariant": find_best_variant_match(text, item)}


def _describe(item, *, details=False):
    view = customer_item_view(item)
    name = view.get("name", "Item")
    currency = view.get("currency", "PKR")
    variants = [v for v in view.get("variants", []) if v.get("isActive", True)]
    stock = (view.get("stock") or {}).get("status")
    price = view.get("price")
    if variants:
        values = [v.get("price") for v in variants if isinstance(v.get("price"), (int, float))]
        price_text = ("From " + format_price(currency, min(values))) if values else "Price not listed"
        states = {v.get("stockStatus") for v in variants}
        stock = next((s for s in ("in_stock", "low_stock", "not_tracked", "out_of_stock") if s in states), stock)
    else:
        price_text = format_price(currency, price) if isinstance(price, (int, float)) else "Price not listed"
    lines = [f"{name} — {price_text} · {STATUS.get(stock, 'Availability not specified')}"]
    if details and view.get("description"):
        lines.append(str(view["description"])[:600])
    if variants:
        for variant in variants[:6]:
            values = [str(v)[:80] for v in (variant.get("optionValues") or {}).values() if isinstance(v, (str, int, float))]
            vprice = variant.get("price")
            lines.append("  - " + " · ".join(filter(None, [str(variant.get("name") or "Option"), " / ".join(values), format_price(currency, vprice) if isinstance(vprice, (int, float)) else "Price not listed", STATUS.get(variant.get("stockStatus"), "Availability not specified")])))
        if len(variants) > 6:
            lines.append("More options are available on the product page.")
    return "\n".join(lines)


def resolve_shopping_references(message, context, items, ranked, *, language="english", is_confirmation=False):
    """Return a proposed context update and, for read-only turns, grounded text.

    IDs are always resolved from tenant-filtered rows. An ambiguous reference never
    becomes a draft or a basket proposal. Comparison sets are ordered and persistent.
    """
    text = normalize_message_text(message)
    roman = language in {"roman_urdu", "mixed"}
    # Defense in depth: the caller already scopes the database queries. Do not
    # accept foreign or inactive rows even if the caller's retrieval changes.
    items = [i for i in items if context.tenant and i.get("tenantId") == context.tenant["_id"]
             and i.get("status") == "active" and (i.get("isSellable") or i.get("isBookable"))]
    by_id = {_id(i): i for i in items}
    ranked = [i for i in ranked if _id(i) in by_id]
    focus = by_id.get(_id(context.focused_item)) if context.focused_item else None
    recent = [by_id[i] for i in context.recent_item_ids if i in by_id]
    compared = [by_id[i] for i in context.comparison_item_ids if i in by_id]
    if is_confirmation:
        # Let the existing pending-action confirmation machinery own this turn.
        return ReferenceResolution(ranked)
    if MARKET.search(text) or re.search(r"\b(?:switch to|chat with|talk to) (?:another |different |a different )?(?:business|shop|store|pharmacy)\b", text):
        return ReferenceResolution([], reply=("Marketplace mein doosre businesses search karne ke liye Search marketplace select karein. Aapka cart aur chat history safe rahegi." if roman else "Use Search marketplace to look across other businesses. Your saved cart and this conversation will remain intact."), offer_marketplace=True)
    if re.search(r"\b(?:write|generate|solve|debug) (?:me )?(?:a |some |this )?(?:python|javascript|java|code|essay|homework|math|program)\b", text):
        return ReferenceResolution([], reply="I can help with this business's products, services, policies and shopping. What would you like to find?")
    named, exact = _named_items(text, items)
    # A named different business is an explicit scope request, not permission
    # to use the current business's product as if it belonged elsewhere.
    other_business = re.search(r"\bdoes (.+?) (?:sell|stock|have)\b", text)
    if (other_business and other_business.group(1) not in {"it", "this", "this product", "this item", "that product", "that item", "this shop", "this store", "this business", "this pharmacy", normalize_message_text(context.tenant.get("name", ""))}
            and not _named_items(other_business.group(1), items)[0]):
        return ReferenceResolution([], reply="This chat is scoped to the current business. Use Search marketplace to find that business and continue there.", offer_marketplace=True)
    if not named and re.search(r"\b(?:switch to|chat with|talk to)\b", text):
        return ReferenceResolution([], reply="Use Search marketplace to find and explicitly select another business.", offer_marketplace=True)
    # Strong full-name matches should win over pronouns and generic category matches.
    comparison = bool(COMPARE.search(text))
    ordinal = ORDINAL.search(text)
    plural = bool(re.search(r"\b(?:both|these|those|them|dono|in dono)\b", text))
    ref = bool(REFERENCE.search(text) or ordinal)
    action = bool(ACTION.search(text))

    def unavailable(subject=None):
        if subject is None:
            subject = " ".join(word for word in text.split() if _terms(word))[:120]
        reply = unavailable_catalog_reply(context.tenant, subject, roman)
        reply += (" Doosre stores dekhne ke liye Search marketplace use karein."
                  if roman else " You can use Search marketplace to check other stores.")
        return ReferenceResolution([], reply=reply, offer_marketplace=True)

    category = _requested_category(text) if not (named or comparison or ref) else None
    if category:
        category_items = [item for item in items if category in expand_family_tokens(tokenize(_catalog_text(item)))]
        if not category_items:
            return unavailable(category)
        category_ids = {_id(item) for item in category_items}
        matches = [item for item in ranked if _id(item) in category_ids] or category_items[:5]
        if action:
            reply = ("In options mein se aapko kaunsa item chahiye?" if roman else "Which of these items would you like?")
            return ReferenceResolution(matches, reply=reply)
        return ReferenceResolution(matches)

    def ask(options):
        names = "; ".join(f"{idx}. {i.get('name', 'Item')}" for idx, i in enumerate(options[:5], 1))
        return ReferenceResolution([], reply=("Aap kis product ki baat kar rahe hain? " if roman else "Which product do you mean? ") + (names or ("Product ka naam bata dein." if roman else "Please tell me its name.")))

    def _resolve_ordinal_token(word: str, pool: list[dict]) -> dict | None:
        raw_idx = ORDINALS.get(word)
        if raw_idx is None or not pool:
            return None
        resolved = len(pool) - 1 if raw_idx == -1 else raw_idx
        return pool[resolved] if 0 <= resolved < len(pool) else None

    def _effective_price(item: dict) -> tuple[float | None, str]:
        view = customer_item_view(item)
        currency = str(view.get("currency") or (context.tenant.get("settings") or {}).get("currency") or "PKR")
        active_variants = [v for v in (view.get("variants") or []) if v.get("isActive", True) and isinstance(v.get("price"), (int, float))]
        if active_variants:
            return float(min(v["price"] for v in active_variants)), currency
        price = view.get("price")
        return (float(price), currency) if isinstance(price, (int, float)) else (None, currency)

    seller_question = bool(re.search(r"\b(?:which|what|kaun|kon)\b.*\b(?:business|shop|store|seller|dukan|dukaan)\b.*\b(?:sell(?:s|ing)?|stock(?:s|ing)?|have|offer(?:s|ing)?|bech(?:ta|ti|te)?)\b|\bwho sells\b", text))
    if seller_question:
        target = named[0] if len(named) == 1 else (focus or (recent[0] if len(recent) == 1 else None))
        biz_name = context.tenant.get("name", "This business")
        city = ((context.tenant.get("address") or {}).get("city") or "").strip()
        loc = f" ({city})" if city else ""
        if target:
            reply = (
                f"{target.get('name', 'Yeh product')} {biz_name}{loc} bechta hai."
                if roman else
                f"{target.get('name', 'This product')} is sold by {biz_name}{loc}."
            )
            return ReferenceResolution([_enrich(target, message)], focus_id=_id(target), update_context=True, reply=reply)
        reply = (
            f"Aap {biz_name}{loc} ke chat mein hain. Products yahan browse kar sakte hain ya Search marketplace use karein."
            if roman else
            f"You are currently chatting with {biz_name}{loc}. Ask about a product here or use Search marketplace to compare stores."
        )
        return ReferenceResolution([], reply=reply)

    if CHEAPER.search(text) and (compared or len(recent) >= 2):
        pool = compared or recent
        priced = [(item, *_effective_price(item)) for item in pool]
        if all(p is not None for _, p, _ in priced) and len({curr for _, _, curr in priced}) == 1:
            currency = priced[0][2]
            min_price = min(p for _, p, _ in priced)
            winners = [item for item, p, _ in priced if p == min_price]
            if len(winners) == 1:
                winner = winners[0]
                enriched = _enrich(winner, message)
                comp_ids = [_id(i) for i in pool]
                if action:
                    return ReferenceResolution([enriched], focus_id=_id(winner), comparison_ids=comp_ids, update_context=True, reply=None)
                summary_parts = [f"{item.get('name')}: {format_price(curr, p)}" for item, p, curr in priced]
                reply = (
                    f"Sab se sasta product {winner.get('name')} ({format_price(currency, min_price)}) hai. " + "; ".join(summary_parts)
                    if roman else
                    f"{winner.get('name')} is cheaper at {format_price(currency, min_price)}. (" + "; ".join(summary_parts) + ")"
                )
                return ReferenceResolution([enriched], focus_id=_id(winner), comparison_ids=comp_ids, update_context=True, reply=reply)
            return ReferenceResolution([], comparison_ids=[_id(i) for i in pool], reply=("Yeh products ek hi qeemat par hain. Naam ya number batayein." if roman else "Those products are listed at the same price. Please specify which one you want by name or number."))

    if not comparison and not MARKET.search(text) and re.search(r"\b(?:another|koi aur|doosra)\b", text) and (focus or compared or recent):
        excluded_ids = {_id(i) for i in ([focus] if focus else (compared or recent))}
        spec_terms = _terms(text) - {"spec", "specs", "specification", "specifications", "same", "koi", "aur", "doosra", "another"}
        if not spec_terms and focus:
            spec_terms = _terms(str(focus.get("name", "")))
        alternatives = [
            item for item in items
            if _id(item) not in excluded_ids and (not spec_terms or (spec_terms & _terms(f"{item.get('name', '')} {item.get('description', '')}")))
        ]
        if alternatives:
            preview = "; ".join(f"{idx}. {i.get('name', 'Item')}" for idx, i in enumerate(alternatives[:5], 1))
            reply = (
                f"Is business mein yeh milte julte options available hain: {preview}."
                if roman else
                f"Here are other matching options from this business: {preview}."
            )
            return ReferenceResolution([_enrich(i, message) for i in alternatives[:5]], update_context=True, reply=reply)
        return ReferenceResolution(
            [],
            offer_marketplace=True,
            reply=("Is business mein is tarah ka koi aur matching product nahi mila. Doosre businesses dekhne ke liye Search marketplace use karein." if roman else "I could not find another matching product with those specifications in this business. Use Search marketplace to check other stores."),
        )

    if comparison:
        # Resolve each named or ordinal subject independently. Shared brand/category words
        # must not cause unrelated third products to enter the comparison.
        subjects = re.split(r"\b(?:and|aur|with|versus|vs|against)\b", text)
        pool_for_ord = recent or compared
        if len(subjects) >= 2 and len(subjects) <= 5:
            selected = []
            for subject in subjects:
                ord_sub = ORDINAL.search(subject)
                if ord_sub:
                    ord_item = _resolve_ordinal_token(ord_sub.group(0).split()[0], pool_for_ord)
                    if not ord_item:
                        return ask(pool_for_ord) if pool_for_ord else ReferenceResolution([], reply="Please name two to five products from this business to compare.")
                    selected.append(ord_item)
                    continue
                candidates, _ = _named_items(subject, items)
                if not candidates and focus and REFERENCE.search(subject) and not _terms(subject):
                    candidates = [focus]
                if len(candidates) != 1:
                    return ask(candidates) if candidates else ReferenceResolution([], reply="Please name two to five products from this business to compare.")
                selected.extend(candidates)
            selected = list({_id(item): item for item in selected}.values())
        elif len(named) >= 2:
            selected = named
        elif len(named) == 1 and focus and ref and _id(focus) != _id(named[0]):
            selected = [focus, named[0]]
        elif not named and (ref or (compared and not _terms(text)) or re.search(r"\b(?:compare|difference|farq|muqabla)\b", text)):
            pool = compared or recent
            if re.search(r"\b(?:these two|these 2|those two|dono|in dono)\b", text) and not compared and len(pool) > 2:
                return ReferenceResolution([], reply=("Aap kin do products ka muqabla karna chahte hain? " if roman else "Which two products would you like to compare? ") + "; ".join(f"{idx}. {i.get('name', 'Item')}" for idx, i in enumerate(pool[:5], 1)))
            selected = pool[:5] if compared else pool[:2]
        else:
            selected = named
        if not 2 <= len(selected) <= 5:
            return ReferenceResolution([], reply="Please name two to five products from this business to compare." if not roman else "Comparison ke liye is business ke do se paanch products ke naam bata dein.")
        return ReferenceResolution(selected, comparison_ids=[_id(i) for i in selected], update_context=True,
            reply=("Catalog comparison:" if not roman else "Catalog ka comparison:") + "\n\n" + "\n\n".join(f"{n}. {_describe(i, details=True)}" for n, i in enumerate(selected, 1)) + ("\n\nWhich item would you like to discuss?" if not roman else "\n\nAap kis item ke bare mein poochna chahte hain?"))
    if ordinal and not named:
        pool = compared or recent
        selected = _resolve_ordinal_token(ordinal.group(0).split()[0], pool)
        if selected is None:
            return ask(pool)
    elif len(named) == 1:
        selected = named[0]
    elif len(named) > 1:
        if action and exact and all(re.search(r"\b" + re.escape(normalize_message_text(item.get("name", ""))) + r"\b", text) for item in named) and re.search(r"\b(?:and|aur)\b", text):
            # Preserve the existing explicitly named multi-item basket flow.
            return ReferenceResolution([_enrich(item, message) for item in named])
        if action or ref:
            return ask(named)
        if re.search(r"\b(?:price|qeemat|cost|how much)\b", text) and not BROWSE.search(text):
            return ask(named)
        # A newly browsed family with several candidates must not leave the
        # unrelated former product as the target of "it".
        if focus and _id(focus) not in {_id(item) for item in named}:
            return ReferenceResolution(ranked or [_enrich(item, message) for item in named], comparison_ids=[], update_context=True)
        return ReferenceResolution(ranked)
    elif (ref or (focus and focus.get("variants") and extract_requested_attributes(message) and not named)) and not BROWSE.search(text):
        if (plural and len(compared or recent) > 1) or (not focus and len(compared or recent) > 1):
            return ask(compared or recent)
        selected = focus or (recent[0] if len(recent) == 1 else None)
        if selected is None:
            return ask([])
        # Do not answer an unrelated named query with the previously focused item.
        if (PRODUCT_QUERY.search(text) or action) and _terms(text) - _terms(selected.get("name", "")) and not DETAIL.search(text):
            return unavailable()
    else:
        if any(item.get("agentFuzzyMatch") for item in ranked) and (action or PRODUCT_QUERY.search(text)):
            return ask(ranked)
        if not BROWSE.search(text) and PRODUCT_QUERY.search(text) and _terms(text):
            # Broad synonym scores alone are not proof a specifically named
            # product exists. Keep real literal evidence, or ask about a typo.
            literal = [item for item in ranked if _terms(text) & _terms(_catalog_text(item))]
            if literal:
                return ReferenceResolution(literal)
            return unavailable()
        return ReferenceResolution(ranked)
    enriched = _enrich(selected, message)
    # Verify requested attributes against active variants so a missing combination (e.g. Black + Large) clarifies instead of picking wrong variant.
    active_variants = [v for v in (selected.get("variants") or []) if v.get("isActive", True)]
    attrs = extract_requested_attributes(message)
    if active_variants and attrs:
        matched_v = enriched.get("agentMatchedVariant")
        if not matched_v or not all(
            any(val in normalize_message_text(f"{matched_v.get('name', '')} {' '.join(str(x) for x in (matched_v.get('optionValues') or {}).values())}").split() for val in vals)
            for vals in attrs.values()
        ):
            options_text = ", ".join(str(v.get("name") or "Option") for v in active_variants[:6])
            return ReferenceResolution(
                [],
                focus_id=_id(selected),
                update_context=True,
                reply=(f"{selected.get('name', 'Is product')} mein yeh exact option combination available nahi lag raha. Available options: {options_text}." if roman else f"That exact option combination was not found on {selected.get('name', 'this product')}. Available options: {options_text}."),
            )
    # Maintain comparisons for ordinal follow-ups; explicit new product selections clear them.
    comparisons = list(context.comparison_item_ids) if ordinal or (focus and _id(focus) == _id(selected)) else []
    reply = None
    price_question = PRICE_PHRASE.search(text) or re.search(r"\b(?:price|qeemat|cost)\b", text)
    variant_unspecified = selected.get("variants") and (enriched.get("agentMatchedVariant") or {}).get("matchScore", 0) <= 1
    if not action and ((DETAIL.search(text) and not re.search(r"\b(?:warranty|return policy)\b", text))
                       or (price_question and variant_unspecified)):
        reply = _describe(selected, details=True) + ("\n\nOther details are not listed in the catalog; ask the business for confirmation." if not roman else "\n\nBaaki details business se confirm kar lein.")
    return ReferenceResolution([enriched], focus_id=_id(selected), comparison_ids=comparisons, update_context=True, reply=reply)
