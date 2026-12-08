"""Normalisation of track language tags to ISO 639-2/T codes.

Containers store languages in different forms: Matroska and MP4 use ISO 639-2
(bibliographic ``ger`` or terminologic ``deu``), some tools write ISO 639-1
(``de``) or BCP 47 tags (``de-AT``). FRAMEHALL stores one form, the
three-letter ISO 639-2/T code, so clients can match a user's preferred
language against every track. "Undetermined" and "no linguistic content" are
stored as no language.
"""

from __future__ import annotations

# ISO 639-2/B (bibliographic) codes that differ from ISO 639-2/T.
_BIBLIOGRAPHIC_TO_TERMINOLOGIC = {
    "alb": "sqi",
    "arm": "hye",
    "baq": "eus",
    "bur": "mya",
    "chi": "zho",
    "cze": "ces",
    "dut": "nld",
    "fre": "fra",
    "geo": "kat",
    "ger": "deu",
    "gre": "ell",
    "ice": "isl",
    "mac": "mkd",
    "mao": "mri",
    "may": "msa",
    "per": "fas",
    "rum": "ron",
    "slo": "slk",
    "tib": "bod",
    "wel": "cym",
}

# ISO 639-1 → ISO 639-2/T, plus withdrawn two-letter codes still seen in files.
_ISO639_1 = {
    "aa": "aar", "ab": "abk", "ae": "ave", "af": "afr", "ak": "aka", "am": "amh",
    "an": "arg", "ar": "ara", "as": "asm", "av": "ava", "ay": "aym", "az": "aze",
    "ba": "bak", "be": "bel", "bg": "bul", "bi": "bis", "bm": "bam", "bn": "ben",
    "bo": "bod", "br": "bre", "bs": "bos", "ca": "cat", "ce": "che", "ch": "cha",
    "co": "cos", "cr": "cre", "cs": "ces", "cu": "chu", "cv": "chv", "cy": "cym",
    "da": "dan", "de": "deu", "dv": "div", "dz": "dzo", "ee": "ewe", "el": "ell",
    "en": "eng", "eo": "epo", "es": "spa", "et": "est", "eu": "eus", "fa": "fas",
    "ff": "ful", "fi": "fin", "fj": "fij", "fo": "fao", "fr": "fra", "fy": "fry",
    "ga": "gle", "gd": "gla", "gl": "glg", "gn": "grn", "gu": "guj", "gv": "glv",
    "ha": "hau", "he": "heb", "hi": "hin", "ho": "hmo", "hr": "hrv", "ht": "hat",
    "hu": "hun", "hy": "hye", "hz": "her", "ia": "ina", "id": "ind", "ie": "ile",
    "ig": "ibo", "ii": "iii", "ik": "ipk", "io": "ido", "is": "isl", "it": "ita",
    "iu": "iku", "ja": "jpn", "jv": "jav", "ka": "kat", "kg": "kon", "ki": "kik",
    "kj": "kua", "kk": "kaz", "kl": "kal", "km": "khm", "kn": "kan", "ko": "kor",
    "kr": "kau", "ks": "kas", "ku": "kur", "kv": "kom", "kw": "cor", "ky": "kir",
    "la": "lat", "lb": "ltz", "lg": "lug", "li": "lim", "ln": "lin", "lo": "lao",
    "lt": "lit", "lu": "lub", "lv": "lav", "mg": "mlg", "mh": "mah", "mi": "mri",
    "mk": "mkd", "ml": "mal", "mn": "mon", "mr": "mar", "ms": "msa", "mt": "mlt",
    "my": "mya", "na": "nau", "nb": "nob", "nd": "nde", "ne": "nep", "ng": "ndo",
    "nl": "nld", "nn": "nno", "no": "nor", "nr": "nbl", "nv": "nav", "ny": "nya",
    "oc": "oci", "oj": "oji", "om": "orm", "or": "ori", "os": "oss", "pa": "pan",
    "pi": "pli", "pl": "pol", "ps": "pus", "pt": "por", "qu": "que", "rm": "roh",
    "rn": "run", "ro": "ron", "ru": "rus", "rw": "kin", "sa": "san", "sc": "srd",
    "sd": "snd", "se": "sme", "sg": "sag", "si": "sin", "sk": "slk", "sl": "slv",
    "sm": "smo", "sn": "sna", "so": "som", "sq": "sqi", "sr": "srp", "ss": "ssw",
    "st": "sot", "su": "sun", "sv": "swe", "sw": "swa", "ta": "tam", "te": "tel",
    "tg": "tgk", "th": "tha", "ti": "tir", "tk": "tuk", "tl": "tgl", "tn": "tsn",
    "to": "ton", "tr": "tur", "ts": "tso", "tt": "tat", "tw": "twi", "ty": "tah",
    "ug": "uig", "uk": "ukr", "ur": "urd", "uz": "uzb", "ve": "ven", "vi": "vie",
    "vo": "vol", "wa": "wln", "wo": "wol", "xh": "xho", "yi": "yid", "yo": "yor",
    "za": "zha", "zh": "zho", "zu": "zul",
    # withdrawn codes
    "iw": "heb", "in": "ind", "ji": "yid", "mo": "ron",
}  # fmt: skip

# Codes that say nothing about the spoken or written language.
_NO_LANGUAGE = frozenset({"und", "zxx", "mis"})

_WITHDRAWN = frozenset({"iw", "in", "ji", "mo"})
# ISO 639-2/T → current ISO 639-1 code.
_TO_ISO639_1 = {
    terminologic: two_letter
    for two_letter, terminologic in _ISO639_1.items()
    if two_letter not in _WITHDRAWN
}


def normalize_language(value: str | None) -> str | None:
    """ISO 639-2/T code for a language tag, or ``None`` when unknown.

    Accepts ISO 639-2/B and /T codes, ISO 639-1 codes and BCP 47 tags (the
    primary subtag is used). Three-letter codes that are not in the tables
    above (for example ISO 639-3 codes) are kept as given, in lower case.
    """
    if value is None:
        return None
    tag = value.strip().lower().replace("_", "-")
    primary = tag.split("-", 1)[0]
    if not primary.isascii() or not primary.isalpha():
        return None
    if len(primary) == 2:
        return _ISO639_1.get(primary)
    if len(primary) == 3:
        if primary in _NO_LANGUAGE:
            return None
        return _BIBLIOGRAPHIC_TO_TERMINOLOGIC.get(primary, primary)
    return None


def language_tag(value: str | None) -> str | None:
    """BCP 47 language tag for a language, as HLS and HTML expect it.

    Two letters where ISO 639-1 has a code (``deu`` → ``de``), otherwise the
    ISO 639-2/T code, which BCP 47 also accepts. ``None`` when unknown.
    """
    code = normalize_language(value)
    if code is None:
        return None
    return _TO_ISO639_1.get(code, code)
