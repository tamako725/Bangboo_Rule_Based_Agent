"""Conservative normalization for the two robot names used after ASR."""
from __future__ import annotations

import re

BANGBOO_FORMS = (
    "邦布", "帮布", "帮部", "帮步", "邦不", "邦部", "邦步", "棒布", "梆布", "浜部",
)
EES_FORMS = (
    "伊埃斯", "伊艾斯", "伊爱斯", "依艾斯", "依爱斯", "衣艾斯", "衣爱斯",
    "伊艾丝", "伊爱丝", "依艾丝", "一艾斯", "一爱斯", "一艾丝", "一爱丝",
    "一爱死", "一艾死", "一爱思", "一艾思", "一爱司", "一艾司",
)

# ES is a common SeACo/Paraformer spelling for the spoken name "伊埃斯".
# ASCII boundaries keep words such as YES, TEST and ESM from being rewritten,
# while still allowing the name to appear next to Chinese characters.
EES_ASCII_TOKEN = re.compile(r"(?<![A-Za-z0-9])E\s*[.·]?\s*S(?![A-Za-z0-9])", re.IGNORECASE)


def normalize_keywords(text: str) -> tuple[str, str]:
    """Return (normalized_text, keyword); avoid common-word/single-letter rules."""
    value = str(text or "").strip()
    if not value:
        return "", "none"

    keyword = "none"
    for form in BANGBOO_FORMS:
        if form in value:
            value = value.replace(form, "邦布")
            keyword = "邦布"

    # SenseVoice often emits 帮不 for 邦布, but 帮不帮 is an ordinary phrase.
    if "帮不" in value and "帮不帮" not in value:
        value = value.replace("帮不", "邦布")
        keyword = "邦布"

    for form in EES_FORMS:
        if form in value:
            value = value.replace(form, "伊埃斯")
            if keyword == "none":
                keyword = "伊埃斯"

    # Accept ES/E S at any position as an independent token/name. Do not match
    # it inside ordinary English words (for example YES or TEST).
    value, replacements = EES_ASCII_TOKEN.subn("伊埃斯", value)
    if replacements:
        keyword = "伊埃斯"
    return value, keyword
