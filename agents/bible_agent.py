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

_FAMILIES = {
    "peter": ["1 Peter", "2 Peter"],
    "kings": ["1 Kings", "2 Kings"],
    "samuel": ["1 Samuel", "2 Samuel"],
    "chronicles": ["1 Chronicles", "2 Chronicles"],
    "corinthians": ["1 Corinthians", "2 Corinthians"],
    "thessalonians": ["1 Thessalonians", "2 Thessalonians"],
    "timothy": ["1 Timothy", "2 Timothy"],
}
_NUMBER = {"first": "1", "second": "2", "third": "3", "i": "1", "ii": "2", "iii": "3"}
_BOOK_RE = "|".join(sorted((re.escape(name) for name in _ALIASES), key=len, reverse=True))
_REF = re.compile(
    rf"\b(?P<book>{_BOOK_RE})\b\s+(?:chapter\s+)?(?P<chapter>\d{{1,3}})"
    rf"(?:\s*(?::|;|verse)\s*(?P<start>\d{{1,3}})(?:\s*[-–]\s*(?P<end>\d{{1,3}}))?)?",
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


def _book_page(name, chapter, verse, version="nkjv"):
    code, _label, _full = _version(version)
    page = _PAGE.format(version=code, code=_CODES[name], chapter=chapter, verse=verse)
    try:
        response = requests.get(page, headers=_HEADERS, timeout=15)
        response.raise_for_status()
    except requests.RequestException:
        return page, ""
    return page, response.text


def _opened(name, chapter, version="nkjv"):
    """The chapter the site actually opened, and the verses on that page."""
    _url, text = _book_page(name, chapter, 1, version)
    title = re.search(r"<title>\s*([^<(]+)", text or "")
    loaded = re.search(r"(\d+)\s*$", (title.group(1) if title else "").strip())
    verses = _chapter_verses(text)
    return (int(loaded.group(1)) if loaded else 0), verses


def read_passage(name, chapter, start, end, version="nkjv"):
    """One passage from Blue Letter Bible in the requested version."""
    code, label, full = _version(version)
    if name not in _CODES or chapter < 1 or start < 1:
        return None
    end = min(end, start + 11)
    opened, verses = _opened(name, chapter, code)
    if opened != chapter:
        return None
    chosen = [item for item in verses if start <= item[0] <= end]
    if not chosen:
        return None
    page = _PAGE.format(version=code, code=_CODES[name], chapter=chapter, verse=start)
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


def _missing(name, chapter, start, version="nkjv"):
    opened, verses = _opened(name, chapter, version)
    if opened and opened < chapter:
        return f"{name} has only {opened} chapters."
    count = verses[-1][0] if verses else 0
    if count and start > count:
        return f"{name} {chapter} has only {count} verses."
    return f"I couldn't open {name} {chapter}:{start} on Blue Letter Bible just now."


def _choice_card(options, chapter, start, version="nkjv"):
    choices = []
    first = None
    for name in options:
        opened, verses = _opened(name, chapter, version)
        count = verses[-1][0] if verses else 0
        if opened and opened < chapter:
            choices.append({"book": name, "label": f"{name} has only {opened} chapters.", "ok": False})
            continue
        if count and start > count:
            choices.append({"book": name, "label": f"{name} {chapter} has only {count} verses.", "ok": False})
            continue
        label = f"{name} {chapter}:{start}"
        choices.append({"book": name, "label": label, "ok": True, "chapter": chapter, "start": start})
        if first is None:
            first = read_passage(name, chapter, start, start, version)
    if first is None:
        notes = " ".join(item["label"] for item in choices)
        return {"text": notes or "I couldn't open that passage."}
    first["card"]["choices"] = choices
    picked = next(item for item in choices if item["ok"])
    first["text"] = f'{picked["label"]} says "{first["card"]["verses"][0]["text"]}"'
    return first


def _passage(question, version="nkjv"):
    asked = _normalize_question(question)
    match = _REF.search(asked)
    if match and match.group("start"):
        name = _ALIASES[match.group("book").lower()]
        chapter = int(match.group("chapter"))
        start = int(match.group("start"))
        end = int(match.group("end") or start)
        if end < start:
            start, end = end, start
        found = read_passage(name, chapter, start, end, version)
        if found:
            return found
        return {"text": _missing(name, chapter, start)}
    family = re.search(
        r"\b(?P<book>peter|kings|samuel|chronicles|corinthians|thessalonians|timothy)\b"
        r"\s+(?:chapter\s+)?(?P<chapter>\d{1,3})(?:\s*(?::|verse)\s*(?P<start>\d{1,3}))?",
        asked,
        re.IGNORECASE,
    )
    if not family or not family.group("start"):
        return None
    return _choice_card(
        _FAMILIES[family.group("book").lower()],
        int(family.group("chapter")),
        int(family.group("start")),
        version,
    )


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


def _search_hits(phrase):
    """Verses whose wording contains the quoted phrase, from Blue Letter Bible."""
    session = requests.Session()
    session.headers.update(_HEADERS)
    try:
        opened = session.get(
            "https://www.blueletterbible.org/search/search.cfm",
            params={"Criteria": f'"{phrase}"', "t": "NKJV"},
            timeout=20,
        )
        opened.raise_for_status()
    except requests.RequestException:
        return []
    token = re.search(r'name="csrf-token"\s+content="([^"]+)"', opened.text)
    built = re.search(r"BLB\.Search\.surl = '([^']+)'", opened.text)
    if not token or not built:
        return []
    try:
        response = session.post(
            "https://www.blueletterbible.org/cfblb/remoteExtensions/search/mSearchTabs.cfc",
            params={"method": "getTabContent"},
            data={
                "searchTab": "primary",
                "sURL": built.group(1),
                "Page": "1",
                "bookNumFilter": "0",
                "csrfToken": token.group(1),
            },
            timeout=20,
        )
        response.raise_for_status()
    except requests.RequestException:
        return []
    page = html.unescape(response.text)
    page = re.sub(r"<char code='0a'/>", "\n", page)
    short = {code: name for name, code in _CODES.items()}
    wanted = _plain(phrase)
    hits = []
    seen = set()
    pattern = re.compile(
        r'href="/[a-z0-9]+/([a-z0-9]+)/(\d+)/(\d+)/[^"]*" class="hide-for-tablet">'
        r'.*?<span class="hide-for-tablet"> - </span>(.*?)</div>',
        re.S,
    )
    for code, chapter, verse, body in pattern.findall(page):
        name = short.get(code)
        text = re.sub(r"<[^>]+>", "", body)
        text = html.unescape(text)
        text = re.sub(r"\s*[GH]\d+", "", text)
        text = re.sub(r"\[fn\]", "", text)
        text = re.sub(r"\s+", " ", text).strip(" \"“”")
        key = (name, int(chapter), int(verse))
        if not name or not text or key in seen or wanted not in _plain(text):
            continue
        seen.add(key)
        hits.append((name, int(chapter), int(verse), text))
        if len(hits) == 5:
            break
    return hits


def _phrase(question):
    if not _QUOTE.search(question):
        return None
    words = _quoted_words(question)
    tokens = words.split()
    if len([word for word in tokens if len(word) > 2]) < 2:
        return {"text": "Quote a few words from the verse, and I will look for that passage."}
    shown = " ".join(tokens[:12])
    hits = _search_hits(shown)
    if not hits:
        return {"text": f'I couldn\'t find "{shown}" in the New King James Version.'}
    name, chapter, verse, text = hits[0]
    found = read_passage(name, chapter, verse, verse, "nkjv")
    if not found:
        found = {
            "text": f'{name} {chapter}:{verse} says "{text}"',
            "card": {
                "reference": f"{name} {chapter}:{verse}",
                "book": name,
                "chapter": chapter,
                "start": verse,
                "end": verse,
                "version": "NKJV",
                "version_name": "New King James Version",
                "versions": [{"code": item[0], "label": item[1]} for item in _VERSIONS],
                "verses": [{"verse": verse, "text": text}],
                "url": _PAGE.format(version="nkjv", code=_CODES[name], chapter=chapter, verse=verse),
                "host": "",
            },
        }
    says = f'{name} {chapter}:{verse} says "{text}"'
    others = [f"{item[0]} {item[1]}:{item[2]}" for item in hits[1:]]
    also = ""
    if others:
        also = f'The words "{shown}" are also written in {", ".join(others)}.'
    found["text"] = says if not also else f"{says}\n{also}"
    if found.get("card") is not None:
        found["card"]["also"] = also
        if not found["card"].get("host"):
            found["card"]["host"] = (found["card"].get("url") or "").replace("https://www.", "").replace("https://", "")
    return found


_OSIS = {
    "Genesis": "Gen", "Exodus": "Exod", "Leviticus": "Lev", "Numbers": "Num", "Deuteronomy": "Deut",
    "Joshua": "Josh", "Judges": "Judg", "Ruth": "Ruth", "1 Samuel": "1Sam", "2 Samuel": "2Sam",
    "1 Kings": "1Kgs", "2 Kings": "2Kgs", "1 Chronicles": "1Chr", "2 Chronicles": "2Chr", "Ezra": "Ezra",
    "Nehemiah": "Neh", "Esther": "Esth", "Job": "Job", "Psalms": "Ps", "Proverbs": "Prov",
    "Ecclesiastes": "Eccl", "Song of Solomon": "Song", "Isaiah": "Isa", "Jeremiah": "Jer",
    "Lamentations": "Lam", "Ezekiel": "Ezek", "Daniel": "Dan", "Hosea": "Hos", "Joel": "Joel",
    "Amos": "Amos", "Obadiah": "Obad", "Jonah": "Jonah", "Micah": "Mic", "Nahum": "Nah",
    "Habakkuk": "Hab", "Zephaniah": "Zeph", "Haggai": "Hag", "Zechariah": "Zech", "Malachi": "Mal",
    "Matthew": "Matt", "Mark": "Mark", "Luke": "Luke", "John": "John", "Acts": "Acts", "Romans": "Rom",
    "1 Corinthians": "1Cor", "2 Corinthians": "2Cor", "Galatians": "Gal", "Ephesians": "Eph",
    "Philippians": "Phil", "Colossians": "Col", "1 Thessalonians": "1Thess", "2 Thessalonians": "2Thess",
    "1 Timothy": "1Tim", "2 Timothy": "2Tim", "Titus": "Titus", "Philemon": "Phlm", "Hebrews": "Heb",
    "James": "Jas", "1 Peter": "1Pet", "2 Peter": "2Pet", "1 John": "1John", "2 John": "2John",
    "3 John": "3John", "Jude": "Jude", "Revelation": "Rev",
}

_OVERVIEW_QUERY = """
query ChapterOverview($translation: String!, $chapterOsis: String!) {
  bible(translation: $translation) {
    chapterOverview(chapterOsis: $chapterOsis) { content }
  }
}
"""


def gateway_overview(name, chapter, start, end):
    """Bible Gateway's chapter overview for this passage. Loaded only on request."""
    osis = _OSIS.get(name)
    if not osis or chapter < 1:
        return None
    try:
        response = requests.post(
            "https://www.biblegateway.com/graphql/",
            json={
                "query": _OVERVIEW_QUERY,
                "variables": {"translation": "AMPC", "chapterOsis": f"{osis}.{chapter}"},
            },
            headers={**_HEADERS, "Accept": "application/json", "Content-Type": "application/json"},
            timeout=15,
        )
        response.raise_for_status()
        content = (
            ((response.json().get("data") or {}).get("bible") or {}).get("chapterOverview") or {}
        ).get("content") or ""
    except (requests.RequestException, ValueError):
        return None
    content = re.sub(r"<sup[^>]*>.*?</sup>", "", content, flags=re.S)
    parts = re.findall(r"<p[^>]*>(.*?)</p>", content, re.S) or [content]
    verses = []
    for part in parts:
        text = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", part))).strip()
        if text:
            verses.append(text)
    if not verses:
        return None
    reference = f"{name} {chapter}"
    return {
        "reference": reference,
        "verses": verses,
        "version": "AMPC",
        "url": f"https://www.biblegateway.com/passage/?search={requests.utils.quote(reference)}&version=AMPC",
    }


def _brief(found):
    verses = ((found.get("card") or {}).get("verses") or [])
    if not verses:
        return found
    words = verses[0].get("text") or ""
    found["text"] = (
        f'{found.get("text") or ""}\n\n'
        f"Briefly, the verse says: {words}"
    ).strip()
    return found


def _translations(question):
    match = _REF.search(_normalize_question(question))
    if not match or not match.group("start"):
        return None
    name = _ALIASES[match.group("book").lower()]
    chapter = int(match.group("chapter"))
    start = int(match.group("start"))
    lines = [f"{name} {chapter}:{start} in several translations:"]
    for code in ("nkjv", "niv", "esv", "kjv"):
        found = read_passage(name, chapter, start, start, code)
        verses = ((found or {}).get("card") or {}).get("verses") or []
        if verses:
            lines.append(f"{code.upper()}: {verses[0].get('text')}")
    if len(lines) < 2:
        return None
    return {"text": "\n".join(lines), "card": (read_passage(name, chapter, start, start, "nkjv") or {}).get("card")}


def bible_reply(message):
    text = (message or "").strip()
    if not text:
        return None
    if re.search(r"\btranslations?\b", text, re.I):
        several = _translations(text)
        if several:
            return several
    if re.search(r"\bgood samaritan\b", text, re.I):
        found = read_passage("Luke", 10, 30, 37, "nkjv")
        if found:
            found["text"] = (
                "The parable of the Good Samaritan is Luke 10:30–37. "
                "A man is left wounded on the road. A priest and a Levite pass by. "
                "A Samaritan stops, cares for him, and pays for his care.\n\n"
                + (found.get("text") or "")
            )
            return found
    if re.search(r"\bpsalm\s+23\b", text, re.I) and re.search(r"\b(summar|main idea|about)\b", text, re.I):
        found = read_passage("Psalms", 23, 1, 6, "nkjv")
        if found:
            found["text"] = (
                "Psalm 23 is a psalm of trust. The writer calls the Lord his shepherd: "
                "he is given rest, led on right paths, and kept through the valley, "
                "and he expects goodness and mercy to follow him.\n\n"
                + (found.get("text") or "")
            )
            return found
    passage = _passage(text)
    if passage:
        if re.search(r"\b(explain|briefly|mean)\b", text, re.I):
            return _brief(passage)
        return passage
    return _phrase(text)
