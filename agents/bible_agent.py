"""Answer Bible questions from the New King James Version on Blue Letter Bible."""

import html
import re

import requests

_PAGE = "https://www.blueletterbible.org/{version}/{code}/{chapter}/{verse}"
_VERSIONS = (
    ("nkjv", "NKJV", "New King James Version"),
    ("niv", "NIV", "New International Version"),
    ("esv", "ESV", "English Standard Version"),
    ("kjv", "KJV", "King James Version"),
    ("nlt", "NLT", "New Living Translation"),
    ("nasb95", "NASB", "New American Standard Bible"),
    ("csb", "CSB", "Christian Standard Bible"),
    ("net", "NET", "New English Translation"),
    ("web", "WEB", "World English Bible"),
    ("asv", "ASV", "American Standard Version"),
    ("rsv", "RSV", "Revised Standard Version"),
    ("lsb", "LSB", "Legacy Standard Bible"),
    ("ylt", "YLT", "Young's Literal Translation"),
)
_FIND = "https://www.blueletterbible.org/search/search.cfm?Criteria={phrase}&t=NKJV"
_HEADERS = {"User-Agent": "Mozilla/5.0"}
_CODES = {
    "Genesis": "gen", "Exodus": "exo", "Leviticus": "lev", "Numbers": "num", "Deuteronomy": "deu",
    "Joshua": "jos", "Judges": "jdg", "Ruth": "rut", "1 Samuel": "1sa", "2 Samuel": "2sa",
    "1 Kings": "1ki", "2 Kings": "2ki", "1 Chronicles": "1ch", "2 Chronicles": "2ch", "Ezra": "ezr",
    "Nehemiah": "neh", "Esther": "est", "Job": "job", "Psalms": "psa", "Proverbs": "pro",
    "Ecclesiastes": "ecc", "Song of Solomon": "sng", "Isaiah": "isa", "Jeremiah": "jer",
    "Lamentations": "lam", "Ezekiel": "eze", "Daniel": "dan", "Hosea": "hos", "Joel": "jol",
    "Amos": "amo", "Obadiah": "oba", "Jonah": "jon", "Micah": "mic", "Nahum": "nam", "Habakkuk": "hab",
    "Zephaniah": "zep", "Haggai": "hag", "Zechariah": "zec", "Malachi": "mal", "Matthew": "mat",
    "Mark": "mar", "Luke": "luk", "John": "jhn", "Acts": "act", "Romans": "rom",
    "1 Corinthians": "1co", "2 Corinthians": "2co", "Galatians": "gal", "Ephesians": "eph",
    "Philippians": "php", "Colossians": "col", "1 Thessalonians": "1th", "2 Thessalonians": "2th",
    "1 Timothy": "1ti", "2 Timothy": "2ti", "Titus": "tit", "Philemon": "phm", "Hebrews": "heb",
    "James": "jas", "1 Peter": "1pe", "2 Peter": "2pe", "1 John": "1jo", "2 John": "2jo",
    "3 John": "3jo", "Jude": "jud", "Revelation": "rev",
}

_ALIASES = {
    "genesis": "Genesis", "gen": "Genesis", "gn": "Genesis",
    "exodus": "Exodus", "exod": "Exodus", "exo": "Exodus", "ex": "Exodus",
    "leviticus": "Leviticus", "lev": "Leviticus",
    "numbers": "Numbers", "num": "Numbers",
    "deuteronomy": "Deuteronomy", "deut": "Deuteronomy", "dt": "Deuteronomy",
    "joshua": "Joshua", "josh": "Joshua",
    "judges": "Judges", "judg": "Judges",
    "ruth": "Ruth",
    "1 samuel": "1 Samuel", "1samuel": "1 Samuel", "1 sam": "1 Samuel", "i samuel": "1 Samuel",
    "2 samuel": "2 Samuel", "2samuel": "2 Samuel", "2 sam": "2 Samuel", "ii samuel": "2 Samuel",
    "1 kings": "1 Kings", "1kings": "1 Kings", "i kings": "1 Kings",
    "2 kings": "2 Kings", "2kings": "2 Kings", "ii kings": "2 Kings",
    "1 chronicles": "1 Chronicles", "1chronicles": "1 Chronicles", "1 chr": "1 Chronicles",
    "2 chronicles": "2 Chronicles", "2chronicles": "2 Chronicles", "2 chr": "2 Chronicles",
    "ezra": "Ezra",
    "nehemiah": "Nehemiah", "neh": "Nehemiah",
    "esther": "Esther", "esth": "Esther",
    "job": "Job",
    "psalm": "Psalms", "psalms": "Psalms", "ps": "Psalms",
    "proverbs": "Proverbs", "prov": "Proverbs",
    "ecclesiastes": "Ecclesiastes", "eccl": "Ecclesiastes",
    "song of solomon": "Song of Solomon", "song of songs": "Song of Solomon", "canticles": "Song of Solomon",
    "isaiah": "Isaiah", "isa": "Isaiah",
    "jeremiah": "Jeremiah", "jer": "Jeremiah",
    "lamentations": "Lamentations", "lam": "Lamentations",
    "ezekiel": "Ezekiel", "ezek": "Ezekiel",
    "daniel": "Daniel", "dan": "Daniel",
    "hosea": "Hosea", "hos": "Hosea",
    "joel": "Joel",
    "amos": "Amos",
    "obadiah": "Obadiah", "obad": "Obadiah",
    "jonah": "Jonah",
    "micah": "Micah", "mic": "Micah",
    "nahum": "Nahum",
    "habakkuk": "Habakkuk", "hab": "Habakkuk",
    "zephaniah": "Zephaniah", "zeph": "Zephaniah",
    "haggai": "Haggai", "hag": "Haggai",
    "zechariah": "Zechariah", "zech": "Zechariah",
    "malachi": "Malachi", "mal": "Malachi",
    "matthew": "Matthew", "matt": "Matthew", "mt": "Matthew",
    "mark": "Mark", "mk": "Mark",
    "luke": "Luke", "lk": "Luke",
    "john": "John", "jn": "John",
    "acts": "Acts",
    "romans": "Romans", "rom": "Romans",
    "1 corinthians": "1 Corinthians", "1corinthians": "1 Corinthians", "1 cor": "1 Corinthians",
    "2 corinthians": "2 Corinthians", "2corinthians": "2 Corinthians", "2 cor": "2 Corinthians",
    "galatians": "Galatians", "gal": "Galatians",
    "ephesians": "Ephesians", "eph": "Ephesians",
    "philippians": "Philippians", "phil": "Philippians",
    "colossians": "Colossians", "col": "Colossians",
    "1 thessalonians": "1 Thessalonians", "1thessalonians": "1 Thessalonians", "1 thess": "1 Thessalonians",
    "2 thessalonians": "2 Thessalonians", "2thessalonians": "2 Thessalonians", "2 thess": "2 Thessalonians",
    "1 timothy": "1 Timothy", "1timothy": "1 Timothy", "1 tim": "1 Timothy",
    "2 timothy": "2 Timothy", "2timothy": "2 Timothy", "2 tim": "2 Timothy",
    "titus": "Titus",
    "philemon": "Philemon", "phlm": "Philemon",
    "hebrews": "Hebrews", "heb": "Hebrews",
    "james": "James", "jas": "James",
    "1 peter": "1 Peter", "1peter": "1 Peter", "i peter": "1 Peter",
    "2 peter": "2 Peter", "2peter": "2 Peter", "ii peter": "2 Peter",
    "1 john": "1 John", "1john": "1 John", "i john": "1 John",
    "2 john": "2 John", "2john": "2 John", "ii john": "2 John",
    "3 john": "3 John", "3john": "3 John", "iii john": "3 John",
    "jude": "Jude",
    "revelation": "Revelation", "revelations": "Revelation", "rev": "Revelation",
}

_NUMBER = {"first": "1", "second": "2", "third": "3", "i": "1", "ii": "2", "iii": "3"}
_BOOK_RE = "|".join(sorted((re.escape(name) for name in _ALIASES), key=len, reverse=True))
_REF = re.compile(
    rf"\b(?P<book>{_BOOK_RE})\b\s+(?:chapter\s+)?(?P<chapter>\d{{1,3}})"
    rf"(?:\s*(?::|verse)\s*(?P<start>\d{{1,3}})(?:\s*[-–]\s*(?P<end>\d{{1,3}}))?)?",
    re.IGNORECASE,
)
_QUOTE = re.compile(
    r"(?:which|what)\s+(?:book|scripture|script|verse|passage|chapter)\s+"
    r"(?:in the bible\s+)?(?:says?|said|has|contains|mentions?)"
    r"|where\s+(?:does|do|is)\s+(?:the\s+)?(?:bible|scripture|it)\s+say"
    r"|(?:bible|scripture)\s+(?:verse|passage)\s+(?:that\s+)?says?",
    re.IGNORECASE,
)


def _plain(text):
    text = (text or "").lower().replace("'", "")
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _normalize_question(text):
    cleaned = re.sub(r"\b(first|second|third)\b", lambda m: _NUMBER[m.group(1).lower()], text, flags=re.IGNORECASE)
    return re.sub(r"\b([123])\s*([A-Za-z])", r"\1 \2", cleaned)


def _version(code):
    wanted = (code or "nkjv").strip().lower()
    for item in _VERSIONS:
        if item[0] == wanted or item[1].lower() == wanted:
            return item
    return _VERSIONS[0]


def read_passage(name, chapter, start, end, version="nkjv"):
    """One passage from Blue Letter Bible in the requested version."""
    code, label, full = _version(version)
    if name not in _CODES or chapter < 1 or start < 1:
        return None
    end = min(end, start + 11)
    page = _PAGE.format(version=code, code=_CODES[name], chapter=chapter, verse=start)
    try:
        response = requests.get(page, headers=_HEADERS, timeout=15)
        response.raise_for_status()
    except requests.RequestException:
        return None
    chosen = [item for item in _chapter_verses(response.text) if start <= item[0] <= end]
    if not chosen:
        return None
    reference = f"{name} {chapter}:{start}" if start == end else f"{name} {chapter}:{start}-{end}"
    quote = " ".join(text for _number, text in chosen)
    return {
        "text": f"{reference} — {quote}",
        "card": {
            "reference": reference,
            "book": name,
            "chapter": chapter,
            "start": start,
            "end": end,
            "version": label,
            "version_name": full,
            "versions": [{"code": item[0], "label": item[1]} for item in _VERSIONS],
            "verses": [{"verse": number, "text": text} for number, text in chosen],
            "url": page,
            "host": page.replace("https://", ""),
        },
    }


def _passage(question, version="nkjv"):
    match = _REF.search(_normalize_question(question))
    if not match or not match.group("start"):
        return None
    name = _ALIASES[match.group("book").lower()]
    chapter = int(match.group("chapter"))
    start = int(match.group("start"))
    end = int(match.group("end") or start)
    if end < start:
        start, end = end, start
    found = read_passage(name, chapter, start, end, version)
    if found:
        return found
    return {"text": f"I couldn't open {name} {chapter}:{start} on Blue Letter Bible just now."}


def _quoted_words(question):
    quoted = re.findall(r"[\"“](.+?)[\"”]", question)
    if quoted:
        return _plain(quoted[0])
    tail = re.split(
        r"\b(?:says?|said|saying|reads?|goes)\b",
        question,
        maxsplit=1,
        flags=re.IGNORECASE,
    )
    if len(tail) < 2:
        return ""
    return _plain(tail[1])


def _chapter_verses(page):
    verses = []
    pattern = re.compile(
        r'class="hide-for-tablet">([^<]+)</a><span class="hide-for-tablet"> - </span>(.*?)</div>',
        re.S,
    )
    for reference, body in pattern.findall(page or ""):
        number = re.search(r"(\d+)\s*$", reference)
        text = re.sub(r"<[^>]+>", "", body)
        text = html.unescape(text)
        text = re.sub(r"\s*[GH]\d+", "", text)
        text = re.sub(r"\[fn\]", "", text)
        text = re.sub(r"\s+", " ", text).strip(" \"“”")
        if number and text:
            verses.append((int(number.group(1)), text))
    return verses


def _phrase(question):
    if not _QUOTE.search(question):
        return None
    words = _quoted_words(question)
    tokens = words.split()
    if len([word for word in tokens if len(word) > 2]) < 2:
        return "Quote a few words from the verse, and I will look for that passage."
    shown = " ".join(tokens[:12])
    link = _FIND.format(phrase=requests.utils.quote(shown))
    return {
        "text": f'New King James Version matches for "{shown}".',
        "card": {
            "reference": f'"{shown}"',
            "version": "NKJV",
            "version_name": "New King James Version",
            "versions": [{"code": item[0], "label": item[1]} for item in _VERSIONS],
            "verses": [],
            "search": shown,
            "url": link,
            "host": link.replace("https://", ""),
        },
    }


def bible_reply(message):
    text = (message or "").strip()
    if not text:
        return None
    passage = _passage(text)
    if passage:
        return passage
    return _phrase(text)
