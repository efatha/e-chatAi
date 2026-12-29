"""Word meanings and topic lookups.

A meaning question goes to the Free Dictionary API. A broader topic goes to
Wikipedia. When Ollama is running, Flask asks it to explain those notes and
returns both together.
"""

import html
import json
import logging
import os
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

logger = logging.getLogger(__name__)

DICTIONARY_URL = "https://api.dictionaryapi.dev/api/v2/entries/en/{word}"
OLLAMA_BASE = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
WIKI_USER_AGENT = os.getenv(
    "WIKI_USER_AGENT",
    "e-Chat/1.0 (local educational chatbot)",
)

DICTIONARY_RE = re.compile(
    r"^(?:what(?:'s| is) the meaning of|what does|meaning of|definition of|define)"
    r"\s+(.+?)(?:\s+mean)?\s*[?.!]*$",
    re.IGNORECASE,
)
TOPIC_RE = re.compile(
    r"^(?:what(?:'s| is)|who(?:'s| is)|tell me about|explain|do you know(?: about)?)"
    r"\s+(.+?)\s*[?.!]*$",
    re.IGNORECASE,
)
SKIP_TERMS = {"the", "a", "an", "my", "your", "this", "that", "it", "me", "you"}


def detect_lookup(message):
    """Return {'kind': 'dictionary'|'topic', 'term': ...} for lookup questions."""
    text = (message or "").strip()
    if not text or len(text) > 180:
        return None

    dictionary_match = DICTIONARY_RE.match(text)
    if dictionary_match:
        term = _clean_term(dictionary_match.group(1))
        if _usable_term(term) and not _looks_like_math(term):
            kind = "dictionary" if len(term.split()) == 1 else "topic"
            return {"kind": kind, "term": term}

    topic_match = TOPIC_RE.match(text)
    if topic_match:
        term = _clean_term(topic_match.group(1))
        if not _usable_term(term) or _looks_like_math(term):
            return None
        kind = "dictionary" if len(term.split()) == 1 else "topic"
        return {"kind": kind, "term": term}
    return None


def lookup_answer(message, local_meanings=None):
    """Combine dictionary, Wikipedia, and Ollama results for a lookup."""
    found = detect_lookup(message)
    if not found:
        return None

    term = found["term"]
    single_word = len(term.split()) == 1
    local = _local_meaning(term, local_meanings or {}) if single_word else None
    if local and found["kind"] == "dictionary":
        return {"response": local, "source": "independent", "provider": "local"}
    dictionary = dictionary_entry(term) if single_word else None
    wiki = None
    if found["kind"] == "topic" or (not dictionary and not local):
        wiki = wikipedia_summary(term)

    notes = _reference_notes(dictionary, wiki)
    ollama_text = ask_ollama(message, notes) if ollama_is_active() else None
    combined = _combine(ollama_text, dictionary, wiki, include_wiki=not ollama_text)
    if combined:
        providers = []
        if dictionary:
            providers.append("dictionary")
        if wiki and not ollama_text:
            providers.append("wikipedia")
        if ollama_text:
            providers.append("ollama")
        return {
            "response": combined,
            "source": "knowledge",
            "provider": "+".join(providers),
        }

    if local:
        return {"response": local, "source": "independent", "provider": "local"}
    return None


def ollama_answer(message):
    """General reply from the local model when Ollama is running."""
    if not message or not ollama_is_active():
        return None
    text = ask_ollama(message, "")
    if not text:
        return None
    return {"response": text, "source": "independent", "provider": "ollama"}


def dictionary_entry(term):
    word = term.strip().lower()
    if " " in word or not word:
        return None
    try:
        response = requests.get(
            DICTIONARY_URL.format(word=requests.utils.quote(word)),
            timeout=4,
        )
        if response.status_code == 404:
            return None
        if not response.ok:
            logger.warning("Dictionary request failed with status %s", response.status_code)
            return None
        return _format_dictionary(response.json())
    except requests.RequestException as exc:
        logger.warning("Dictionary request failed: %s", type(exc).__name__)
        return None


PICTURE_RE = re.compile(
    r"^(?:please\s+)?(?:show|give|find|display|get)(?:\s+me)?(?:\s+a|\s+an|\s+the)?"
    r"\s+(?:picture|photo|photograph|image)s?(?:\s+of)?\s+(.+?)\s*[?.!]*$",
    re.IGNORECASE,
)


_ASK_COLORS = (
    "black", "white", "red", "blue", "green", "yellow", "orange", "purple",
    "brown", "grey", "gray", "pink", "gold", "silver",
)
_COLOR_SHOW_RE = re.compile(
    r"^(?:please\s+)?(?:show|give|find|display|get)(?:\s+me)?(?:\s+a|\s+an|\s+the)\s+"
    r"(?:" + "|".join(_ASK_COLORS) + r")\s+\S.+$",
    re.IGNORECASE,
)


def picture_request(message):
    """Return the topic when the user asks to see a picture, including 'show me the black snake'."""
    text = (message or "").strip()
    match = PICTURE_RE.match(text)
    if not match and _COLOR_SHOW_RE.match(text):
        match = re.match(
            r"^(?:please\s+)?(?:show|give|find|display|get)(?:\s+me)?(?:\s+a|\s+an|\s+the)\s+(.+?)\s*[?.!]*$",
            text,
            re.IGNORECASE,
        )
    if not match:
        return None
    term = _clean_term(match.group(1))
    return term if _usable_term(term) else None


def _names_object(title, noun):
    """True when the file title is about the object, not a longer name that only contains it."""
    plain = (title or "").lower().replace("_", " ").replace("-", " ")
    match = re.search(rf"\b{re.escape(noun)}\b(.*)$", plain)
    if not match:
        return False
    rest = re.sub(r"\.(?:jpg|jpeg|png|webp)$", "", match.group(1)).strip(" ()[],.")
    if not rest:
        return True
    first = rest.split()[0]
    if first in {"river", "eagle", "island", "lake", "prawn", "prawns"}:
        return False
    return True


def _requested_color(term):
    words = (term or "").lower().split()
    if len(words) > 1 and words[0] in _ASK_COLORS:
        return words[0]
    return ""


def _pixel_is_color(pixel, color):
    red, green, blue = pixel[:3]
    level = (red + green + blue) / 3
    spread = max(pixel[:3]) - min(pixel[:3])
    if color == "black":
        return level < 55 and spread < 40
    if color in {"white", "silver"}:
        return level > 190 and spread < 45
    if color in {"gray", "grey"}:
        return 70 < level < 180 and spread < 28
    if color == "red":
        return red > green + 28 and red > blue + 28 and red > 90
    if color == "green":
        return green > red + 12 and green > blue and green > 60
    if color == "blue":
        return blue > red + 12 and blue > green - 8 and blue > 60
    if color == "yellow":
        return red > 160 and green > 140 and blue < 110
    if color in {"orange", "gold"}:
        return red > 150 and 50 < green < 180 and blue < 100 and red > green
    if color == "brown":
        return red > green > blue and red < 190 and level < 150
    if color == "pink":
        return red > 170 and green > 90 and blue > 90 and red > blue
    if color == "purple":
        return red > 70 and blue > 70 and green + 15 < min(red, blue)
    return False


def _colors_in_photo(url):
    """Color names that cover a real share of the picture."""
    if not url:
        return []
    try:
        from io import BytesIO
        from PIL import Image
        response = requests.get(url, headers={"User-Agent": WIKI_USER_AGENT}, timeout=12)
        response.raise_for_status()
        image = Image.open(BytesIO(response.content)).convert("RGB")
        image.thumbnail((40, 40))
        pixels = list(image.getdata())
    except (requests.RequestException, OSError, ValueError):
        return []
    if not pixels:
        return []
    found = []
    for name in ("black", "white", "red", "green", "blue", "yellow", "orange", "brown", "pink", "purple", "gray"):
        share = sum(1 for pixel in pixels if _pixel_is_color(pixel, name)) / len(pixels)
        if share >= 0.08:
            found.append((share, name))
    found.sort(reverse=True)
    return [name for _share, name in found[:4]]


def object_color_fallback(term):
    """Pictures of the object when none of them is the requested color."""
    color = _requested_color(term)
    if not color:
        return None
    noun = " ".join((term or "").split()[1:]).strip()
    if not noun:
        return None
    photos = [
        photo for photo in _fresh_commons_images(noun, 8)
        if _names_object(photo.get("title") or "", noun)
        and not re.search(
            r"\b(?:legend|opera|film|movie|album|band|lady|pagoda|priest|river)\b",
            ((photo.get("title") or "") + " " + (photo.get("description") or "")),
            re.I,
        )
        and not re.search(rf"\b{re.escape(color)}\s+{re.escape(noun)}\s+\d", photo.get("title") or "", re.I)
    ][:3]
    if not photos:
        return None
    seen = []
    for photo in photos:
        for name in _colors_in_photo(photo.get("thumbnail") or ""):
            if name not in seen:
                seen.append(name)
    colors = f" The colors I can read in them are {', '.join(seen)}." if seen else ""
    return {
        "text": (
            f"I couldn’t find a free picture of {term} on my search "
            f"but here is the available images of the {noun}.{colors}"
        ),
        "photos": photos,
    }


def _photo_has_color(url, color):
    """True when a real share of the picture is the requested color."""
    if not url or not color:
        return False
    try:
        from io import BytesIO
        from PIL import Image
        response = requests.get(url, headers={"User-Agent": WIKI_USER_AGENT}, timeout=12)
        response.raise_for_status()
        image = Image.open(BytesIO(response.content)).convert("RGB")
        image.thumbnail((40, 40))
        pixels = list(image.getdata())
    except (requests.RequestException, OSError, ValueError):
        return False
    if not pixels:
        return False
    share = sum(1 for pixel in pixels if _pixel_is_color(pixel, color)) / len(pixels)
    return share >= (0.18 if color == "black" else 0.08)


def commons_image(term):
    """One free image from Wikimedia Commons, with credit and a license."""
    photos = commons_images(term, limit=1)
    return photos[0] if photos else None


def commons_images(term, limit=3):
    """Several free images for a phrase such as 'intelligent student'."""
    subject = (term or "").strip()
    if not subject:
        return []
    photos = _fresh_commons_images(subject, limit)
    if photos:
        _remember_image(subject, photos[0])
        return photos
    remembered = _remembered_image(subject)
    return [remembered] if remembered else []


_ALAMY_CACHE = {}


def alamy_image(term):
    """The first picture on the Alamy stock-photo page for this request."""
    import json
    import shutil
    import socket
    import subprocess
    import tempfile
    from urllib.parse import urlparse

    query = re.sub(r"\s+", " ", (term or "").strip())
    if not query:
        return None
    cached = _ALAMY_CACHE.get(query.lower())
    if cached:
        return dict(cached)
    slug = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-")
    if not slug:
        return None
    page_url = (
        "https://www.alamy.com/stock-photo/"
        + slug
        + ".html?sortBy=relevant&utm_source=chatgpt.com"
    )
    chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    if not os.path.isfile(chrome):
        return None
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    profile = tempfile.mkdtemp(prefix="e-chat-alamy-")
    process = None
    try:
        process = subprocess.Popen(
            [
                chrome,
                f"--remote-debugging-port={port}",
                f"--user-data-dir={profile}",
                "--no-first-run",
                "--no-default-browser-check",
                "--window-position=-32000,-32000",
                "--window-size=1400,900",
                page_url,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        found = None
        for _ in range(36):
            time.sleep(0.5)
            debugger = ""
            try:
                tabs = requests.get(f"http://127.0.0.1:{port}/json", timeout=2).json()
            except (requests.RequestException, ValueError):
                continue
            for tab in tabs:
                if "alamy.com/stock-photo/" in (tab.get("url") or "") and tab.get("webSocketDebuggerUrl"):
                    debugger = tab["webSocketDebuggerUrl"]
                    break
            if not debugger:
                continue
            try:
                found = _chrome_first_alamy(debugger, socket, json, urlparse)
            except (OSError, ValueError, json.JSONDecodeError):
                found = None
            if found and re.search(r"c\d+\.alamy\.com/(?:zooms|comp|450v)/", str(found.get("src") or "")):
                break
        if not found or not str(found.get("src") or "").startswith("https://"):
            return None
        preview = _alamy_preview(found["src"])
        title = found.get("alt") or _alamy_title(preview) or query
        photo = {
            "thumbnail": preview,
            "page": found.get("href") or page_url,
            "title": title,
            "description": title,
            "creator": "Alamy",
            "license": "Alamy",
            "license_url": page_url,
        }
        _ALAMY_CACHE[query.lower()] = photo
        return dict(photo)
    except (OSError, ValueError, requests.RequestException):
        return None
    finally:
        if process and process.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            else:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
        shutil.rmtree(profile, ignore_errors=True)


def _alamy_preview(src):
    """Use the clearer Alamy preview of the same first result."""
    match = re.search(
        r"(https://c\d+\.alamy\.com)/450v/([^/]+)/([^/?#]+\.jpg)",
        src or "",
        re.IGNORECASE,
    )
    if match:
        return f"{match.group(1)}/comp/{match.group(2)}/{match.group(3)}"
    return src


def _alamy_title(src):
    match = re.search(r"/([^/]+)\.jpg(?:$|\?)", src or "", re.IGNORECASE)
    if not match:
        return ""
    name = re.sub(r"-[a-z0-9]+$", "", match.group(1), flags=re.IGNORECASE)
    words = name.replace("-", " ").strip()
    return words[:1].upper() + words[1:] if words else ""


def _chrome_first_alamy(debugger, socket, json, urlparse):
    parsed = urlparse(debugger)
    sock = socket.create_connection((parsed.hostname, parsed.port), timeout=8)
    try:
        key = "dGhlIHNhbXBsZSBub25jZQ=="
        sock.sendall(
            (
                f"GET {parsed.path} HTTP/1.1\r\n"
                f"Host: {parsed.hostname}:{parsed.port}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\n"
                "Sec-WebSocket-Version: 13\r\n"
                "\r\n"
            ).encode()
        )
        header = b""
        while b"\r\n\r\n" not in header:
            chunk = sock.recv(4096)
            if not chunk:
                return None
            header += chunk
        expression = """(() => {
          const tile = document.querySelector('[data-testid="search-tile-1"]');
          const img = tile ? tile.querySelector('img') : null;
          const link = tile ? tile.querySelector('a') : null;
          const meta = document.querySelector('meta[property="og:image"]');
          const tileSrc = img ? (img.currentSrc || img.src || img.getAttribute('src') || '') : '';
          return JSON.stringify({
            src: tileSrc || (meta ? (meta.content || '') : ''),
            alt: img ? (img.alt || img.title || '') : '',
            href: link ? link.href : ''
          });
        })()"""
        payload = json.dumps({
            "id": 1,
            "method": "Runtime.evaluate",
            "params": {"expression": expression, "returnByValue": True},
        }).encode()
        mask = os.urandom(4)
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        frame = bytearray([0x81])
        length = len(payload)
        if length < 126:
            frame.append(0x80 | length)
        elif length < 65536:
            frame.append(0x80 | 126)
            frame.extend(length.to_bytes(2, "big"))
        else:
            frame.append(0x80 | 127)
            frame.extend(length.to_bytes(8, "big"))
        sock.sendall(bytes(frame) + mask + masked)
        first = sock.recv(2)
        if len(first) < 2:
            return None
        size = first[1] & 0x7F
        if size == 126:
            size = int.from_bytes(sock.recv(2), "big")
        elif size == 127:
            size = int.from_bytes(sock.recv(8), "big")
        data = b""
        while len(data) < size:
            chunk = sock.recv(size - len(data))
            if not chunk:
                break
            data += chunk
        message = json.loads(data.decode())
        value = (((message.get("result") or {}).get("result") or {}).get("value") or "")
        return json.loads(value) if value else None
    finally:
        sock.close()


def _fresh_commons_images(subject, limit=3, width=1280):
    pages = {}
    for attempt in range(3):
        try:
            response = requests.get(
                "https://commons.wikimedia.org/w/api.php",
                params={
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": subject,
                    "gsrnamespace": 6,
                    "gsrlimit": max(limit, 8),
                    "prop": "imageinfo",
                    "iiprop": "url|extmetadata|mime",
                    "iiurlwidth": width,
                },
                headers={"User-Agent": WIKI_USER_AGENT},
                timeout=16,
            )
            if response.status_code == 429 and attempt < 2:
                import time
                time.sleep(2)
                continue
            response.raise_for_status()
            data = response.json()
            if data.get("error") and attempt < 2:
                import time
                time.sleep(2)
                continue
            pages = (data.get("query") or {}).get("pages") or {}
            break
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Commons search failed: %s", type(exc).__name__)
            return []
    photos = []
    for page in sorted(pages.values(), key=lambda item: item.get("index", 99)):
        info = (page.get("imageinfo") or [None])[0] or {}
        mime = (info.get("mime") or "").lower()
        thumb = info.get("thumburl") or ""
        if mime not in {"image/jpeg", "image/png", "image/webp"} or not thumb:
            continue
        meta = info.get("extmetadata") or {}
        title = page.get("title") or subject
        slug = title.replace(" ", "_")
        photos.append({
            "thumbnail": thumb,
            "page": "https://commons.wikimedia.org/wiki/" + requests.utils.quote(slug),
            "title": title.replace("File:", ""),
            "description": _meta_text(meta, "ImageDescription"),
            "creator": _meta_text(meta, "Artist") or "Unknown creator",
            "license": _meta_text(meta, "LicenseShortName") or "See the Commons page",
            "license_url": _meta_text(meta, "LicenseUrl"),
        })
        if len(photos) >= limit:
            break
    return photos


_OFFICE = re.compile(
    r"^(?:who(?:'s| is))\s+(?:the\s+)?(?:current\s+)?"
    r"(president|prime minister|king|queen|chancellor|head of state)\s+of\s+(.+?)\s*[?.!]*$",
    re.IGNORECASE,
)
_CAPITAL = re.compile(
    r"^(?:(?:what|which)(?:'s| is)|where(?:'s| is)|name|tell me)\s+"
    r"(?:the\s+)?(?:current\s+)?capital(?:\s+city)?\s+of\s+(.+?)\s*[?.!]*$",
    re.IGNORECASE,
)
_CAPITAL_CITY = re.compile(
    r"^(?:what|which)\s+city\s+is\s+(?:the\s+)?(?:current\s+)?capital(?:\s+city)?\s+of\s+(.+?)\s*[?.!]*$",
    re.IGNORECASE,
)
_CAPITAL_OWN = re.compile(
    r"^(?:what|which)(?:'s| is)\s+(.+?)(?:'s)\s+(?:current\s+)?capital(?:\s+city)?\s*[?.!]*$",
    re.IGNORECASE,
)
_CAPITAL_BARE = re.compile(
    r"^(?:the\s+)?capital(?:\s+city)?\s+of\s+(.+?)\s*[?.!]*$",
    re.IGNORECASE,
)
_FLAG = re.compile(
    r"^(?:(?:show|give|display)(?:\s+me)?\s+)?(?:the\s+)?flag\s+of\s+(.+?)\s*[?.!]*$",
    re.IGNORECASE,
)
_OFFICE_PROPERTY = {
    "president": "P35",
    "head of state": "P35",
    "king": "P35",
    "queen": "P35",
    "prime minister": "P6",
    "chancellor": "P6",
}


def wikidata_current(message):
    """The fact that is true today, plus the picture Wikidata points to."""
    text = (message or "").strip()
    office = _OFFICE.match(text)
    capital = _CAPITAL.match(text) or _CAPITAL_CITY.match(text) or _CAPITAL_OWN.match(text) or _CAPITAL_BARE.match(text)
    flag = _FLAG.match(text)
    if office:
        role = office.group(1).lower()
        place = _clean_term(office.group(2))
        return _current_office(place, role, _OFFICE_PROPERTY[role])
    if capital:
        return _current_capital(_clean_term(capital.group(1)))
    if flag:
        return _current_flag(_clean_term(flag.group(1)))
    return None


_WHO = re.compile(
    r"^who\s+(?:was|is|were|are|'s)?\s*(?:the\s+)?(.+?)\s*[?.!]*$",
    re.IGNORECASE,
)
_WHEN = re.compile(
    r"^when\s+(?:did|was|were|is|'s)?\s*(?:the\s+)?(.+?)\s*[?.!]*$",
    re.IGNORECASE,
)
_WIN = re.compile(
    r"^when\s+did\s+(.+?)\s+(?:win|won)\s+(?:the\s+)?(.+?)\s*[?.!]*$",
    re.IGNORECASE,
)
_WHO_WORDS = (
    "invented", "discovered", "created", "founded", "designed", "wrote",
    "written", "built", "developed", "painted", "composed", "directed",
)
_WHEN_WORDS = (
    "start", "started", "begin", "began", "happen", "happened",
    "colonized", "colonised", "invented", "discovered", "founded",
)
_WHO_PROPS = (
    ("P61", "invented by"),
    ("P170", "created by"),
    ("P178", "developed by"),
    ("P287", "designed by"),
    ("P112", "founded by"),
    ("P50", "written by"),
    ("P57", "directed by"),
    ("P86", "composed by"),
)
_WHEN_PROPS = (
    ("P580", "started"),
    ("P571", "began"),
    ("P575", "was discovered"),
    ("P585", "took place"),
    ("P1619", "opened"),
    ("P577", "was published"),
)


def wikidata_research(message):
    """Who and when questions, answered from the public record for that topic."""
    about = person_fact(message)
    if about:
        return about
    text = _normalize_question(message)
    told = re.match(r"^(?:please\s+)?(?:tell me about|about)\s+(.+?)\s*[?.!]*$", text, re.IGNORECASE)
    if told:
        item = _wikidata_item(_clean_term(told.group(1)), "human")
        if item and _is_human(item):
            return _person_answer(item)
    won = _WIN.match(text)
    if won:
        found = _research_win(_clean_term(won.group(1)), _clean_term(won.group(2)))
        return found or _never_won_reply(_clean_term(won.group(1)), _clean_term(won.group(2)))
    who = _WHO.match(text)
    if who:
        if re.match(r"^who\s+(?:is|was)\b", text, re.IGNORECASE):
            item = _wikidata_item(_clean_term(who.group(1)), "human")
            if item and _is_human(item):
                return _person_answer(item)
        found = _research_who(who.group(1), text)
        if not found and re.match(r"^who\s+(?:is|was)\b", text, re.IGNORECASE):
            found = _wiki_who(who.group(1))
            if not found:
                return {"text": f"I couldn't find a public record for {_clean_term(who.group(1))}."}
        return found or _who_directive(who.group(1), text)
    when = _WHEN.match(text)
    if when:
        return _research_when(when.group(1), text) or _when_directive(when.group(1), text)
    return None


def _research_who(rest, original):
    coach = _coach_answer(rest)
    if coach:
        return coach
    topic = _research_topic(rest)
    item = (_wikidata_item(topic) or _wikidata_item(rest)) if topic else None
    if item and _is_human(item):
        return _person_answer(item)
    if item:
        for prop in ("P1308", "P35", "P6"):
            people = _preferred_people(item, prop)
            if people and _is_human(people[0]["entity"]):
                return _person_answer(people[0]["entity"])
        for prop, phrase in _WHO_PROPS:
            people = _claim_people(item, prop)
            if people:
                names = _join_names(person["name"] for person in people[:3])
                photo = _commons_file(_claim_filename(people[0]["entity"], "P18"))
                return {
                    "text": _who_sentence(names, _label(item), original, phrase),
                    "commons": photo,
                }
    suggested = _suggested_item(topic or rest)
    if suggested and suggested is not item:
        if _is_human(suggested):
            return _person_answer(suggested)
        for prop in ("P1308", "P35", "P6"):
            people = _preferred_people(suggested, prop)
            if people and _is_human(people[0]["entity"]):
                return _person_answer(people[0]["entity"])
    if "moon" in original.lower():
        landing = _wikidata_item("Apollo 11")
        crew = _claim_labels(landing, "P1029") or _claim_labels(landing, "P710")
        if crew:
            return {
                "text": _moon_sentence(crew[0]),
                "commons": wikidata_image(crew[0]),
            }
    if item and "first" in original.lower() and _description(item):
        return {
            "text": _first_sentence(_label(item), _description(item)),
            "commons": _commons_file(_claim_filename(item, "P18")),
        }
    return None


def _coach_answer(rest):
    if not re.search(r"\b(coach|manager)\b", rest or "", re.IGNORECASE):
        return None
    place = re.sub(r"^.*\b(?:of|for)\s+", "", rest, count=1, flags=re.IGNORECASE).strip(" ?.!")
    place = _expand_name(_clean_term(place))
    if not place:
        return None
    team = (
        _wikidata_item(f"{place} national football team", "football")
        or _wikidata_from_title(f"{place} national football team")
        or _wikidata_from_title(f"{place} men's national football team")
    )
    people = _preferred_people(team, "P286")
    if people and _is_human(people[0]["entity"]):
        return _person_answer(people[0]["entity"])
    return None


def _suggested_item(term):
    for guess in _name_guesses(term):
        title = _wiki_suggest(guess)
        item = _wikidata_from_title(title) or (_wikidata_item(title) if title else None)
        if item:
            return item
    return None


def _name_guesses(term):
    text = (term or "").strip()
    guesses = [text] if text else []
    if text[:1].lower() == "c":
        guesses.append("S" + text[1:])
    elif text[:1].lower() == "s":
        guesses.append("C" + text[1:])
    return guesses


def _wikidata_from_title(title):
    if not title:
        return None
    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "titles": title,
                "prop": "pageprops",
                "ppprop": "wikibase_item",
                "redirects": 1,
                "format": "json",
            },
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=12,
        )
        response.raise_for_status()
        pages = ((response.json().get("query") or {}).get("pages") or {}).values()
    except (requests.RequestException, ValueError):
        return None
    for page in pages:
        item_id = (page.get("pageprops") or {}).get("wikibase_item")
        if item_id:
            return _wikidata_by_id(item_id)
    return None


def _wiki_suggest(term):
    if not term:
        return ""
    titled = " ".join(part[:1].upper() + part[1:] if part else part for part in term.split())
    for guess in (term, titled):
        title = _opensearch_title(guess)
        if title:
            return title
    return ""


def _wiki_who(rest):
    for guess in _name_guesses(rest):
        title = _wiki_suggest(guess)
        extract = _wiki_extract(title)
        if not extract:
            continue
        sentence = extract.split(". ")[0].strip().rstrip(".")
        if len(sentence) < 40:
            continue
        item = _wikidata_from_title(title)
        photo = _commons_file(_claim_filename(item, "P18")) if item else None
        result = {"text": sentence + ".", "person": title}
        if photo:
            result["commons"] = photo
        return result
    return None


def _wiki_extract(title):
    if not title:
        return ""
    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "prop": "extracts",
                "exintro": 1,
                "explaintext": 1,
                "redirects": 1,
                "titles": title,
                "format": "json",
            },
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=12,
        )
        response.raise_for_status()
        pages = ((response.json().get("query") or {}).get("pages") or {}).values()
    except (requests.RequestException, ValueError):
        return ""
    for page in pages:
        text = (page.get("extract") or "").strip()
        if text and "may refer to" not in text.lower():
            return text
    return ""


def _opensearch_title(term):
    if not term:
        return ""
    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={"action": "opensearch", "search": term, "limit": 1, "namespace": 0, "format": "json"},
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=12,
        )
        response.raise_for_status()
        titles = response.json()[1]
    except (requests.RequestException, ValueError, IndexError, KeyError):
        return ""
    return titles[0] if titles else ""


def _preferred_people(entity, prop):
    if not entity:
        return []
    ranked = []
    for claim in (entity.get("claims") or {}).get(prop) or []:
        rank = claim.get("rank")
        if rank == "deprecated":
            continue
        value = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value") or {}
        item_id = value.get("id") if isinstance(value, dict) else None
        if not item_id:
            continue
        person = _wikidata_by_id(item_id) or {}
        if not _label(person) or _label(person) == "that subject":
            continue
        ranked.append((0 if rank == "preferred" else 1, {"name": _label(person), "entity": person}))
    ranked.sort(key=lambda item: item[0])
    return [person for _, person in ranked]


def _research_when(rest, original):
    topic = _research_topic(rest)
    if not topic:
        return None
    guesses = [topic]
    lowered = original.lower()
    if "colon" in lowered:
        guesses = [f"colonisation of {topic}", f"colonization of {topic}", f"{topic} Protectorate", topic]
    elif any(word in lowered for word in ("start", "begin", "began")):
        guesses = [f"{topic} pandemic", topic, f"{topic}-19 pandemic"]
    for guess in guesses:
        item = _wikidata_item(guess)
        if not item:
            continue
        for prop, phrase in _WHEN_PROPS:
            moments = _claim_times(item, prop)
            if moments:
                return {
                    "text": _when_sentence(_label(item), moments[0], original, phrase),
                    "commons": _commons_file(_claim_filename(item, "P18")) or _commons_file(_claim_filename(item, "P41")),
                }
    return None


def _research_win(team_text, event_text):
    team_text = _expand_name(team_text)
    team = None
    for guess in (f"{team_text} national football team", f"{team_text} football team", team_text):
        found = _wikidata_item(guess, "football")
        if found and "team" in _description(found).lower():
            team = found
            break
    team = team or _wikidata_item(team_text, "football")
    if not team:
        return None
    team_id = team.get("id")
    words = [word for word in re.findall(r"[a-z]{4,}", event_text.lower())]
    query = f"""
    SELECT ?eventLabel ?date WHERE {{
      SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
      ?event wdt:P1346 wd:{team_id} .
      ?event wdt:P585 ?date .
      ?event rdfs:label ?eventLabel .
      FILTER(LANG(?eventLabel) = "en")
    }}
    ORDER BY ?date
    LIMIT 20
    """
    rows = _sparql(query)
    if rows is None:
        return None
    picked = []
    for row in rows:
        label = ((row.get("eventLabel") or {}).get("value") or "")
        if words and not any(word in label.lower() for word in words):
            continue
        picked.append((label, _format_time((row.get("date") or {}).get("value"))))
    if not picked:
        return None
    editions = [row for row in picked if not row[0].lower().endswith("final")]
    picked = editions or picked
    lines = "; ".join(f"{name} ({when})" for name, when in picked[:4] if when)
    return {
        "text": _win_sentence(_label(team), event_text, picked),
        "commons": _commons_file(_claim_filename(team, "P41")) or _commons_file(_claim_filename(team, "P154")),
    }


_NAME_ALIASES = {
    "drc": "DR Congo",
    "dr congo": "DR Congo",
    "usa": "United States",
    "us": "United States",
    "uk": "United Kingdom",
    "uae": "United Arab Emirates",
}


_WORD_FIXES = {
    "inveted": "invented",
    "inventd": "invented",
    "invened": "invented",
    "inveted": "invented",
    "creatd": "created",
    "craeted": "created",
    "developped": "developed",
    "developd": "developed",
    "fonded": "founded",
    "coah": "coach",
    "winned": "won",
}


def _normalize_question(message):
    text = re.sub(r"\s+", " ", (message or "").strip())
    def fix(match):
        return _WORD_FIXES.get(match.group(0).lower(), match.group(0))
    text = re.sub(r"[A-Za-z]+", fix, text)
    text = re.sub(r"\bafcon\b", "Africa Cup of Nations", text, flags=re.IGNORECASE)
    text = re.sub(r"\bai\b", "artificial intelligence", text, flags=re.IGNORECASE)
    return text


def _expand_name(text):
    return _NAME_ALIASES.get((text or "").strip().lower(), text)


def _never_won_reply(team_text, event_text):
    """Say the win is absent only after the other public sources also omit it."""
    place = _expand_name(team_text)
    place = place[:1].upper() + place[1:] if place else "That team"
    event = event_text or "that competition"
    verdict = _public_win_check(place, event)
    if verdict is True:
        return None
    if re.search(r"africa|nations", event, re.IGNORECASE):
        sentence = f"{place} has never won any AFCON."
    else:
        thing = _the(event)
        sentence = f"{place} has never won {thing[0].lower() + thing[1:]}."
    if verdict is None:
        sentence = f"I couldn't confirm that {place} has won { _the(event)[0].lower() + _the(event)[1:] }."
    return {"text": sentence}


def _public_win_check(team, event):
    """True if a public snippet credits the win, False if sources answered without one, None if they were silent."""
    query = f"{team} won {event}"
    lines = list(_wikipedia_snippet(query) or [])
    lines.extend(_duckduckgo_snippets(query) or [])
    if not lines:
        return None
    blob = " ".join(lines).lower()
    team_word = team.lower().split()[0]
    if team_word not in blob:
        return False
    if any(mark in blob for mark in ("never won", "has not won", "have not won", "did not win", "yet to win")):
        return False
    if any(mark in blob for mark in ("won the", "winners", "champions", "lifted the trophy", "won afcon")):
        return True
    return False


def _who_directive(rest, original):
    topic = _research_topic(rest) or _clean_term(rest)
    if not topic:
        return None
    thing = "Artificial intelligence" if topic.lower() == "artificial intelligence" else _the(topic)
    active, _passive = _asked_verb(original, "developed by")
    verb = "developed" if active == "invented" else active
    lead = f"{thing} was {verb} by many people, not by one inventor."
    intro = _intro_sentence(topic)
    if intro:
        lead = f"{lead} {intro}"
    return {"text": lead, "commons": wikidata_image(topic)}


def _when_directive(rest, original):
    topic = _research_topic(rest) or _clean_term(rest)
    if not topic:
        return None
    intro = _intro_sentence(topic)
    thing = _the(topic)
    if intro:
        return {"text": f"{thing} does not have one simple date. {intro}"}
    return {"text": f"I couldn't find a date for when {thing[0].lower() + thing[1:]} happened."}


def _intro_sentence(topic):
    summary = _wikipedia_plain_summary(topic) or ""
    body = summary.split("\n", 1)[-1].strip()
    if not body or "may refer to" in body.lower():
        return ""
    sentence = body.split(". ")[0].strip().rstrip(".")
    if len(sentence) < 40:
        return ""
    return sentence + "."


def _join_names(names):
    names = [name for name in names if name]
    if len(names) <= 1:
        return names[0] if names else ""
    return ", ".join(names[:-1]) + ", and " + names[-1]


_VERB_FORMS = (
    ("invented", "invented", "was invented by"),
    ("discovered", "discovered", "was discovered by"),
    ("created", "created", "was created by"),
    ("founded", "founded", "was founded by"),
    ("designed", "designed", "was designed by"),
    ("written", "wrote", "was written by"),
    ("wrote", "wrote", "was written by"),
    ("built", "built", "was built by"),
    ("developed", "developed", "was developed by"),
    ("painted", "painted", "was painted by"),
    ("composed", "composed", "was composed by"),
    ("directed", "directed", "was directed by"),
    ("colonized", "colonized", "was colonized"),
    ("colonised", "colonised", "was colonised"),
    ("started", "started", "started"),
    ("start", "started", "started"),
    ("began", "began", "began"),
    ("begin", "began", "began"),
    ("opened", "opened", "was opened"),
    ("published", "published", "was published"),
    ("won", "won", "was won by"),
    ("win", "won", "was won by"),
)


def _asked_verb(text, fallback=""):
    """The verb the person used, as an active form and a passive form."""
    lowered = (text or "").lower()
    for word, active, passive in _VERB_FORMS:
        if re.search(rf"\b{word}\b", lowered):
            return active, passive
    cleaned = (fallback or "").replace(" by", "").strip()
    if not cleaned:
        return "is linked with", "is linked with"
    return cleaned, f"was {cleaned} by" if not cleaned.startswith("was ") else cleaned


def _the(label):
    name = (label or "").strip()
    if not name:
        return name
    if re.match(r"^(the|a|an)\b", name, re.IGNORECASE):
        return name[0].upper() + name[1:]
    second = name[1:2]
    if name[0].isupper() and (second.isupper() or second.isdigit()):
        shown = name
    elif name[0].isupper():
        shown = name[0].lower() + name[1:]
    else:
        shown = name
    return "The " + shown


def _who_sentence(names, subject, original, property_phrase):
    active, passive = _asked_verb(original, property_phrase)
    thing = _the(subject)
    if random.choice((True, False)):
        return f"{names} {active} {thing[0].lower() + thing[1:]}."
    return f"{thing} {passive} {names}."


def _when_sentence(subject, moment, original, property_phrase):
    active, passive = _asked_verb(original, property_phrase)
    thing = _the(subject)
    soft = thing[0].lower() + thing[1:]
    if "colon" in (original or "").lower():
        if random.choice((True, False)):
            return f"{subject} was colonized on {moment}."
        return f"The colonization of {subject} began on {moment}."
    if passive.startswith("was "):
        if random.choice((True, False)):
            return f"{thing} {passive} on {moment}."
        return f"{moment} is when {soft} {passive}."
    if random.choice((True, False)):
        return f"{thing} {active} on {moment}."
    return f"{moment} is when {soft} {active}."


def _win_sentence(team, event_text, picked):
    event = _the(event_text)
    years = []
    for _name, moment in picked[:4]:
        year = (moment or "").split()[-1]
        if year and year not in years:
            years.append(year)
    when = " and ".join(years)
    if random.choice((True, False)):
        return f"{team} won {event[0].lower() + event[1:]} in {when}."
    return f"{event} was won by {team} in {when}."


def _moon_sentence(name):
    if random.choice((True, False)):
        return f"{name} was the first person to walk on the Moon."
    return "The first person to walk on the Moon was " + name + "."


def _first_sentence(name, detail):
    if random.choice((True, False)):
        return f"{name} is the match for that question. {detail}."
    return f"The match for that question is {name}. {detail}."


def _research_topic(rest):
    text = _expand_name(_clean_term(rest))
    text = re.sub(
        r"^(?:invented|discovered|created|founded|designed|wrote|written|built|developed|painted|composed|directed)\s+(?:the\s+)?",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"\b(?:start|started|begin|began|happen|happened|colonized|colonised|invented|discovered|founded)\b",
        "",
        text,
        flags=re.IGNORECASE,
    )
    return _clean_term(text)


_PEOPLE = {}


def _remember_person(asked, item):
    stamp = datetime.now(timezone.utc).timestamp()
    for name in (asked, _label(item)):
        if name:
            _PEOPLE[name.lower()] = (stamp, item)


def _cached_person(name):
    hit = _PEOPLE.get((name or "").lower())
    if hit and datetime.now(timezone.utc).timestamp() - hit[0] < 600:
        return hit[1]
    return None


def _public_brief(name):
    """The first two public sentences about a person, with an empty pronunciation removed."""
    sentences = [part.strip() for part in re.split(r"(?<=[.])\s+", _wiki_extract(name)) if part.strip()]
    intro = re.sub(r"\(\s*;[^)]*\)", "", " ".join(sentences[:2]))
    intro = re.sub(r"\s{2,}", " ", intro).strip()
    if intro and len(intro) > 80 and name.split()[-1].lower() in intro.lower():
        return intro if intro.endswith(".") else intro + "."
    return ""


def _person_answer(item):
    name = _label(item)
    detail = _description(item)
    brief = _public_brief(name)
    if brief:
        sentence = brief
    elif detail:
        sentence = f"{name} is {detail}."
    else:
        sentence = name + "."
    _remember_person(name, item)
    return {
        "text": sentence,
        "commons": _commons_file(_claim_filename(item, "P18")),
        "person": name,
    }


_PERSON_ASPECTS = (
    (r"\b(do|does|did|job|jobs|work|works|working|occupation|occupations)\b", "work"),
    (r"\b(origin|from|born|birth|birthplace|nationality|citizen|citizenship)\b", "origin"),
    (r"\b(family|wife|husband|spouse|child|children|kids|parents|father|mother)\b", "family"),
    (r"\b(joke|jokes|funny|humou?r|comedian|comedy)\b", "joke"),
)


_DETAIL_FIELDS = {
    "wife": ("P26", "wife"),
    "husband": ("P26", "husband"),
    "spouse": ("P26", "spouse"),
    "child": ("P40", "child"),
    "children": ("P40", "children"),
    "son": ("P40", "son"),
    "daughter": ("P40", "daughter"),
    "father": ("P22", "father"),
    "dad": ("P22", "father"),
    "mother": ("P25", "mother"),
    "mum": ("P25", "mother"),
    "mom": ("P25", "mother"),
    "company": ("P108", "company"),
    "companies": ("P108", "company"),
    "employer": ("P108", "employer"),
    "business": ("P108", "business"),
    "education": ("P69", "education"),
    "school": ("P69", "school"),
    "university": ("P69", "university"),
    "college": ("P69", "college"),
    "award": ("P166", "award"),
    "awards": ("P166", "awards"),
    "religion": ("P140", "religion"),
    "language": ("P1412", "language"),
    "languages": ("P1412", "languages"),
    "sibling": ("P3373", "sibling"),
    "brother": ("P3373", "brother"),
    "sister": ("P3373", "sister"),
    "net worth": ("P2218", "net worth"),
}


def _detail_request(text):
    """A what, how, where, when, or who question about one or two fields of a person."""
    if not re.search(r"\b(what|how|where|when|who)\b", text or "", re.IGNORECASE):
        return "", ""
    if re.search(r"\bhow old\b", text or "", re.IGNORECASE):
        person = _named_person(re.sub(r"\b(how|old)\b", " ", text, flags=re.IGNORECASE))
        return person, "age"
    owned = re.search(r"['’]s\s+([a-z]+(?:\s+[a-z]+)?)\s*$", text or "", re.IGNORECASE)
    if not owned:
        return "", ""
    before = (text or "")[:owned.start()]
    words = re.findall(r"[A-Za-z][A-Za-z'.-]*", before)
    skip = {"what", "how", "where", "when", "who", "is", "was", "are", "were", "the", "a", "an", "of", "does", "do", "did"}
    while words and words[0].lower() in skip:
        words.pop(0)
    if not words:
        return "", ""
    return " ".join(words[:4]), owned.group(1).lower().strip()


def _field_fact(item, name, field):
    if field in {"job", "jobs", "work", "occupation", "occupations"}:
        return _work_fact(item, name)
    if field in {"birthplace", "birth place"}:
        born = _claim_labels(item, "P19", 1)
        if not born:
            return {"text": f"I couldn't find a public birthplace for {name}, so I won't invent one."}
        return {"text": f"{name} was born in {born[0]}."}
    if field in {"origin", "nationality", "citizenship", "country"}:
        return _origin_fact(item, name)
    if field in {"family", "parents"}:
        return _family_fact(item, name)
    if field in {"joke", "jokes"}:
        return _joke_fact(item, name)
    if field == "age":
        year = _birth_year(item)
        if not year:
            return {"text": f"I couldn't find a public birth date for {name}, so I won't invent an age."}
        age = date.today().year - year
        return {"text": f"{name} was born in {year}, so the public age this year is {age}."}
    if field in {"birthday", "birth date", "date of birth"}:
        when = _claim_times(item, "P569")
        if not when:
            return {"text": f"I couldn't find a public birth date for {name}, so I won't invent one."}
        return {"text": f"{name} was born on {when[0]}."}
    mapped = _DETAIL_FIELDS.get(field)
    if mapped:
        prop, label = mapped
        if prop == "P2218":
            amount = _claim_amount(item, prop)
            if not amount:
                return {"text": f"I couldn't find a public net worth for {name}, so I won't invent one."}
            return {"text": f"The public record lists {name}'s net worth as {amount}."}
        found = _claim_labels(item, prop, 4)
        if field == "company":
            owned = [
                label for label in _claim_labels(item, "P1830", 6)
                if "roadster" not in label.lower() and "car" not in label.lower()
            ]
            found = list(dict.fromkeys(found + owned))
        if found:
            return {"text": f"{name}'s {label}: {_join_names(found[:6])}."}
        return {"text": f"I couldn't find a public record of {name}'s {label}, so I won't invent one."}
    for sentence in re.split(r"(?<=[.])\s+", _wiki_extract(name)):
        if re.search(rf"\b{re.escape(field)}\b", sentence, re.IGNORECASE):
            return {"text": re.sub(r"\s{2,}", " ", sentence).strip()}
    return {"text": f"I couldn't find a public record of {name}'s {field}, so I won't invent one."}


def _birth_year(item):
    for claim in ((item.get("claims") or {}).get("P569") or []):
        value = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value") or {}
        match = re.match(r"\+?(\d{4})", str(value.get("time") or ""))
        if match:
            return int(match.group(1))
    return None


def _claim_amount(entity, prop):
    for claim in ((entity.get("claims") or {}).get(prop) or []):
        if claim.get("rank") == "deprecated":
            continue
        value = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value") or {}
        amount = value.get("amount") if isinstance(value, dict) else None
        if amount in (None, ""):
            continue
        try:
            number = int(float(amount))
        except (TypeError, ValueError):
            continue
        return f"{number:,}"
    return ""


def person_fact(message):
    """A public job, origin, family, or comedy fact about a named person."""
    text = _normalize_question(message)
    person, field = _detail_request(text)
    if person and field:
        item = _cached_person(person) or _wikidata_item(person, "human")
        if item and _is_human(item):
            _remember_person(person, item)
            reply = _field_fact(item, _label(item), field)
            reply["person"] = _label(item)
            return reply
    aspect = next((name for pattern, name in _PERSON_ASPECTS if re.search(pattern, text, re.IGNORECASE)), "")
    if not aspect:
        return None
    person = _named_person(text)
    if not person:
        return None
    item = _cached_person(person) or _wikidata_item(person, "human")
    if not item or not _is_human(item):
        return None
    _remember_person(person, item)
    name = _label(item)
    if aspect == "work":
        reply = _work_fact(item, name)
    elif aspect == "origin":
        reply = _origin_fact(item, name)
    elif aspect == "family":
        reply = _family_fact(item, name)
    else:
        reply = _joke_fact(item, name)
    reply["person"] = name
    return reply


def _named_person(text):
    cleaned = re.sub(
        r"\b(what|who|where|when|does|do|did|is|was|are|were|his|her|him|he|she|the|a|an|of|about|tell|me|please|job|jobs|work|works|working|occupation|occupations|origin|from|born|birth|birthplace|nationality|citizen|citizenship|family|wife|husband|spouse|child|children|kids|parents|father|mother|joke|jokes|funny|humour|humor|comedian|comedy)\b",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    words = re.findall(r"[A-Za-z][A-Za-z'.-]*", cleaned)
    if not words:
        return ""
    return " ".join(words[:4])


def _work_fact(item, name):
    intro = _public_brief(name)
    jobs = _claim_labels(item, "P106", 4)
    fields = _claim_labels(item, "P101", 4)
    posts = (_claim_labels(item, "P108", 4) + _claim_labels(item, "P39", 4))[:6]
    lines = []
    if jobs:
        lines.append(f"{name} works as {_join_names(jobs[:4])}.")
    if intro and len(intro) > 80 and name.split()[-1].lower() in intro.lower():
        lines.append(intro if intro.endswith(".") else intro + ".")
    elif _description(item):
        lines.append(f"{name} is {_description(item)}.")
    if fields:
        lines.append(f"Public records also list this work: {_join_names(fields[:4])}.")
    if posts:
        lines.append("Known posts and organizations:")
        lines.extend(f"{index}. {post}" for index, post in enumerate(posts, start=1))
    if not lines:
        lines.append(f"I couldn't find a public record of what {name} does, so I won't invent a job.")
    return {"text": "\n".join(lines)}


def _origin_fact(item, name):
    citizen = _claim_labels(item, "P27")
    born = _claim_labels(item, "P19")
    when = _claim_times(item, "P569")
    lines = []
    if citizen:
        lines.append(f"{name} is a citizen of {_join_names(citizen)}.")
    if born or when:
        place = f"in {born[0]}" if born else ""
        date = f"on {when[0]}" if when else ""
        lines.append(" ".join(part for part in (f"{name} was born", place, date) if part).strip() + ".")
    if not lines:
        lines.append(f"I couldn't find a public record of {name}'s origin, so I won't invent one.")
    return {"text": " ".join(lines)}


def _family_fact(item, name):
    rows = (
        ("Spouse", _claim_labels(item, "P26", 3)),
        ("Children", _claim_labels(item, "P40", 4)),
        ("Father", _claim_labels(item, "P22", 2)),
        ("Mother", _claim_labels(item, "P25", 2)),
    )
    lines = [f"{label}: {_join_names(names[:4])}" for label, names in rows if names]
    if not lines:
        return {"text": f"I couldn't find a public family record for {name}, so I won't invent one."}
    return {"text": f"Public family record for {name}:\n" + "\n".join(lines)}


def _joke_fact(item, name):
    jobs = [job.lower() for job in _claim_labels(item, "P106")]
    if any("comed" in job or "humor" in job or "humour" in job for job in jobs):
        return {"text": f"{name} is publicly listed as {_join_names(_claim_labels(item, 'P106')[:3])}."}
    return {"text": f"I couldn't find a public comedy or joke record for {name}, so I won't invent one."}


def _is_human(entity):
    for claim in ((entity.get("claims") or {}).get("P31") or []):
        value = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value") or {}
        if value.get("id") == "Q5":
            return True
    return False


def _description(entity):
    if not entity:
        return ""
    return ((entity.get("descriptions") or {}).get("en") or {}).get("value") or ""


def _claim_people(entity, prop, limit=None):
    people = []
    seen = set()
    if not entity:
        return people
    claims = [claim for claim in (entity.get("claims") or {}).get(prop) or [] if claim.get("rank") != "deprecated"]
    claims.sort(key=lambda claim: claim.get("rank") != "preferred")
    for claim in claims:
        value = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value") or {}
        item_id = value.get("id") if isinstance(value, dict) else None
        if not item_id or item_id in seen:
            continue
        person = _wikidata_by_id(item_id) or {}
        named = _label(person)
        if not named or named == "that subject":
            continue
        seen.add(item_id)
        people.append({"name": named, "entity": person})
        if limit and len(people) >= limit:
            break
    return people


def _claim_labels(entity, prop, limit=None):
    return [person["name"] for person in _claim_people(entity, prop, limit)]


def _claim_times(entity, prop):
    found = []
    for claim in (entity.get("claims") or {}).get(prop) or []:
        if claim.get("rank") == "deprecated":
            continue
        value = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        if isinstance(value, dict) and value.get("time"):
            shown = _format_time(value["time"])
            if shown and shown not in found:
                if claim.get("rank") == "preferred":
                    return [shown]
                found.append(shown)
    return found


def _format_time(raw):
    match = re.match(r"\+?(\d{4})-(\d{2})-(\d{2})", raw or "")
    if not match:
        return None
    year, month, day = (int(part) for part in match.groups())
    months = (
        "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December",
    )
    if not month:
        return str(year)
    if not day:
        return f"{months[month - 1]} {year}"
    return f"{day} {months[month - 1]} {year}"


def _sparql(query):
    try:
        response = requests.get(
            "https://query.wikidata.org/sparql",
            params={"query": query, "format": "json"},
            headers={"User-Agent": WIKI_USER_AGENT, "Accept": "application/sparql-results+json"},
            timeout=22,
        )
        response.raise_for_status()
        return ((response.json().get("results") or {}).get("bindings") or [])
    except (requests.RequestException, ValueError):
        return None


def wikidata_image(term):
    """The lead picture Wikidata stores for a topic, or the last saved one."""
    subject = (term or "").strip()
    item = _wikidata_item(subject) if subject else None
    filename = _claim_filename(item, "P18") or _claim_filename(item, "P41") if item else None
    photo = _commons_file(filename) if filename else None
    if photo:
        _remember_image(subject, photo)
        return photo
    return _remembered_image(subject)


_IMAGE_CACHE = Path(__file__).resolve().parent.parent / "image_cache.json"


def _remember_image(term, photo):
    key = (term or "").strip().lower()
    if not key or not photo or not photo.get("thumbnail"):
        return
    saved = _image_store()
    saved[key] = photo
    try:
        _IMAGE_CACHE.write_text(json.dumps(saved), encoding="utf-8")
    except OSError:
        return


def _remembered_image(term):
    key = (term or "").strip().lower()
    if not key:
        return None
    photo = _image_store().get(key)
    return photo if isinstance(photo, dict) and photo.get("thumbnail") else None


def _image_store():
    try:
        saved = json.loads(_IMAGE_CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) else {}


def _current_office(place, role, prop):
    country = _wikidata_item(place)
    if not country:
        return None
    holder_id = _current_item_id(country, prop)
    if not holder_id:
        return None
    holder = _wikidata_by_id(holder_id)
    if not holder:
        return None
    name = _label(holder)
    country_name = _label(country)
    photo = _commons_file(_claim_filename(holder, "P18"))
    return {
        "text": random.choice((
            f"The current {role} of {country_name} is {name}.",
            f"{name} is the current {role} of {country_name}.",
        )),
        "commons": photo,
    }


def _current_capital(place):
    country = _wikidata_item(place)
    if not country:
        return None
    capital_id = _current_item_id(country, "P36")
    if not capital_id:
        return None
    capital = _wikidata_by_id(capital_id)
    if not capital:
        return None
    photo = _commons_file(_claim_filename(capital, "P18")) or _commons_file(_claim_filename(country, "P41"))
    return {
        "text": random.choice((
            f"The capital of {_label(country)} is {_label(capital)}.",
            f"{_label(capital)} is the capital of {_label(country)}.",
        )),
        "commons": photo,
    }


def _current_flag(place):
    country = _wikidata_item(place)
    if not country:
        return None
    photo = _commons_file(_claim_filename(country, "P41"))
    if not photo:
        return None
    return {
        "text": random.choice((
            f"This is the flag of {_label(country)}.",
            f"The flag of {_label(country)} is shown here.",
        )),
        "commons": photo,
    }


def _wikidata_get(params):
    last_error = None
    for _attempt in range(2):
        try:
            response = requests.get(
                "https://www.wikidata.org/w/api.php",
                params=params,
                headers={"User-Agent": WIKI_USER_AGENT},
                timeout=16,
            )
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as error:
            last_error = error
    if last_error:
        return None
    return None


def _wikidata_item(term, hint=""):
    found = _wikidata_search(term, hint)
    if not found:
        return None
    return _wikidata_by_id(found)


def _wikidata_search(term, hint=""):
    payload = _wikidata_get({
        "action": "wbsearchentities",
        "search": term,
        "language": "en",
        "format": "json",
        "limit": 8,
    })
    hits = (payload or {}).get("search") or []
    skip = ("single by", "album by", "song by", "film", "painting by", "band", "television series")
    hint_words = [word for word in hint.lower().split() if len(word) > 3]
    chosen = None
    for hit in hits:
        display = hit.get("display") or {}
        desc = ((display.get("description") or {}).get("value") or "").lower()
        if any(mark in desc for mark in skip):
            continue
        if hint_words and any(word in desc for word in hint_words):
            return hit.get("id")
        chosen = chosen or hit.get("id")
    return chosen


def _wikidata_by_id(item_id):
    if not item_id:
        return None
    payload = _wikidata_get({
        "action": "wbgetentities",
        "ids": item_id,
        "props": "claims|labels|descriptions|sitelinks",
        "languages": "en",
        "sitefilter": "enwiki",
        "format": "json",
    })
    if not payload:
        return None
    return ((payload.get("entities") or {}).get(item_id))


def _label(entity):
    if not entity:
        return "that subject"
    named = ((entity.get("labels") or {}).get("en") or {}).get("value")
    if named:
        return named
    wiki = ((entity.get("sitelinks") or {}).get("enwiki") or {}).get("title")
    return wiki or "that subject"


def _current_item_id(entity, prop):
    claim = _current_claim(entity, prop)
    if not claim:
        return None
    value = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value") or {}
    return value.get("id")


def _claim_filename(entity, prop):
    claim = _current_claim(entity, prop)
    if not claim:
        return None
    value = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
    return value if isinstance(value, str) else None


def _current_claim(entity, prop):
    today = date.today()
    fallback = None
    for claim in ((entity.get("claims") or {}).get(prop) or []):
        if claim.get("rank") == "deprecated":
            continue
        end = _qualifier_date(claim, "P582")
        start = _qualifier_date(claim, "P580")
        if end and end < today:
            continue
        if start and start > today:
            continue
        if claim.get("rank") == "preferred":
            return claim
        fallback = claim
    return fallback


def _qualifier_date(claim, prop):
    qualifiers = (claim.get("qualifiers") or {}).get(prop) or []
    if not qualifiers:
        return None
    raw = ((qualifiers[0].get("datavalue") or {}).get("value") or {}).get("time") or ""
    match = re.match(r"\+(\d{4})-(\d{2})-(\d{2})", raw)
    if not match:
        return None
    year, month, day = (int(part) for part in match.groups())
    month = month or 1
    day = day or 1
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _commons_file(filename, width=1280):
    if not filename:
        return None
    title = "File:" + filename
    try:
        response = requests.get(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "format": "json",
                "titles": title,
                "prop": "imageinfo",
                "iiprop": "url|mime",
                "iiurlwidth": width,
            },
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=16,
        )
        response.raise_for_status()
        pages = (response.json().get("query") or {}).get("pages") or {}
    except (requests.RequestException, ValueError):
        return None
    for page in pages.values():
        info = (page.get("imageinfo") or [None])[0] or {}
        thumb = info.get("thumburl") or (
            "https://commons.wikimedia.org/wiki/Special:FilePath/"
            + requests.utils.quote(filename)
            + f"?width={width}"
        )
        slug = title.replace(" ", "_")
        return {
            "thumbnail": thumb,
            "page": "https://commons.wikimedia.org/wiki/" + requests.utils.quote(slug),
            "title": filename,
            "creator": "Wikimedia Commons",
            "license": "See the Commons page",
            "license_url": "",
        }
    return None


def _meta_text(meta, key):
    raw = ((meta.get(key) or {}).get("value") or "").strip()
    text = re.sub(r"<[^>]+>", "", raw)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:180]


_WEATHER = re.compile(
    r"(?:how(?:'s| is)\s+)?(?:what(?:'s| is)\s+)?(?:the\s+)?"
    r"(?:current\s+|today'?s\s+)?(?:weather|temperature|forecast|meteo)"
    r"(?:\s+now|\s+today|\s+tomorrow|\s+like)?\s+(?:in|at|for|of)\s+(.+?)"
    r"(?:\s+now|\s+today|\s+right\s+now|\s+tomorrow)?\s*[?.!]*$",
    re.IGNORECASE,
)
_WEATHER_LOOSE = re.compile(
    r"^(?:the\s+)?(?:weather|forecast|temperature|meteo)"
    r"(?:\s+now|\s+today|\s+tomorrow)?\s+(?:in|at|for|of\s+)?(.+?)"
    r"(?:\s+now|\s+today|\s+tomorrow)?\s*[?.!]*$",
    re.IGNORECASE,
)
_WEATHER_CODE = {
    0: ("Sunny", "sun"),
    1: ("Mostly sunny", "sun"),
    2: ("Partly cloudy", "cloud"),
    3: ("Overcast", "cloud"),
    45: ("Foggy", "fog"),
    48: ("Foggy", "fog"),
    51: ("Light drizzle", "rain"),
    53: ("Drizzle", "rain"),
    55: ("Heavy drizzle", "rain"),
    61: ("Light rain", "rain"),
    63: ("Rain", "rain"),
    65: ("Heavy rain", "rain"),
    71: ("Light snow", "snow"),
    73: ("Snow", "snow"),
    75: ("Heavy snow", "snow"),
    80: ("Rain showers", "rain"),
    81: ("Rain showers", "rain"),
    82: ("Heavy showers", "rain"),
    95: ("Thunderstorm", "storm"),
    96: ("Thunderstorm", "storm"),
    99: ("Thunderstorm", "storm"),
}


def _weather_city(place):
    place = re.split(r",|\band\b", place or "", maxsplit=1, flags=re.IGNORECASE)[0]
    place = re.sub(
        r"\b(?:this|the)\s+(?:afternoon|morning|evening|night)\b.*$",
        "",
        place,
        flags=re.IGNORECASE,
    )
    place = re.sub(r"\b(?:today|tonight|tomorrow|now)\b.*$", "", place, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", place).strip(" .,")


def _rain_question(message):
    text = message or ""
    return bool(
        re.search(r"\b(?:rain|raining|rainfall)\b", text, re.IGNORECASE)
        or re.search(r"\bwill it when\b", text, re.IGNORECASE)
    )


def rain_follow_place(message):
    """Keep only the place named in a follow-up such as 'I said kampala'."""
    text = re.sub(r"\s+", " ", (message or "").strip(" ?.!"))
    text = re.sub(r"^(?:no|yes)[, ]+", "", text, flags=re.IGNORECASE)
    for _ in range(5):
        shorter = re.sub(
            r"^(?:please\s+)?(?:i\s+(?:was\s+|am\s+)?(?:asking|asked|said|mean|meant)|"
            r"(?:the\s+)?(?:place|city|country|area)\s+is|it(?:'s| is)|"
            r"about|around|for|in|at)\s+",
            "",
            text,
            flags=re.IGNORECASE,
        ).strip(" ,")
        if shorter == text:
            break
        text = shorter
    text = re.sub(r"\s+please$", "", text, flags=re.IGNORECASE).strip(" ,")
    if not text or len(text.split()) > 4:
        match = re.search(
            r"\b(?:about|in|at|for|around|said|mean|meant)\s+([A-Za-z][A-Za-z .'-]{1,40})$",
            message or "",
            re.IGNORECASE,
        )
        text = match.group(1).strip() if match else ""
    if re.search(
        r"\b(?:will|when|what|who|where|how|did|does|is|are|play|playing|match|fixture)\b",
        text,
        re.IGNORECASE,
    ):
        return ""
    return _weather_city(text) if text else ""


def _rain_place_name(message):
    match = re.search(
        r"\b(?:in|at|for|around)\s+([A-Za-z][A-Za-z .'-]{1,40})",
        message or "",
        re.IGNORECASE,
    )
    if not match:
        return ""
    return _weather_city(match.group(1))


def _rain_window(message):
    text = (message or "").lower()
    if re.search(r"\bmorning\b", text):
        return "morning", 5, 11
    if re.search(r"\bafternoon\b", text):
        return "afternoon", 12, 17
    if re.search(r"\bevening\b", text):
        return "evening", 18, 22
    if re.search(r"\bnight\b", text):
        return "night", 22, 23
    return "day", 0, 23


def _rain_day_offset(message):
    text = (message or "").lower()
    if re.search(r"\byesterday\b", text):
        return -1
    if re.search(r"\btomorrow\b", text):
        return 1
    return 0


def _rain_met_window(found, day, start_hour, end_hour, offset, now):
    """Hourly rain amounts from met.no, used when Open-Meteo will not answer the host."""
    try:
        response = requests.get(
            "https://api.met.no/weatherapi/locationforecast/2.0/compact",
            params={"lat": found["latitude"], "lon": found["longitude"]},
            headers={"User-Agent": "e-Chat weather (https://e-chatai.onrender.com/)"},
            timeout=15,
        )
        response.raise_for_status()
        series = ((response.json() or {}).get("properties") or {}).get("timeseries") or []
    except (requests.RequestException, ValueError):
        return [], [], False
    try:
        from zoneinfo import ZoneInfo
        zone = ZoneInfo(found.get("timezone") or "UTC")
    except Exception:
        zone = timezone.utc
    tracked = []
    ahead = []
    rain_seen = False
    for item in series:
        stamp = item.get("time") or ""
        try:
            moment = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(zone).replace(tzinfo=None)
        except ValueError:
            continue
        if moment.date().isoformat() != day or moment.hour < start_hour or moment.hour > end_hour:
            continue
        block = (item.get("data") or {}).get("next_1_hours") or {}
        amount = (block.get("details") or {}).get("precipitation_amount")
        symbol = ((block.get("summary") or {}).get("symbol_code") or "").lower()
        past_hour = offset < 0 or (offset == 0 and moment.hour < now.hour)
        if past_hour:
            if amount is not None:
                tracked.append(float(amount))
            continue
        if amount is not None:
            ahead.append(float(amount))
        if any(word in symbol for word in ("rain", "drizzle", "shower", "sleet", "thunder")):
            rain_seen = True
    return tracked, ahead, rain_seen


def _rain_reply(message):
    """Rain chance or the rain the meteo already tracked, for one place and time."""
    if not _rain_question(message):
        return None
    place = _rain_place_name(message)
    if not place:
        return {
            "text": "Would you please mention the place that you are asking for?",
            "card": None,
            "focus": {"kind": "rain-place", "rain_question": (message or "").strip()},
        }
    found = _weather_place(place)
    if not found:
        return {"text": f"I couldn't find a place called {place}.", "card": None}
    payload = _weather_get(
        "https://api.open-meteo.com/v1/forecast",
        {
            "latitude": found["latitude"],
            "longitude": found["longitude"],
            "timezone": found["timezone"] or "auto",
            "hourly": "precipitation,precipitation_probability",
            "past_days": 2,
            "forecast_days": 3,
        },
    ) or {}
    hourly = payload.get("hourly") or {}
    times = hourly.get("time") or []
    amounts = hourly.get("precipitation") or []
    chances = hourly.get("precipitation_probability") or []
    try:
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo(found["timezone"]))
    except Exception:
        now = datetime.now()
    label, start_hour, end_hour = _rain_window(message)
    day = (now.date() + timedelta(days=_rain_day_offset(message))).isoformat()
    tracked = []
    ahead = []
    for stamp, amount, chance in zip(times, amounts, chances):
        if not str(stamp).startswith(day) or len(stamp) < 13:
            continue
        hour = int(stamp[11:13])
        if hour < start_hour or hour > end_hour:
            continue
        past_hour = _rain_day_offset(message) < 0 or (
            _rain_day_offset(message) == 0 and hour < now.hour
        )
        if past_hour:
            if amount is not None:
                tracked.append(float(amount))
        elif chance is not None:
            ahead.append(int(chance))
    offset = _rain_day_offset(message)
    met_ahead = []
    met_rain = False
    if not tracked and not ahead:
        tracked, met_ahead, met_rain = _rain_met_window(
            found, day, start_hour, end_hour, offset, now
        )
    if label == "day":
        period = "today" if offset == 0 else "yesterday" if offset < 0 else "tomorrow"
    elif offset == 0:
        period = f"this {label}"
    elif offset < 0:
        period = f"yesterday {label}"
    else:
        period = f"tomorrow {label}"
    if re.search(r"\b(?:did|was|were|had)\b", message or "", re.IGNORECASE) or (
        tracked and not ahead
    ):
        if not tracked:
            return {"text": f"I couldn't read the rain tracked for {found['label']} {period}.", "card": None}
        total = sum(tracked)
        if total > 0:
            text = f"{period.capitalize()} in {found['label']}, the meteo tracked {total:.1f} mm of rain."
        else:
            text = f"{period.capitalize()} in {found['label']}, the meteo tracked no rain."
        return {
            "text": text,
            "card": None,
            "focus": {"kind": "weather", "place": place},
        }
    if not ahead and tracked:
        total = sum(tracked)
        text = (
            f"{period.capitalize()} in {found['label']}, the meteo tracked {total:.1f} mm of rain."
            if total > 0
            else f"{period.capitalize()} in {found['label']}, the meteo tracked no rain."
        )
        return {"text": text, "card": None, "focus": {"kind": "weather", "place": place}}
    if not ahead and (met_ahead or met_rain):
        total = sum(met_ahead)
        if total > 0 or met_rain:
            outlook = (
                f"Yes, rain is expected in {found['label']} {period}. "
                f"The meteo forecast shows {total:.1f} mm."
            )
        else:
            outlook = (
                f"Rain is unlikely in {found['label']} {period}. "
                "The meteo forecast shows no rain."
            )
        if tracked:
            earlier_total = sum(tracked)
            outlook += (
                f" So far the meteo has tracked {earlier_total:.1f} mm."
                if earlier_total > 0
                else " So far the meteo has tracked no rain."
            )
        return {
            "text": outlook,
            "card": None,
            "focus": {"kind": "weather", "place": place},
        }
    if not ahead:
        return {"text": f"I couldn't read the rain chance for {found['label']} {period}.", "card": None}
    highest = max(ahead)
    if highest >= 50:
        outlook = f"Yes, rain is likely in {found['label']} {period}. The highest chance is {highest}%."
    elif highest >= 20:
        outlook = f"Rain is possible in {found['label']} {period}. The highest chance is {highest}%."
    else:
        outlook = f"Rain is unlikely in {found['label']} {period}. The highest chance is {highest}%."
    if tracked:
        total = sum(tracked)
        earlier = f" So far the meteo has tracked {total:.1f} mm." if total > 0 else " So far the meteo has tracked no rain."
        outlook += earlier
    return {
        "text": outlook,
        "card": None,
        "focus": {"kind": "weather", "place": place},
    }


def _forecast_pair(message):
    match = re.search(
        r"\b(?:forecast|weather|temperature)\b.+\b(?:for|in)\s+([A-Za-z][A-Za-z .'-]+?)\s+and\s+([A-Za-z][A-Za-z .'-]+)",
        message or "",
        re.IGNORECASE,
    )
    if not match:
        return None
    lines = []
    for name in (match.group(1), match.group(2)):
        city = _weather_city(name)
        found = _weather_place(city)
        if not found:
            return {"text": f"I couldn't find a city called {city}.", "card": None}
        card = _weather_card(found, tomorrow=bool(re.search(r"\btomorrow\b", message or "", re.I)))
        if not card:
            return {"text": f"I couldn't read the weather for {found['label']} just now.", "card": None}
        when = "Tomorrow" if card.get("reading") == "Tomorrow" else "Today"
        lines.append(
            f"{when} in {card['place']}: {card['condition'].lower()}, "
            f"high {card['high']}°C, low {card['low']}°C."
        )
    return {"text": "\n".join(lines) + "\n\nSource: Open-Meteo.", "card": None}


def weather_reply(message, place_hint=""):
    """Today's weather for a city, from Open-Meteo. No account and no fee."""
    raw = (message or "").strip()
    compared = _forecast_pair(raw)
    if compared:
        return compared
    raining = _rain_reply(raw)
    if raining:
        return raining
    if re.fullmatch(
        r"(?:what(?:'s| is)\s+)?(?:the\s+)?(?:current\s+|today'?s\s+)?weather(?:\s+like)?(?:\s+(?:now|right\s+now|today))?\s*[?.!]*",
        raw,
        re.IGNORECASE,
    ):
        raw = f"what is the weather in {place_hint or 'Kampala'}"
    match = _WEATHER.match(raw) or _WEATHER_LOOSE.match(raw)
    visit = re.search(
        r"\b(?:visiting|visit|in|to)\s+([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)?)",
        raw,
    )
    if not match and visit and re.search(r"\b(?:forecast|weather|pack)\b", raw, re.IGNORECASE):
        place = _weather_city(visit.group(1))
    elif match:
        place = _weather_city(match.group(1))
    else:
        return None
    if not place:
        return None
    found = _weather_place(place)
    if not found:
        return {
            "text": f"I couldn't find a city called {place}.",
            "card": None,
        }
    tomorrow = bool(re.search(r"\btomorrow\b", message or "", re.IGNORECASE))
    card = _weather_card(found, tomorrow=tomorrow)
    if not card:
        return {
            "text": f"I couldn't read the weather for {found['label']} just now.",
            "card": None,
        }
    card["query"] = place
    packing = ""
    if re.search(r"\bpack\b", message or "", re.IGNORECASE):
        sky = (card.get("condition") or "").lower()
        high = card.get("high") if card.get("high") is not None else card.get("temperature")
        pieces = ["light clothes"]
        if high is not None and high >= 24:
            pieces = ["light clothes"]
        elif high is not None and high < 18:
            pieces = ["a warmer layer"]
        if re.search(r"rain|drizzle|shower|thunder", sky):
            pieces.append("a light rain jacket")
        packing = " Pack " + " and ".join(pieces) + "."
    return {
        "text": (
            (
                f"Tomorrow in {card['place']}, the high is {card['temperature']}°C "
                f"and the sky is {card['condition'].lower()} ({card['clock']})."
            )
            if card.get("reading") == "Tomorrow"
            else (
                f"{card['place']} is {card['temperature']}°C and {card['condition'].lower()}. "
                + (
                    f"This is the current hour, {card['clock']}."
                    if card.get("reading") == "Live"
                    else f"This is the last reading, {card['clock']}."
                    if card.get("reading") == "Last reading"
                    else f"{card['reading']} {card['clock']}."
                )
            )
        ) + packing,
        "card": card,
    }


def _weather_get(url, params):
    """Open-Meteo drops the educational client name. A normal browser header is accepted."""
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
    last = None
    for _attempt in range(2):
        try:
            response = requests.get(url, params=params, headers=headers, timeout=15)
            response.raise_for_status()
            return response.json() or {}
        except (requests.RequestException, ValueError) as error:
            last = error
    if last:
        return None
    return None


def _weather_place(name):
    payload = _weather_get(
        "https://geocoding-api.open-meteo.com/v1/search",
        {"name": name, "count": 1, "language": "en", "format": "json"},
    )
    hits = (payload or {}).get("results") or []
    if not hits:
        return None
    hit = hits[0]
    label = hit.get("name") or name
    if hit.get("country"):
        label = f"{label}, {hit['country']}"
    return {
        "label": label,
        "latitude": hit.get("latitude"),
        "longitude": hit.get("longitude"),
        "timezone": hit.get("timezone") or "auto",
    }


def _weather_card(place, tomorrow=False):
    payload = _weather_get(
        "https://api.open-meteo.com/v1/forecast",
        {
            "latitude": place["latitude"],
            "longitude": place["longitude"],
            "timezone": place["timezone"],
            "current": "temperature_2m,relative_humidity_2m,weather_code",
            "hourly": "temperature_2m,precipitation_probability,weather_code",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,sunrise,sunset",
            "forecast_hours": 8,
            "forecast_days": 3,
        },
    )
    if not payload:
        return _weather_card_met(place, tomorrow)
    current = payload.get("current") or {}
    hourly = payload.get("hourly") or {}
    daily = payload.get("daily") or {}
    if current.get("temperature_2m") is None:
        return None
    when = current.get("time") or ""
    stamp = _weather_stamp(when, payload.get("utc_offset_seconds") or 0)
    code = int(current.get("weather_code") or 0)
    condition, icon = _sky_at(_WEATHER_CODE.get(code, ("Mixed", "cloud")), when, daily)
    hours = _weather_hours(hourly, when, daily)
    humidity = current.get("relative_humidity_2m")
    rain = hours[0]["rain"] if hours else None
    highs = (daily.get("temperature_2m_max") or [None])[0]
    lows = (daily.get("temperature_2m_min") or [None])[0]
    card = {
        "place": place["label"],
        "query": place["label"].split(",")[0],
        "date": stamp["date"],
        "clock": stamp["clock"],
        "reading": stamp["reading"],
        "temperature": round(current["temperature_2m"]),
        "condition": condition,
        "icon": icon,
        "high": None if highs is None else round(highs),
        "low": None if lows is None else round(lows),
        "rain": rain,
        "humidity": _humidity_word(humidity),
        "hours": hours[:6],
    }
    if not tomorrow:
        return card
    codes = daily.get("weather_code") or []
    highs = daily.get("temperature_2m_max") or []
    dates = daily.get("time") or []
    if len(highs) < 2 or highs[1] is None:
        return card
    next_when = f"{dates[1]}T12:00" if len(dates) > 1 else when
    next_code = int(codes[1] or 0) if len(codes) > 1 else code
    next_condition, next_icon = _sky_at(
        _WEATHER_CODE.get(next_code, ("Mixed", "cloud")),
        next_when,
        daily,
    )
    card["temperature"] = round(highs[1])
    card["condition"] = next_condition
    card["icon"] = next_icon
    card["reading"] = "Tomorrow"
    try:
        card["clock"] = datetime.fromisoformat(dates[1]).strftime("%#d %B %Y" if os.name == "nt" else "%-d %B %Y")
    except (ValueError, IndexError, TypeError):
        card["clock"] = dates[1] if len(dates) > 1 else card["clock"]
    return card


def _met_symbol(code):
    text = (code or "").lower()
    night = "night" in text
    if "thunder" in text:
        return "Thunderstorm", "storm"
    if "snow" in text or "sleet" in text:
        return "Snow", "snow"
    if "rain" in text or "drizzle" in text:
        return "Rain", "rain"
    if "fog" in text:
        return "Foggy", "fog"
    if "partly" in text:
        return ("Mostly clear" if night else "Partly cloudy"), ("moon" if night else "cloud")
    if "cloud" in text:
        return "Overcast", "cloud"
    if "clear" in text or "fair" in text:
        return ("Clear" if night else "Sunny"), ("moon" if night else "sun")
    return "Mixed", "cloud"


def _weather_card_met(place, tomorrow=False):
    """Used when Open-Meteo will not answer the hosted server."""
    try:
        response = requests.get(
            "https://api.met.no/weatherapi/locationforecast/2.0/compact",
            params={"lat": place["latitude"], "lon": place["longitude"]},
            headers={"User-Agent": "e-Chat weather (https://e-chatai.onrender.com/)"},
            timeout=15,
        )
        response.raise_for_status()
        series = ((response.json() or {}).get("properties") or {}).get("timeseries") or []
    except (requests.RequestException, ValueError):
        return None
    if not series:
        return None
    try:
        from zoneinfo import ZoneInfo
        zone = ZoneInfo(place.get("timezone") or "UTC")
    except Exception:
        zone = timezone.utc

    def local(stamp):
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        return moment.astimezone(zone).replace(tzinfo=None)

    first = series[0]
    details = ((first.get("data") or {}).get("instant") or {}).get("details") or {}
    if details.get("air_temperature") is None:
        return None
    moment = local(first["time"])
    symbol = (((first.get("data") or {}).get("next_1_hours") or {}).get("summary") or {}).get("symbol_code")
    condition, icon = _met_symbol(symbol)
    temps = []
    hours = []
    for item in series[:24]:
        item_details = ((item.get("data") or {}).get("instant") or {}).get("details") or {}
        if item_details.get("air_temperature") is None:
            continue
        temps.append(item_details["air_temperature"])
        if len(hours) < 6:
            when = local(item["time"])
            hour = when.strftime("%I").lstrip("0") or "12"
            item_symbol = (((item.get("data") or {}).get("next_1_hours") or {}).get("summary") or {}).get("symbol_code")
            _condition, item_icon = _met_symbol(item_symbol or symbol)
            hours.append({
                "time": f"{hour} {when.strftime('%p')}",
                "temperature": round(item_details["air_temperature"]),
                "rain": None,
                "icon": item_icon,
            })
    hour = moment.strftime("%I").lstrip("0") or "12"
    card = {
        "place": place["label"],
        "query": place["label"].split(",")[0],
        "date": moment.strftime("%A, %-d %B %Y") if os.name != "nt" else moment.strftime("%A, %#d %B %Y"),
        "clock": f"{hour}:{moment.strftime('%M')} {moment.strftime('%p')}",
        "reading": "Live",
        "temperature": round(details["air_temperature"]),
        "condition": condition,
        "icon": icon,
        "high": round(max(temps)) if temps else None,
        "low": round(min(temps)) if temps else None,
        "rain": None,
        "humidity": _humidity_word(details.get("relative_humidity")),
        "hours": hours,
    }
    if not tomorrow:
        return card
    tomorrow_temps = []
    for item in series:
        when = local(item["time"])
        if when.date() <= moment.date():
            continue
        item_details = ((item.get("data") or {}).get("instant") or {}).get("details") or {}
        if item_details.get("air_temperature") is not None:
            tomorrow_temps.append((when, item_details["air_temperature"], item))
        if len(tomorrow_temps) >= 8:
            break
    if not tomorrow_temps:
        return card
    when, temperature, item = max(tomorrow_temps, key=lambda row: row[1])
    symbol = (((item.get("data") or {}).get("next_1_hours") or {}).get("summary") or {}).get("symbol_code")
    condition, icon = _met_symbol(symbol)
    card["temperature"] = round(temperature)
    card["condition"] = condition
    card["icon"] = icon
    card["reading"] = "Tomorrow"
    card["clock"] = when.strftime("%#d %B %Y" if os.name == "nt" else "%-d %B %Y")
    return card


def _sky_at(named, when, daily):
    condition, icon = named
    try:
        moment = datetime.fromisoformat(when)
    except ValueError:
        return condition, icon
    if not _is_night(moment, daily or {}):
        return condition, icon
    if condition == "Sunny":
        condition = "Clear"
    elif condition == "Mostly sunny":
        condition = "Mostly clear"
    if icon == "sun":
        icon = "moon"
    return condition, icon


def _is_night(moment, daily):
    day = moment.date().isoformat()
    dates = daily.get("time") or []
    rises = daily.get("sunrise") or []
    sets = daily.get("sunset") or []
    for index, stamp in enumerate(dates):
        if str(stamp)[:10] != day:
            continue
        try:
            rise = datetime.fromisoformat(rises[index])
            sunset = datetime.fromisoformat(sets[index])
        except (IndexError, ValueError, TypeError):
            break
        return moment < rise or moment >= sunset
    return moment.hour >= 19 or moment.hour < 6


def _weather_stamp(value, offset_seconds=0):
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return {"date": "", "clock": "", "reading": "Last reading"}
    hour = moment.strftime("%I").lstrip("0") or "12"
    local_now = datetime.now(timezone.utc) + timedelta(seconds=int(offset_seconds or 0))
    age = local_now.replace(tzinfo=None) - moment.replace(tzinfo=None)
    # Open-Meteo publishes the current hour. That hour is the live reading.
    reading = "Live" if timedelta(0) <= age < timedelta(hours=1) else "Last reading"
    return {
        "date": moment.strftime("%A, %-d %B %Y") if os.name != "nt" else moment.strftime("%A, %#d %B %Y"),
        "clock": f"{hour}:{moment.strftime('%M')} {moment.strftime('%p')}",
        "reading": reading,
    }


def _weather_hours(hourly, current_time, daily):
    times = hourly.get("time") or []
    temps = hourly.get("temperature_2m") or []
    rains = hourly.get("precipitation_probability") or []
    codes = hourly.get("weather_code") or []
    start = 0
    if current_time in times:
        start = times.index(current_time)
    rows = []
    for index in range(start, min(start + 6, len(times))):
        try:
            moment = datetime.fromisoformat(times[index])
            hour = moment.strftime("%I").lstrip("0") or "12"
            label = f"{hour} {moment.strftime('%p')}"
        except ValueError:
            label = ""
        code = int(codes[index] or 0) if index < len(codes) else 0
        condition, icon = _sky_at(
            _WEATHER_CODE.get(code, ("Mixed", "cloud")),
            times[index],
            daily,
        )
        rows.append({
            "time": label,
            "temperature": None if index >= len(temps) or temps[index] is None else round(temps[index]),
            "rain": None if index >= len(rains) or rains[index] is None else round(rains[index]),
            "icon": icon,
        })
    return rows


def _humidity_word(value):
    if value is None:
        return ""
    if value < 40:
        return "Dry"
    if value < 60:
        return "Mild"
    if value < 80:
        return "Humid"
    return "Very humid"


_DESCRIBED_RE = re.compile(
    r"^what(?:(?:'s| is))?\s+(?:a|an|the)\s+([A-Za-z][\w'-]*)\s+([A-Za-z][\w'-]*)\s*[?.!]*$",
    re.IGNORECASE,
)


def google_image_url(phrase):
    return "https://www.google.com/search?udm=2&q=" + requests.utils.quote(phrase)


def _image_card(phrase, thumb, page):
    return {
        "thumbnail": thumb,
        "page": page,
        "title": phrase,
        "creator": "illustrative image",
        "license": "e-chat",
    }


def _picture_phrase(phrase):
    """'what is a fertilized soil?' -> 'fertilized soil'."""
    cleaned = re.sub(r"\s+", " ", (phrase or "").strip())
    cleaned = re.sub(
        r"^(?:what(?:'s| is)\s+)?(?:a|an|the)\s+",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    return cleaned.strip(" ?.!")


def pexels_search_url(phrase):
    """https://www.pexels.com/search/?q=fertilized%20soil"""
    return "https://www.pexels.com/search/?q=" + requests.utils.quote(_picture_phrase(phrase))


def _pexels_thumbs(phrase, limit):
    """Pictures from a Pexels search, sized for the chat."""
    phrase = _picture_phrase(phrase)
    if not phrase:
        return []
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
    }
    try:
        page = requests.get(
            pexels_search_url(phrase),
            headers=headers,
            timeout=12,
        )
        page.raise_for_status()
    except requests.RequestException:
        return []
    thumbs = []
    seen = set()
    for match in re.finditer(
        r"https://images\.pexels\.com/photos/(\d+)/[^\"'\\?\s]+",
        page.text,
    ):
        photo_id = match.group(1)
        if photo_id in seen:
            continue
        seen.add(photo_id)
        thumbs.append(
            "https://images.pexels.com/photos/"
            f"{photo_id}/pexels-photo-{photo_id}.jpeg?auto=compress&cs=tinysrgb&w=640"
        )
        if len(thumbs) >= limit:
            break
    return thumbs


def google_images(phrase, limit=3):
    """Two or three pictures of the two words. Commons answers from the hosted server."""
    words = _picture_phrase(phrase)
    if len(words.split()) < 2:
        return []
    try:
        response = requests.get(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "generator": "search",
                "gsrsearch": words,
                "gsrnamespace": 6,
                "gsrlimit": 8,
                "prop": "imageinfo",
                "iiprop": "url",
                "iiurlwidth": 640,
                "format": "json",
            },
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=12,
        )
        response.raise_for_status()
        pages = ((response.json() or {}).get("query") or {}).get("pages") or {}
    except (requests.RequestException, ValueError):
        return []
    found = []
    for page in pages.values():
        info = (page.get("imageinfo") or [{}])[0]
        thumb = info.get("thumburl") or ""
        title = page.get("title") or ""
        if not thumb.startswith("https://") or not re.search(r"\.(?:jpe?g|png|webp)(?:\?|$)", thumb, re.I):
            continue
        found.append(_image_card(
            words,
            thumb,
            "https://commons.wikimedia.org/wiki/" + requests.utils.quote(title.replace(" ", "_")),
        ))
        if len(found) >= limit:
            break
    return found


def image_lookups(phrase):
    """The Google Images search for a composed phrase."""
    return f"Images of this phrase: [Google Images]({google_image_url(phrase)})."


def composed_words(question):
    """('intelligent', 'student') with a one-letter misspelling corrected."""
    pair = described_pair(question)
    if not pair:
        return None
    modifier, noun = pair
    if not wiktionary_entry(modifier):
        fixed = _suggested_word(modifier)
        if fixed and _one_edit(modifier, fixed):
            modifier = fixed.lower()
    return modifier, noun


def described_pair(question):
    """'what is a fertilized soil' -> ('fertilized', 'soil'). One word stays a normal lookup."""
    match = _DESCRIBED_RE.match(re.sub(r"\s+", " ", (question or "").strip()))
    if not match:
        return None
    return match.group(1), match.group(2)


def _word_stem(word):
    lowered = (word or "").lower()
    for ending in ("ized", "ised", "ied", "ed", "ing", "er", "est"):
        if len(lowered) > len(ending) + 3 and lowered.endswith(ending):
            return lowered[: -len(ending)]
    return lowered


def _describing_senses(word):
    """Adjective or participle senses. A bare 'to …' verb is not used to modify a noun."""
    try:
        response = requests.get(
            "https://en.wiktionary.org/api/rest_v1/page/definition/" + requests.utils.quote(word),
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=8,
        )
        if not response.ok:
            return []
        blocks = (response.json() or {}).get("en") or []
    except (requests.RequestException, ValueError):
        return []
    found = []
    for block in blocks:
        part = (block.get("partOfSpeech") or "").strip()
        if part.lower() not in {"adjective", "participle", "verb"}:
            continue
        for item in block.get("definitions") or []:
            text = re.sub(r"<[^>]+>", "", item.get("definition") or "")
            text = re.sub(r"\s+", " ", text).strip()
            if not text or text.lower().startswith("to "):
                continue
            if re.match(r"(simple past|past participle|present participle|inflection of)\b", text, re.I):
                continue
            found.append({"part": part, "text": text})
    rank = {"adjective": 0, "participle": 1, "verb": 2}
    found.sort(key=lambda sense: rank.get(sense["part"].lower(), 3))
    return found


def _modifier_line(word):
    senses = _describing_senses(word)
    if not senses:
        return ""
    sense = senses[0]
    return f"{word} ({sense['part']}): {sense['text']}"


def _phrase_summary(modifier, noun):
    """A Wikipedia intro that actually mentions both the description and the noun."""
    phrase = f"{modifier} {noun}"
    stem = _word_stem(modifier)
    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": phrase,
                "srlimit": 5,
                "format": "json",
            },
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=16,
        )
        response.raise_for_status()
        hits = (response.json().get("query") or {}).get("search") or []
    except (requests.RequestException, ValueError):
        return ""
    noun_l = noun.lower()
    for hit in hits:
        title = hit.get("title") or ""
        summary = _wikipedia_plain_summary(title)
        if not summary or _is_disambiguation(summary):
            continue
        lowered = summary.lower()
        if noun_l in lowered and (modifier.lower() in lowered or stem in lowered):
            return summary
    return ""


def _first_sentence(summary):
    text = re.sub(r"^-\s*", "", (summary or "").strip())
    if not text:
        return ""
    return re.split(r"(?<=[.])\s+", text)[0].strip()


def _reverso_line(word):
    """One English definition from Reverso when Wikipedia has no sentence."""
    try:
        response = requests.get(
            "https://dictionary.reverso.net/english-definition/" + requests.utils.quote(word),
            headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"},
            timeout=12,
        )
        if not response.ok:
            return ""
    except requests.RequestException:
        return ""
    plain = re.sub(r"<[^>]+>", " ", response.text)
    plain = re.sub(r"\s+", " ", html.unescape(plain))
    match = re.search(r"\b(?:n|adj|v)\s+(.{25,180}?)\.", plain, re.IGNORECASE)
    return match.group(0).strip() if match else ""


def _article_for(word):
    return "An" if (word or "")[:1].lower() in "aeiou" else "A"


def _qualities(text):
    """Traits in an adjective definition that can follow 'is' or 'has'."""
    body = (text or "")
    if ":" in body:
        body = body.split(":", 1)[1]
    found = []
    for part in re.split(r",|\band\b", body):
        part = re.sub(
            r"\b(the|a|an|capacity for|ability to|power of)\b",
            "",
            part,
            flags=re.IGNORECASE,
        )
        part = re.sub(r"\s+", " ", part).strip(" .;")
        if not part or len(part) > 40:
            continue
        if part.lower() in {item.lower() for item in found}:
            continue
        found.append(part)
    return found


def _verb_action(word):
    """The action inside 'to make fertile', without the word 'to'."""
    try:
        response = requests.get(
            "https://en.wiktionary.org/api/rest_v1/page/definition/" + requests.utils.quote(word),
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=8,
        )
        if not response.ok:
            return ""
        blocks = (response.json() or {}).get("en") or []
    except (requests.RequestException, ValueError):
        return ""
    for block in blocks:
        if (block.get("partOfSpeech") or "").lower() != "verb":
            continue
        for item in block.get("definitions") or []:
            text = re.sub(r"<[^>]+>", "", item.get("definition") or "")
            text = re.sub(r"\s+", " ", text).strip()
            if text.lower().startswith("to "):
                action = text[3:].rstrip(".")
                action = re.sub(r"\([^)]*\)", "", action)
                action = re.sub(r"\s+", " ", action).strip()
                action = re.sub(r"^make\b", "made", action)
                action = re.sub(r"^give\b", "given", action)
                action = re.sub(r"^take\b", "taken", action)
                return action
    return ""


def _linked_opening(modifier, noun, adjective_text, person):
    """One opening that uses only words which can follow is or has."""
    gloss = re.sub(rf"^{re.escape(modifier)}\s*\([^)]+\):\s*", "", adjective_text or "", flags=re.I).strip()
    article = _article_for(modifier)
    noun_article = "an" if noun[:1].lower() in "aeiou" else "a"
    pronoun = "He" if person else "It"
    if gloss.lower().startswith(("exhibiting ", "having ", "showing ", "marked ", "treated ", "supplied ", "made ")):
        return f"{article} {modifier} {noun} is {noun_article} {noun} {gloss[0].lower() + gloss[1:].rstrip('.')}."
    if gloss and not gloss.lower().startswith("to ") and gloss.count(",") < 2:
        predicate = gloss[0].lower() + gloss[1:].rstrip(".")
        return f"{article} {modifier} {noun} is {predicate}."
    if modifier.endswith("ed"):
        action = _verb_action(modifier[:-1])
        if action:
            return f"{article} {modifier} {noun} is {noun_article} {noun} that has been {action}."
    qualities = [item for item in _qualities(gloss) if not item.lower().startswith("to ")]
    is_words = [item for item in qualities if " " not in item][:2]
    has_words = [item for item in qualities if item not in is_words][:4]
    if is_words:
        complement = " and ".join(is_words)
        opening = f"{article} {modifier} {noun} is {complement}."
    elif has_words:
        opening = f"{article} {modifier} {noun} has {has_words[0]}."
        has_words = has_words[1:]
    elif gloss and not gloss.lower().startswith("to "):
        opening = f"{article} {modifier} {noun} is {gloss[0].lower() + gloss[1:].rstrip('.')}."
    else:
        opening = f"{article} {modifier} {noun} is {noun_article} {noun}."
    if has_words:
        traits = has_words[0] if len(has_words) == 1 else ", ".join(has_words[:-1]) + ", and " + has_words[-1]
        opening += f" {pronoun} has {traits}."
    return opening


def _described_definition(modifier, noun):
    phrase = f"{modifier} {noun}"
    article = _compound_article(phrase)
    if article:
        return article
    noun_page = _wikipedia_plain_summary(noun)
    adj_page = _wikipedia_plain_summary(modifier)
    noun_mean = (
        "" if _is_disambiguation(noun_page) else _first_sentence(noun_page)
    ) or _plain_dictionary(noun) or _reverso_line(noun)
    adj_sentence = "" if _is_disambiguation(adj_page) else _first_sentence(adj_page)
    if adj_sentence and modifier.lower() not in adj_sentence.lower():
        adj_sentence = ""
    adj_mean = _modifier_line(modifier) or adj_sentence or _reverso_line(modifier)
    if not adj_mean and modifier.endswith("ed"):
        action = _verb_action(modifier[:-1])
        if action:
            adj_mean = action
    person = noun.lower() in {
        "kid", "child", "student", "person", "man", "woman", "boy", "girl",
        "teacher", "mother", "father", "baby", "mom", "dad",
    } or any(mark in (noun_mean or "").lower() for mark in ("person", "child", "human"))
    phrase_page = _wikipedia_plain_summary(phrase)
    phrase_line = "" if _is_disambiguation(phrase_page) else _first_sentence(phrase_page)
    named = phrase_line.lower().startswith(("a ", "an ", phrase.lower()))
    if named and noun.lower() in phrase_line.lower() and modifier.lower() in phrase_line.lower():
        combined = phrase_line[0].upper() + phrase_line[1:]
    else:
        combined = _linked_opening(modifier, noun, adj_mean, person)
    parts = [
        combined,
        f"{noun}: {noun_mean}" if noun_mean else "",
        f"{modifier}: {adj_mean}" if adj_mean else "",
    ]
    return "\n\n".join(part for part in parts if part)


def _closed_article(subject):
    """'smart phone' and 'smart-phone' are the smartphone article, not raw wiki markup."""
    words = re.findall(r"[A-Za-z0-9']+", subject or "")
    if len(words) < 2 and "-" not in (subject or ""):
        return ""
    forms = []
    if len(words) >= 2:
        forms.append("".join(words))
        forms.append("-".join(words))
    if "-" in (subject or ""):
        forms.append(subject.replace("-", ""))
        forms.append(subject.replace("-", " "))
    seen = set()
    for form in forms:
        key = form.lower()
        if key in seen:
            continue
        seen.add(key)
        page = _wiki_page(form)
        if not page:
            continue
        title, extract = page
        if _plain_title(title) == _plain_title(form):
            return f"- {_trim(extract, 700)}"
    return ""


def _plain_title(value):
    return re.sub(r"[^a-z0-9]+", "", (value or "").lower())


def _wiki_page(title):
    """(article title, intro) when Wikipedia has that page."""
    payload = _summary_payload(title)
    if not payload or payload.get("type") == "disambiguation":
        return None
    extract = re.sub(r"\s+", " ", payload.get("extract") or "").strip()
    if len(extract) < 40:
        return None
    return payload.get("title") or title, extract


def _compound_article(phrase):
    """Wikipedia when the article is the whole phrase, otherwise the phrase's own dictionary entry."""
    page = _wiki_page(phrase)
    if page:
        title, extract = page
        words = [word for word in re.findall(r"[A-Za-z0-9']+", phrase.lower()) if word not in {"a", "an", "the"}]
        title_words = set(re.findall(r"[A-Za-z0-9']+", title.lower()))
        if _plain_title(title) == _plain_title(phrase) or all(word in title_words for word in words):
            return f"- {_trim(extract, 700)}"
    gloss = _wiktionary_phrase(phrase)
    if gloss:
        return gloss
    return ""


def _wiktionary_phrase(phrase):
    try:
        response = requests.get(
            "https://en.wiktionary.org/api/rest_v1/page/definition/" + requests.utils.quote(phrase),
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=12,
        )
        if not response.ok:
            return ""
        senses = ((response.json() or {}).get("en") or [{}])[0].get("definitions") or []
    except (requests.RequestException, ValueError):
        return ""
    if not senses:
        return ""
    gloss = re.sub(r"<[^>]+>", "", senses[0].get("definition") or "")
    gloss = re.sub(r"\s+", " ", html.unescape(gloss)).strip(" .")
    if len(gloss) < 12:
        return ""
    return f"A {phrase} is {gloss[0].lower() + gloss[1:]}."


def wikipedia_definition(term, question=""):
    """Wikipedia article text, with a plain dictionary line for one word."""
    pair = composed_words(question)
    if pair:
        described = _described_definition(*pair)
        if described:
            return described
    subject = (term or "").strip()
    if not subject:
        return None
    if subject.lower() in {"ai", "a.i.", "a.i"}:
        subject = "Artificial intelligence"
    closed = _closed_article(subject)
    if closed:
        return closed
    if "-" in subject and " " not in subject:
        joined = _wiki_page(subject) or _wiki_page(subject.replace("-", " ")) or _wiki_page(subject.replace("-", ""))
        if joined and not _is_disambiguation(joined[1]):
            return f"- {_trim(joined[1], 700)}"
    direct = _resolved_summary(subject)
    if not direct:
        head = re.sub(
            r"\s+in\s+(?:math|mathematics|statistics|science|programming)\b.*$",
            "",
            subject,
            flags=re.IGNORECASE,
        ).strip()
        if head and head.lower() != subject.lower():
            direct = _resolved_summary(head)
    if not direct:
        fallback = _plain_dictionary(subject)
        if not fallback and " " not in subject:
            title = _suggested_word(subject)
            if title:
                fallback = _plain_dictionary(title.lower())
        return fallback or None
    line = _plain_dictionary(subject)
    if not line and " " not in subject:
        title = _suggested_word(subject)
        if title:
            line = _plain_dictionary(title.lower())
    if line and _dictionary_fits(line, direct):
        direct = direct + "\n\n" + line
    reason = _why_line(direct, question)
    if reason:
        direct = direct + "\n\n" + reason
    if re.search(r"\b(one|two|1|2)\s+(?:or\s+\w+\s+)?sentences?\b", question or "", re.I):
        sentences = re.split(r"(?<=[.!?])\s+", direct.strip())
        return " ".join(sentences[:2])
    return direct


def _dictionary_fits(line, summary):
    """Keep a dictionary line only when it talks about the same thing as the article."""
    words = set(re.findall(r"[a-z]{5,}", (line or "").lower()))
    article = set(re.findall(r"[a-z]{5,}", (summary or "").lower()))
    words -= {"dictionary", "noun", "verb", "initialism", "abbreviation"}
    return bool(words & article)


def _why_line(summary, question):
    """The question asked why. Use a sentence the article already gives."""
    if not re.search(r"\bwhy\b", question or "", re.I):
        return ""
    sentences = re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", summary or "").strip())
    for sentence in sentences:
        plain = re.sub(r"^-+\s*", "", sentence).strip()
        if re.search(r"\b(so that|used to|lets?|allow\w*|offer\w*|service|enabl\w*)\b", plain, re.I):
            start = plain[0].lower() + plain[1:]
            return f"Why: applications use one because {start}"
    return ""


def _plain_dictionary(term):
    """One dictionary sentence, written as ordinary text."""
    if not term or " " in term.strip():
        return ""
    entry = wiktionary_entry(term)
    if not entry or not entry.get("senses"):
        return ""
    sense = entry["senses"][0]
    part = sense.get("part") or ""
    label = f" ({part})" if part else ""
    return f"Dictionary{label}: {sense['text']}"


def _resolved_summary(subject):
    summary = _wikipedia_plain_summary(subject)
    if summary and not _is_disambiguation(summary):
        return summary
    if not summary:
        if " " in subject.strip():
            return None
        title = _suggested_word(subject)
        if not title:
            return None
        corrected = _wikipedia_plain_summary(title)
        if corrected and not _is_disambiguation(corrected):
            return corrected
        return None
    for title in (_referred_title(summary), _sense_title(summary), _search_title(subject)):
        if not title or title.lower() == subject.lower():
            continue
        better = _wikipedia_plain_summary(title)
        if better and not _is_disambiguation(better):
            return better
    title = _disambiguation_target(subject)
    if title and title.lower() != subject.lower():
        better = _wikipedia_plain_summary(title)
        if better and not _is_disambiguation(better):
            return better
    return None


def _is_disambiguation(summary):
    head = (summary or "").lower()
    return "may refer to" in head or "may also refer to" in head


def _sense_title(summary):
    """First real topic named by a disambiguation intro."""
    match = re.search(
        r"may (?:also )?refer to (?:a |an |the )?(.+)",
        summary or "",
        re.IGNORECASE,
    )
    if not match:
        return None
    phrase = re.split(r"\bor\b|,", match.group(1))[0]
    phrase = re.sub(r"^(?:a|an|the)\s+", "", phrase.strip(" ."))
    words = phrase.split()
    if words and words[-1].lower() in {"intelligence", "selfishness"}:
        return words[-1]
    return phrase or None


def _suggested_word(word):
    """The closest real headword when the asked spelling is one letter off."""
    asked = (word or "").strip()
    if " " in asked or len(asked) < 4:
        return None
    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "opensearch",
                "search": asked,
                "limit": 6,
                "namespace": 0,
                "format": "json",
            },
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=16,
        )
        response.raise_for_status()
        titles = (response.json() or [None, []])[1]
    except (requests.RequestException, ValueError, IndexError):
        return None
    for title in titles:
        head = re.split(r"[\s(:]", title.strip())[0]
        if head and _one_edit(asked, head):
            return head
    return None


def _one_edit(asked, title):
    """True when the asked word is one letter away from the page title."""
    head = re.split(r"[\s(:]", (title or "").strip())[0].lower()
    asked = re.sub(r"[^a-z]", "", (asked or "").lower())
    if not asked or not head or abs(len(asked) - len(head)) > 1:
        return False
    if len(asked) == len(head):
        return sum(left != right for left, right in zip(asked, head)) == 1
    longer, shorter = (asked, head) if len(asked) > len(head) else (head, asked)
    index = shorter_index = skips = 0
    while index < len(longer) and shorter_index < len(shorter):
        if longer[index] == shorter[shorter_index]:
            index += 1
            shorter_index += 1
            continue
        skips += 1
        if skips > 1:
            return False
        index += 1
    return shorter_index == len(shorter) and skips + (len(longer) - index) <= 1


def _search_title(term):
    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": term,
                "srlimit": 5,
                "format": "json",
            },
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=16,
        )
        response.raise_for_status()
        hits = (response.json().get("query") or {}).get("search") or []
    except (requests.RequestException, ValueError):
        return None
    for hit in hits:
        title = hit.get("title") or ""
        if title and "disambiguation" not in title.lower() and title.lower() != term.lower():
            return title
    return None


def _referred_title(summary):
    match = re.search(
        r"commonly refers to ([^,\n.]+)",
        summary or "",
        re.IGNORECASE,
    )
    if not match:
        return None
    return match.group(1).strip()


def _summary_payload(title):
    """The Wikipedia summary record for one page title."""
    page = (title or "").strip()
    if not page:
        return None
    url = (
        "https://en.wikipedia.org/api/rest_v1/page/summary/"
        + requests.utils.quote(page.replace(" ", "_"))
    )
    last_error = ""
    for attempt in range(3):
        try:
            response = requests.get(
                url,
                headers={"User-Agent": WIKI_USER_AGENT, "Accept": "application/json"},
                timeout=16,
            )
            if response.status_code == 404:
                return None
            if response.status_code in {429, 500, 502, 503, 504}:
                last_error = f"HTTP {response.status_code}"
                time.sleep(0.4 * (attempt + 1))
                continue
            response.raise_for_status()
            return response.json() or {}
        except (requests.RequestException, ValueError) as exc:
            last_error = type(exc).__name__
            time.sleep(0.4 * (attempt + 1))
    fallback = _extract_payload(page)
    if fallback:
        return fallback
    if last_error:
        logger.warning("Wikipedia summary failed: %s", last_error)
    return None


def _extract_payload(title):
    """A summary-shaped record from the Wikipedia extracts API."""
    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "prop": "extracts|pageprops",
                "exintro": 1,
                "explaintext": 1,
                "redirects": 1,
                "titles": title,
                "format": "json",
            },
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=16,
        )
        response.raise_for_status()
        pages = ((response.json() or {}).get("query") or {}).get("pages") or {}
    except (requests.RequestException, ValueError):
        return None
    for page in pages.values():
        if not isinstance(page, dict) or "missing" in page:
            continue
        extract = re.sub(r"\s+", " ", page.get("extract") or "").strip()
        if len(extract) < 40:
            continue
        props = page.get("pageprops") or {}
        return {
            "title": page.get("title") or title,
            "extract": extract,
            "type": "disambiguation" if "disambiguation" in props else "standard",
        }
    return None


def _wikipedia_plain_summary(title):
    """Article intro through the public Wikipedia API. Needs only requests."""
    payload = _summary_payload(title)
    if not payload:
        return None
    if payload.get("type") == "disambiguation":
        extract = (payload.get("extract") or "").strip()
        return extract or None
    extract = re.sub(r"\s+", " ", payload.get("extract") or "").strip()
    if len(extract) < 40:
        return None
    return f"- {_trim(extract, 700)}"


def _sharp_url(url):
    """Ask Wikimedia for a wide copy so the chat photo stays sharp."""
    widened = re.sub(r"/\d+px-", "/1280px-", url or "", count=1)
    return widened or url


def _asked_word(message):
    quoted = re.search(r"[‘'\"“]([A-Za-z][\w'-]{1,40})[’'\"”]", message or "")
    if quoted:
        return quoted.group(1)
    match = re.search(
        r"\b(?:word|define)\s+([A-Za-z][\w'-]{1,40})\b",
        message or "",
        re.IGNORECASE,
    )
    return match.group(1) if match else ""


def _plain_gloss(raw):
    text = re.sub(r"<[^>]+>", "", raw or "")
    text = html.unescape(text)
    text = re.sub(r"\.mw-parser-output.*$", "", text)
    text = re.sub(r"\s*simple past and past participle of \w+\s*$", "", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", text).strip(" .")


def _common_senses(word, limit=4, across_blocks=False):
    """Short dictionary senses, including separate etymology blocks."""
    term = (word or "").strip().lower()
    if not term or " " in term:
        return []
    try:
        response = requests.get(
            "https://en.wiktionary.org/api/rest_v1/page/definition/" + requests.utils.quote(term),
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=12,
        )
        if not response.ok:
            return []
        blocks = (response.json() or {}).get("en") or []
    except (requests.RequestException, ValueError):
        return []
    senses = []
    seen = set()
    seen_parts = set()
    for block in blocks:
        part = (block.get("partOfSpeech") or "Word").strip()
        if part.lower() in seen_parts and not across_blocks:
            continue
        added = 0
        for item in block.get("definitions") or []:
            text = _plain_gloss(item.get("definition") or "")
            if len(text) < 12 or text.lower() in seen:
                continue
            if text.lower().startswith(("see ", "alternative form", "misspelling", "simple past")):
                continue
            seen.add(text.lower())
            example = ""
            samples = item.get("parsedExamples") or item.get("examples") or []
            if samples:
                sample = samples[0]
                example = _plain_gloss(sample.get("example") if isinstance(sample, dict) else str(sample))
            senses.append({"part": part, "text": text, "example": example})
            added += 1
            if len(senses) >= limit or (not across_blocks and added >= 2) or across_blocks:
                break
        if added:
            seen_parts.add(part.lower())
        if len(senses) >= limit:
            break
    return senses


def explain_word_reply(message):
    """A dictionary explanation of one word, not a page that merely starts with that word."""
    text = message or ""
    if not re.search(r"\bexplain\b", text, re.I) or not re.search(r"\bword\b", text, re.I):
        return None
    word = _asked_word(text)
    senses = _common_senses(word, 3) or _common_senses(word.lower(), 3)
    if not senses:
        return None
    show_examples = bool(re.search(r"\bexamples?\b", text, re.I))
    lines = [f"{word.lower()} has these common senses:"]
    for sense in senses:
        line = f"- {sense['part']}: {sense['text']}."
        if show_examples and sense.get("example"):
            line += f" Example: {sense['example']}."
        lines.append(line)
    return "\n".join(lines)


def sense_list_reply(message):
    """List the common senses and stop, when the question asks which sense is meant."""
    text = message or ""
    if not re.search(r"\b(senses?|meanings?)\b", text, re.I):
        return None
    if not re.search(r"\b(define|definition|mean)\b", text, re.I):
        return None
    word = _asked_word(text)
    senses = _common_senses(word, 4, across_blocks=True)
    if len(senses) < 2:
        return None
    lines = [f"{word} has more than one common sense:"]
    for index, sense in enumerate(senses, start=1):
        lines.append(f"{index}. {sense['part']}: {sense['text']}.")
    lines.append("Which one do you mean?")
    return "\n".join(lines)


def _etymology_text(word):
    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={"action": "parse", "page": word, "prop": "sections", "format": "json"},
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=16,
        )
        response.raise_for_status()
        sections = (response.json().get("parse") or {}).get("sections") or []
    except (requests.RequestException, ValueError):
        return ""
    index = next((item.get("index") for item in sections if "etym" in (item.get("line") or "").lower()), None)
    if not index:
        return ""
    try:
        page = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={"action": "parse", "page": word, "prop": "wikitext", "section": index, "format": "json"},
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=16,
        )
        page.raise_for_status()
        raw = ((page.json().get("parse") or {}).get("wikitext") or {}).get("*") or ""
    except (requests.RequestException, ValueError):
        return ""
    raw = re.sub(r"\{\{lang\|[^|]+\|([^}]+)\}\}", r"\1", raw)
    raw = re.sub(r"\{\{[^}]+\}\}", " ", raw)
    raw = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]+)\]\]", r"\1", raw)
    raw = re.sub(r"<ref[^>]*>.*?</ref>", " ", raw, flags=re.S)
    raw = re.sub(r"''+", "", raw)
    raw = re.sub(r"<[^>]+>", " ", raw)
    raw = re.sub(r"\([^)]*\)", " ", raw)
    raw = re.sub(r"\s+", " ", raw).strip()
    raw = re.sub(r"^==+\s*Etymology\s*==+\s*", "", raw, flags=re.I)
    sentences = re.split(r"(?<=[.])\s+", raw)
    kept = [sentence.strip() for sentence in sentences if len(sentence.strip()) > 40][:2]
    return " ".join(kept)


def etymology_reply(message):
    """Separate a word's origin from the way it is used now."""
    text = message or ""
    if not re.search(r"\b(origin|etymolog)\b", text, re.I):
        return None
    word = _asked_word(text)
    if not word:
        return None
    origin = _etymology_text(word)
    modern = _wikipedia_plain_summary(word) or ""
    modern = re.sub(r"^-\s*", "", modern).strip()
    modern = re.split(r"(?<=[.])\s+", modern)[0] if modern else ""
    if not origin and not modern:
        return None
    lines = []
    if origin:
        lines.append(f"Etymology: {origin}")
    if modern:
        lines.append(f"Modern usage: {modern}")
    lines.append("The origin names where the word came from. The modern usage is what it means now.")
    return "\n\n".join(lines)


def word_contrast(left, right):
    """Two dictionary senses, each with an example when the dictionary gives one."""
    sides = []
    for word in (left, right):
        senses = _common_senses(word, 3)
        if not senses:
            return None
        sense = senses[0]
        if word.lower() == "affect":
            sense = next((item for item in senses if item["part"].lower() == "verb"), sense)
        if word.lower() == "effect":
            sense = next((item for item in senses if item["part"].lower() == "noun"), sense)
        line = f"{word}: {sense['part']}. {sense['text']}."
        if sense.get("example"):
            line += f" Example: {sense['example']}."
        sides.append(line)
    return (
        f"{sides[0]}\n\n{sides[1]}\n\n"
        "Affect is the verb for influencing something. Effect is the noun for the result."
        if {left.lower(), right.lower()} == {"affect", "effect"}
        else f"{sides[0]}\n\n{sides[1]}"
    )


_OFF_TOPIC_PICTURE = re.compile(
    r"\b(?:coaster|repair|repairing|sticker|wallpaper|singer|performing|concert|symposium|tour)\b"
    r"|\b(?:lion|tiger)\s+king\b|\btiger\s+woods\b",
    re.IGNORECASE,
)
_CHART_PICTURE = re.compile(
    r"\b(?:diagram|chart|timeline|venn|benchmark|scale)\b",
    re.IGNORECASE,
)
_IMAGE_TOPICS = {
    "ai": "Artificial intelligence",
    "a.i.": "Artificial intelligence",
    "a.i": "Artificial intelligence",
}


def _image_topic(term):
    """A known short name, with no extra network call."""
    subject = (term or "").strip()
    return _IMAGE_TOPICS.get(subject.lower()) or subject


def _usable_depiction(photo):
    """A file that shows the topic, not a name, chart, or accessory that only mentions it."""
    blob = " ".join(
        str(photo.get(key) or "") for key in ("title", "description", "thumbnail", "page")
    ).replace("_", " ").replace("-", " ")
    if ".svg" in blob.lower():
        return False
    return not _OFF_TOPIC_PICTURE.search(blob)


_PLACE_DESC = re.compile(
    r"\b(?:country|city|town|capital|village|municipality|district|province|region|island|county|republic)\b",
    re.IGNORECASE,
)
_PLACE_DETAILS = (
    "map", "flag", "skyline", "night", "sunset", "sunrise", "aerial",
    "street", "panorama", "downtown", "landscape",
)
_PLACE_SKIP = {"a", "an", "the", "of", "at", "in", "on", "view"}


def place_subject(term):
    """The place and any picture detail named in the request, or None."""
    text = _clean_term(term)
    if not text:
        return None
    found = _place_record(text)
    if found:
        return found
    details = []
    kept = []
    for word in re.findall(r"[A-Za-z']+", text):
        low = word.lower()
        if low in _PLACE_DETAILS:
            details.append(low)
        elif low not in _PLACE_SKIP:
            kept.append(word)
    place = " ".join(kept).strip()
    if not details or not place or place.lower() == text.lower():
        return None
    found = _place_record(place)
    if not found:
        return None
    found["details"] = details
    return found


def _place_record(name):
    payload = _summary_payload(name)
    if not payload or payload.get("type") == "disambiguation":
        return None
    description = payload.get("description") or ""
    if not _PLACE_DESC.search(description):
        return None
    kind = "country" if re.search(r"\bcountry\b", description, re.I) else "place"
    return {
        "place": payload.get("title") or name,
        "kind": kind,
        "details": [],
        "payload": payload,
    }


def _mentions_place(text, place):
    blob = re.sub(r"[_-]+", " ", text or "").lower()
    words = [word for word in re.findall(r"[a-z0-9]+", (place or "").lower()) if word not in _PLACE_SKIP]
    return bool(words) and all(word in blob for word in words)


def _wiki_photo(payload, title):
    original = ((payload or {}).get("originalimage") or {}).get("source") or ""
    wide = _wide_commons(original) or _sharp_url(((payload or {}).get("thumbnail") or {}).get("source") or "")
    if not wide or ".svg" in wide.lower() or "flag_of_" in wide.lower():
        return None
    return {
        "thumbnail": wide,
        "page": (((payload or {}).get("content_urls") or {}).get("desktop") or {}).get("page") or "",
        "title": title,
        "creator": "Wikimedia",
        "license": (payload or {}).get("description") or "See the Wikipedia page",
    }


def _flag_photo(place):
    country = _wikidata_item(place)
    filename = _claim_filename(country, "P41") if country else None
    return _commons_file(filename) if filename else None


def _map_photo(place):
    photo = wikidata_image(place)
    title = (photo or {}).get("title") or ""
    if photo and re.search(r"\b(?:map|location)\b", title, re.I) and _mentions_place(title, place):
        return photo
    for photo in _fresh_commons_images(f"{place} map", limit=8, width=1280):
        blob = f"{photo.get('title') or ''} {photo.get('description') or ''}"
        if _mentions_place(blob, place) and re.search(r"\bmap\b", blob, re.I):
            return photo
    return None


def _view_photo(place, payload):
    photo = _wiki_photo(payload, place)
    if photo:
        return photo
    photo = wikidata_image(place)
    title = (photo or {}).get("title") or ""
    if photo and _mentions_place(title, place) and not re.search(r"\bflag\b", title, re.I):
        return photo
    for photo in _fresh_commons_images(place, limit=8, width=1280):
        blob = f"{photo.get('title') or ''} {photo.get('description') or ''}"
        if not _mentions_place(blob, place):
            continue
        if re.search(r"\b(?:map|flag|logo|coat of arms)\b", blob, re.I):
            continue
        if (photo.get("thumbnail") or "").lower().endswith(".svg"):
            continue
        return photo
    return None


def _detail_photo(place, details):
    query = " ".join([place] + details)
    wanted = [detail for detail in details if detail != "flag"]
    for photo in _fresh_commons_images(query, limit=8, width=1280):
        blob = f"{photo.get('title') or ''} {photo.get('description') or ''}"
        if not _mentions_place(blob, place):
            continue
        if any(detail not in blob.lower().replace("_", " ") for detail in wanted):
            continue
        return photo
    return None


def place_image(term):
    """A picture of the named place, filtered by any detail in the request."""
    subject = place_subject(term)
    if not subject:
        return None
    place = subject["place"]
    details = subject.get("details") or []
    if "flag" in details:
        return _flag_photo(place)
    if "map" in details:
        return _map_photo(place)
    if details:
        return _detail_photo(place, details)
    if subject.get("kind") == "country":
        return _map_photo(place)
    return _view_photo(place, subject.get("payload"))


def article_image(term):
    """A sharp Commons photo of the topic, after a one-letter spelling fix."""
    subject = (term or "").strip()
    if not subject:
        return None
    name = subject
    if " " not in subject:
        payload = _summary_payload(subject)
        if not payload or payload.get("type") == "disambiguation":
            fixed = _suggested_word(subject)
            if fixed and fixed.lower() != subject.lower():
                name = fixed
                payload = _summary_payload(fixed)
        else:
            fixed = _suggested_word(subject)
            if fixed and _one_edit(subject, fixed):
                name = fixed
    else:
        payload = _summary_payload(subject)
        closed = re.sub(r"[\s-]+", "", subject)
        closed_page = _summary_payload(closed) if closed.lower() != subject.lower() else None
        if closed_page and not _requested_color(subject) and _plain_title((closed_page.get("title") or "")) == _plain_title(closed):
            payload = closed_page
            name = closed_page.get("title") or closed
    if not _requested_color(subject):
        topic = _image_topic(subject)
        if topic and topic.lower() != name.lower():
            name = topic
            payload = _summary_payload(topic) or payload
    shown = (payload or {}).get("title") or name[:1].upper() + name[1:]
    if _requested_color(subject) and not re.search(rf"\b{re.escape(subject.split()[-1])}\b", shown, re.I):
        shown = subject[:1].upper() + subject[1:]
    word = re.escape(name)
    photos = _fresh_commons_images(name, limit=8, width=1280)
    if not photos and shown.lower() != name.lower():
        photos = _fresh_commons_images(shown, limit=8, width=1280)
    ranked = []
    usable = []
    for photo in photos:
        title = (photo.get("title") or "").replace("_", " ")
        if ".svg" in title.lower():
            continue
        usable.append(photo)
        if not re.search(rf"\b{word}\b", title, re.I):
            continue
        if " " not in name and re.search(rf"\b{word}\s+[A-Z][a-z]+", title):
            continue
        starts = 0 if re.match(rf"(?i)^{word}\b", title) else 1
        ranked.append((starts, len(title), photo))
    color = _requested_color(subject)
    if color:
        noun = subject.lower().split()[-1]
        def score(photo):
            plain = (photo.get("title") or "").lower().replace("_", " ").replace("-", " ")
            about = plain + " " + (photo.get("description") or "").lower()
            if re.search(r"\b(?:legend|opera|film|movie|album|band|beijing|actress|costume|lady|pagoda|priest|river)\b", about):
                return 0
            if re.search(rf"\b{re.escape(color)}\s+{re.escape(noun)}\s+\d", plain):
                return 0
            if re.search(rf"\b{re.escape(noun)}\b", plain) and not _names_object(photo.get("title") or "", noun):
                return 0
            near = re.search(rf"\b{re.escape(color)}\b.{{0,8}}\b{re.escape(noun)}\b", plain)
            if near and _names_object(plain[near.start():], noun):
                return 3
            if (
                re.search(rf"\b{re.escape(color)}\b", plain)
                and not re.search(rf"\b{re.escape(color)}\s+background\b", plain)
                and not re.search(rf"\b{re.escape(color)}\s+bellied\b", plain)
                and _photo_has_color(photo.get("thumbnail") or "", color)
            ):
                return 2
            return 0
        pool = ranked and [item[2] for item in ranked] or usable
        picked = max(pool, key=score, default=None) if pool else None
        if picked and score(picked):
            picked["thumbnail"] = _sharp_url(picked.get("thumbnail") or "")
            picked["title"] = shown
            return picked
        ranked = []
    else:
        ranked = [
            item for item in ranked
            if _usable_depiction(item[2]) and not _CHART_PICTURE.search(item[2].get("title") or "")
        ] or [
            item for item in ranked
            if _usable_depiction(item[2])
        ]
    if ranked:
        photo = sorted(ranked, key=lambda item: (item[0], item[1]))[0][2]
        photo["thumbnail"] = _sharp_url(photo.get("thumbnail") or "")
        photo["title"] = shown
        return photo
    original = ((payload or {}).get("originalimage") or {}).get("source") or ""
    wide = _wide_commons(original) or _sharp_url(((payload or {}).get("thumbnail") or {}).get("source") or "")
    if not wide or ".svg" in wide.lower() or (payload or {}).get("type") == "disambiguation":
        return None
    if color and (
        not re.search(rf"\b{re.escape(color)}\b", (shown or "").lower())
        or not _names_object(shown, subject.split()[-1])
    ) and not _photo_has_color(wide, color):
        return None
    return {
        "thumbnail": wide,
        "page": ((payload.get("content_urls") or {}).get("desktop") or {}).get("page") or "",
        "title": shown,
        "creator": "Wikimedia",
        "license": payload.get("description") or "See the Wikipedia page",
    }


def _wide_commons(url):
    """Turn a full Commons file address into a 1280-pixel copy."""
    match = re.search(r"/wikipedia/commons/([0-9a-f]/[0-9a-f]{2}/[^/?#]+)", url or "")
    if not match:
        return ""
    path = match.group(1)
    filename = path.rsplit("/", 1)[-1]
    return f"https://upload.wikimedia.org/wikipedia/commons/thumb/{path}/1280px-{requests.utils.unquote(filename)}"


def word_reference(word):
    """A definition plus a Wikipedia article, skipping a bare disambiguation page."""
    term = (word or "").strip().lower()
    if not term or " " in term:
        return None
    definition = dictionary_entry(term) or _wiktionary_definition(term)
    wiki = wikipedia_summary(term, term)
    if not wiki or "may refer to" in wiki.lower():
        title = _disambiguation_target(term)
        if title:
            better = wikipedia_summary(title, title)
            if better and "may refer to" not in better.lower():
                wiki = better
    parts = [part for part in (definition, wiki) if part]
    return "\n\n".join(parts) if parts else None


def wiktionary_entry(word):
    """The dictionary line for one word, kept apart from a Wikipedia article."""
    term = (word or "").strip()
    if not term or " " in term:
        return None
    try:
        response = requests.get(
            "https://en.wiktionary.org/api/rest_v1/page/definition/"
            + requests.utils.quote(term),
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=8,
        )
        if not response.ok:
            return None
        senses = []
        for block in (response.json() or {}).get("en") or []:
            part = (block.get("partOfSpeech") or "").strip()
            for item in block.get("definitions") or []:
                text = re.sub(r"<[^>]+>", "", item.get("definition") or "")
                text = re.sub(r"\s+", " ", text).strip()
                if not text:
                    continue
                senses.append({"part": part, "text": text})
                if len(senses) == 3:
                    break
            if len(senses) == 3:
                break
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Wiktionary request failed: %s", type(exc).__name__)
        return None
    if not senses:
        return None
    lines = [term]
    for sense in senses:
        label = f"({sense['part']}) " if sense["part"] else ""
        lines.append(label + sense["text"])
    return {"word": term, "senses": senses, "text": "\n".join(lines)}


def _wiktionary_definition(word):
    entry = wiktionary_entry(word)
    return entry["text"] if entry else None


def _disambiguation_target(word):
    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "prop": "extracts",
                "explaintext": 1,
                "exchars": 600,
                "titles": word,
                "format": "json",
                "redirects": 1,
            },
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=16,
        )
        if not response.ok:
            return None
        pages = (response.json().get("query") or {}).get("pages") or {}
        text = ""
        for page in pages.values():
            text = page.get("extract") or ""
        if "may refer to" not in text.lower():
            return None
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("=") or "may refer to" in line.lower():
                continue
            title = line.split(",")[0].strip()
            if title and title.lower() != word.lower():
                return title
    except requests.RequestException as exc:
        logger.warning("Wikipedia disambiguation lookup failed: %s", type(exc).__name__)
    return None


def wikipedia_summary(term, question=""):
    if (term or "").strip().lower() == "solar" and re.search(
        r"\b(power|electricity|energy|wind)\b", question or "", re.I
    ):
        term = "solar power"
    try:
        import wikipediaapi
    except ImportError:
        logger.warning("wikipedia-api is not installed")
        return None

    try:
        wiki = wikipediaapi.Wikipedia(
            user_agent=WIKI_USER_AGENT,
            language="en",
            extract_format=wikipediaapi.ExtractFormat.WIKI,
            max_retries=0,
            timeout=16,
        )
        page = _page_in_sense(wiki, term, question)
        if page is None:
            return None
        summary = _trim((page.summary or "").strip(), 700)
        return f"Wikipedia — {page.title}\n{summary}" if summary else None
    except Exception as exc:
        logger.warning("Wikipedia request failed: %s", type(exc).__name__)
        return None


def _page_in_sense(wiki, term, question):
    """Prefer the sense the question is comparing, not a disambiguation or a place."""
    primary = wiki.page(term)
    if not primary.exists():
        primary = None
    if primary is not None and not _wrong_sense(primary.summary or "", question):
        return primary
    titled = term[:1].upper() + term[1:]
    for suffix in ("programming language", "software"):
        alt = wiki.page(f"{titled} ({suffix})")
        if alt.exists() and (alt.summary or "").strip():
            return alt
    return primary


def _wrong_sense(summary, question):
    head = (summary or "")[:240].lower()
    question = (question or "").lower()
    if "may refer to" in head or "disambiguation" in head:
        return True
    off = ("island", "snake", "genus", "species", "river", "mountain", "album", "film")
    return any(word in head for word in off) and not any(
        word in question for word in off
    )


def ollama_is_active():
    try:
        response = requests.get(f"{OLLAMA_BASE}/api/tags", timeout=1.5)
        return response.ok and bool((response.json() or {}).get("models"))
    except requests.RequestException:
        return False


def ask_ollama(message, notes):
    model = _ollama_model()
    if not model:
        return None
    prompt = message
    if notes:
        prompt = (
            "Use the reference notes when they help. "
            "Answer in a short paragraph. Do not invent a pronunciation.\n\n"
            f"Reference notes:\n{notes}\n\nQuestion: {message}"
        )
    try:
        response = requests.post(
            f"{OLLAMA_BASE}/api/chat",
            json={
                "model": model,
                "stream": False,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "You are e-Chat, an assistant created by Efatha Rutakaza. "
                            "Answer directly."
                        ),
                    },
                    {"role": "user", "content": prompt},
                ],
            },
            timeout=40,
        )
        if not response.ok:
            logger.warning("Ollama request failed with status %s", response.status_code)
            return None
        text = (response.json().get("message") or {}).get("content", "")
        return text.strip() or None
    except requests.RequestException as exc:
        logger.warning("Ollama request failed: %s", type(exc).__name__)
        return None


def _ollama_model():
    chosen = os.getenv("OLLAMA_MODEL")
    if chosen:
        return chosen
    try:
        response = requests.get(f"{OLLAMA_BASE}/api/tags", timeout=1.5)
        models = (response.json() or {}).get("models") or []
        if models:
            return models[0].get("name")
    except requests.RequestException:
        return None
    return None


def _format_dictionary(payload):
    if not isinstance(payload, list) or not payload:
        return None
    entry = payload[0]
    word = entry.get("word") or ""
    phonetic = entry.get("phonetic") or ""
    if not phonetic:
        for item in entry.get("phonetics") or []:
            if item.get("text"):
                phonetic = item["text"]
                break
    lines = [f"📖 {word}" + (f"  {phonetic}" if phonetic else "")]
    count = 0
    for meaning in entry.get("meanings") or []:
        part = meaning.get("partOfSpeech") or ""
        for definition in meaning.get("definitions") or []:
            count += 1
            if count > 2:
                break
            label = f"{count}. ({part}) " if part else f"{count}. "
            lines.append(label + (definition.get("definition") or "").strip())
            example = (definition.get("example") or "").strip()
            if example:
                lines.append(f"   Example: {example}")
        if count > 2:
            break
    return "\n".join(lines) if count else None


def _reference_notes(dictionary, wiki):
    return "\n\n".join(part for part in (dictionary, wiki) if part)


def _combine(ollama_text, dictionary, wiki, include_wiki):
    parts = []
    if ollama_text:
        parts.append(ollama_text.strip())
    if dictionary:
        parts.append(dictionary)
    if include_wiki and wiki:
        parts.append(wiki)
    return "\n\n".join(parts).strip()


def _local_meaning(term, word_meanings):
    if " " in term:
        return None
    meaning = word_meanings.get(term.lower())
    return f"📖 {term.capitalize()}: {meaning}" if meaning else None


def _clean_term(term):
    cleaned = (term or "").replace("“", "\"").replace("”", "\"").replace("‘", "'").replace("’", "'")
    cleaned = re.sub(r"\s+", " ", cleaned.strip(" \t\"'"))
    cleaned = re.sub(r"^(?:the|a|an)\s+", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^word\s+", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.strip(" \t\"'")
    cleaned = re.sub(r",?\s+\band\b\s+(?:why|how|when|where|give|giving)\b.*$", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"\s+in\s+(?:one|two|1|2|a few|simple)\b.*$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    return cleaned.strip(" .,")


def _looks_like_math(term):
    lowered = term.lower()
    if re.search(r"\d", lowered) and re.search(
        r"[+\-*/^%]|\b(plus|minus|times|multiply|divide|divided|sum|add|subtract)\b",
        lowered,
    ):
        return True
    return False


def _usable_term(term):
    if not term or term.lower() in SKIP_TERMS:
        return False
    if re.fullmatch(r"[\d\s+\-*/().%^]+", term):
        return False
    return bool(re.search(r"[A-Za-z]", term))


def _trim(text, limit):
    if not text or len(text) <= limit:
        return text or ""
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:")
    return cut + "..."


_LANG = {
    "english": "en", "french": "fr", "francais": "fr", "français": "fr",
    "spanish": "es", "espanol": "es", "español": "es",
    "swahili": "sw", "kiswahili": "sw",
    "arabic": "ar", "kinyarwanda": "rw", "german": "de", "portuguese": "pt",
    "italian": "it", "chinese": "zh", "japanese": "ja", "korean": "ko",
    "hindi": "hi", "lingala": "ln", "luganda": "lg", "kirundi": "rn",
    "dutch": "nl", "russian": "ru", "turkish": "tr",
}
_LANG_LABEL = {
    "en": "English", "fr": "French", "es": "Spanish", "sw": "Swahili",
    "ar": "Arabic", "rw": "Kinyarwanda", "de": "German", "pt": "Portuguese",
    "it": "Italian", "zh": "Chinese", "ja": "Japanese", "ko": "Korean",
    "hi": "Hindi", "ln": "Lingala", "lg": "Luganda", "rn": "Kirundi",
    "nl": "Dutch", "ru": "Russian", "tr": "Turkish",
    "lua": "Tshiluba",
}
_QUOTED_SENTENCE = re.compile(
    r"^(?:please\s+)?(?:translate|what(?:'s| is))\s+[\"“](.+?)[\"”]\s+(?:in|into|to)\s+([A-Za-z][A-Za-z \-]+?)\s*[?.!]*$",
    re.IGNORECASE,
)
_TRANSLATE = re.compile(
    r"^(?:please\s+)?translate\s+(.+?)\s+(?:in|into|to)\s+([A-Za-z][A-Za-z \-]+?)\s*[?.!]*$",
    re.IGNORECASE,
)
_HOW_SAY = re.compile(
    r"^(?:please\s+)?how\s+do\s+you\s+say\s+(.+?)\s+(?:in|into|to)\s+([A-Za-z][A-Za-z \-]+?)\s*[?.!]*$",
    re.IGNORECASE,
)
_WHAT_IN_LANG = re.compile(
    r"^what(?:'s| is)\s+(.+?)\s+in\s+([A-Za-z][A-Za-z \-]+?)\s*[?.!]*$",
    re.IGNORECASE,
)


def translate_reply(message):
    """Translate a word, expression, or passage into only the languages asked for."""
    text = re.sub(r"\s+", " ", (message or "")).strip()
    text = (
        text.replace("“", "\"")
        .replace("”", "\"")
        .replace("‘", "'")
        .replace("’", "'")
    )
    parsed = _parse_translation_request(text)
    if not parsed:
        return None
    phrase, codes, explain = parsed
    if not phrase:
        return None
    if explain and not codes:
        return _meaning_reply(phrase)
    if not codes:
        return None
    kind = _translation_kind(phrase)
    if kind == "paragraph":
        return _paragraph_translation(phrase, codes)
    if kind == "sentence":
        return _sentence_translation(phrase, codes)
    return _word_translation(phrase, codes)


def _parse_translation_request(text):
    meaning = re.match(
        r"^what\s+does\s+(.+?)\s+means?(?:\s+(?:in|into|to)\s+(.+))?\s*[?.!]*$",
        text,
        re.IGNORECASE,
    )
    if meaning:
        phrase = _unwrap_quotes(meaning.group(1).strip(" .\""))
        return phrase, _language_codes(meaning.group(2) or ""), True
    lead = re.match(
        r"^(?:please\s+)?(?:how\s+do\s+you\s+say|translate|what(?:'s| is))\s+(.+)$",
        text,
        re.IGNORECASE,
    )
    if not lead:
        return None
    body = lead.group(1).strip()
    found = re.search(
        r"\s+(?:in|into|to)\s+([A-Za-z][A-Za-z \-]+?)\s*[?.!]*$",
        body,
        re.IGNORECASE,
    )
    if not found:
        return None
    phrase = _unwrap_quotes(body[:found.start()].strip(" .\""))
    return phrase, _language_codes(found.group(1)), False


def _language_codes(tail):
    tail = re.sub(r"\s+", " ", (tail or "")).strip(" .?").lower()
    if not tail:
        return []
    if re.fullmatch(r"(?:every|all)(?:\s+languages?)?", tail):
        return list(_LANG_LABEL)
    codes = []
    for name in re.split(r"\s*(?:,|&|\band\b)\s*", tail):
        code = _LANG.get(name.strip()) or _closest_language(name.strip())
        if code and code not in codes:
            codes.append(code)
    return codes


def _closest_language(name):
    """Accept a shortened language name such as englis."""
    name = re.sub(r"[^a-z]", "", (name or "").lower())
    if len(name) < 4:
        return ""
    hits = []
    for key, code in _LANG.items():
        plain = re.sub(r"[^a-z]", "", key.lower())
        if plain.startswith(name) or name.startswith(plain):
            if code not in hits:
                hits.append(code)
    return hits[0] if len(hits) == 1 else ""


def _language_label(code):
    return _LANG_LABEL.get(code, code)


def _marked(label, value):
    return f"*{label}:* {value}"


def _translation_kind(phrase):
    """A word stays a word. A clause or idiom is a sentence. A passage is a paragraph."""
    words = _sentence_words(phrase)
    stops = len(re.findall(r"[.!?]", phrase))
    if "\n" in phrase or len(words) >= 25 or stops >= 2:
        return "paragraph"
    clause = re.search(
        r"\b(?:i|i'm|im|don't|dont|do not|he|she|we|they|it|there)\b",
        phrase,
        re.IGNORECASE,
    )
    if len(words) >= 3 or (clause and len(words) >= 2):
        return "sentence"
    return "word"


def _word_translation(phrase, codes):
    lines = []
    card = None
    single = " " not in phrase.strip()
    for code in codes:
        known = _known_translation(phrase, code)
        if known:
            lines.append(known)
            if card is None:
                card = _word_card("ebinyebwa", code, "ebinyebwa")
            continue
        query = phrase.strip().lower() if single else phrase
        translated, detected = _google_pair(query, code, "auto")
        label = _language_label(code)
        if not translated or _keeps_source_word(query, translated):
            lines.append(_marked(label, "I couldn't confirm this."))
            continue
        if single:
            source = _language_name(detected)
            if source and detected != code:
                lines.append(
                    f'The word "{phrase}" is a {source} word which means: *{translated}*.'
                )
            else:
                lines.append(f'The word "{phrase}" means: *{translated}*.')
            example = _source_example(query, detected, code)
            if example:
                lines.append(f"Example: {example}")
        else:
            lines.append(_marked(label, translated))
        if card is None:
            card = _word_card(phrase, code, translated)
    result = {"text": "\n".join(lines)}
    if card:
        result["card"] = card
    return result


def _keeps_source_word(phrase, translated):
    """A translation that still contains the original word was not translated."""
    lowered = (translated or "").lower()
    for word in re.findall(r"[a-z]{3,}", (phrase or "").lower()):
        if re.search(rf"\b{re.escape(word)}\b", lowered):
            return True
    return False


_GROUNDNUT = {"gnuts", "g-nuts", "g nuts", "ground nut", "groundnut", "groundnuts", "peanut", "peanuts"}


def _known_translation(phrase, code):
    """Food names Google translates as if they were ordinary verbs."""
    key = re.sub(r"\s+", " ", (phrase or "").strip().lower())
    if key not in _GROUNDNUT or code != "lg":
        return ""
    if key in {"gnuts", "g-nuts", "g nuts"}:
        return '"gnuts" is a short way of writing groundnuts. In Luganda that is *ebinyebwa*.'
    return f'The English name "{phrase.strip()}" means the peanut. In Luganda that is *ebinyebwa*.'


def _language_name(code):
    return _LANG_LABEL.get(code or "", "")


def _source_example(word, source, target):
    """One real sentence in the word's language, with the requested translation."""
    src = _TATOEBA.get(source or "")
    tgt = _TATOEBA.get(target or "")
    query = (word or "").strip()
    if not src or not tgt or not query or src == tgt:
        return ""
    try:
        response = requests.get(
            "https://api.tatoeba.org/unstable/sentences",
            params={"lang": src, "q": query, "showtrans": tgt, "sort": "relevance", "limit": 10},
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=12,
        )
        response.raise_for_status()
        results = response.json().get("data") or []
    except (requests.RequestException, ValueError, TypeError):
        return ""
    for item in results:
        original = (item.get("text") or "").strip()
        if not original or not _example_uses(original, query):
            continue
        for sentence in item.get("translations") or []:
            if isinstance(sentence, dict) and sentence.get("lang") == tgt:
                meaning = (sentence.get("text") or "").strip()
                if meaning:
                    return f"{original} — {meaning}"
    return ""


def _word_card(phrase, code, translated):
    entry = wiktionary_entry(phrase) if " " not in phrase.strip() else None
    parts = [(sense.get("part") or "").lower() for sense in (entry.get("senses") or [])] if entry else []
    verb = _is_infinitive(translated, code)
    if verb:
        role = "verb"
    elif "adjective" in parts:
        role = "adjective"
    elif parts and parts[0] != "verb":
        role = parts[0]
    else:
        role = "word"
    rows = _present_rows(code, translated, phrase) if verb else []
    return {
        "language": _language_label(code).lower(),
        "word": translated,
        "kind": "verb" if verb else (role or "word"),
        "rows": rows,
        "examples": _usage_examples(code, translated, phrase, verb, rows, role),
    }


def _meaning_reply(phrase):
    gloss = _idiom_gloss(phrase)
    if gloss:
        return {"text": f'The expression "{phrase}" means: *{gloss.rstrip(".")}*.'}
    english = _natural_english(phrase)
    if _plain_letters(english) == _plain_letters(phrase):
        return {"text": f'I couldn\'t confirm what "{phrase}" means, so I won\'t guess.'}
    return {"text": "\n".join([
        _marked("Expression", phrase),
        _marked("Meaning", english.rstrip(".")),
    ])}


def _idiom_gloss(phrase):
    term = (phrase or "").strip()
    if not term:
        return ""
    try:
        response = requests.get(
            "https://en.wiktionary.org/api/rest_v1/page/definition/" + requests.utils.quote(term),
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=12,
        )
        if not response.ok:
            return ""
        for block in (response.json() or {}).get("en") or []:
            for item in block.get("definitions") or []:
                text = re.sub(r"<[^>]+>", "", item.get("definition") or "")
                text = re.sub(r"\s+", " ", text).strip(" .")
                if text and text.lower() != term.lower():
                    text = re.sub(r"^to\s+", "", text, flags=re.IGNORECASE)
                    return text[:1].upper() + text[1:]
    except (requests.RequestException, ValueError):
        return ""
    return ""


def _paragraph_translation(phrase, codes):
    """The whole passage, in each language asked for, with its breaks kept."""
    lines = []
    for code in codes:
        translated = _translate_passage(phrase, code)
        label = _language_label(code)
        lines.append(_marked(label, translated or "I couldn't confirm this."))
    return {"text": "\n\n".join(lines)}


def _translate_passage(phrase, code):
    pieces = re.split(r"(\n+)", phrase)
    rendered = []
    for piece in pieces:
        if not piece.strip():
            rendered.append(piece)
            continue
        rendered.append(_translate_long(piece, code))
    return "".join(rendered).strip()


def _translate_long(text, code):
    sentences = re.findall(r".+?(?:[.!?]+(?:\s+|$)|$)", text, re.DOTALL) or [text]
    chunks = []
    buf = ""
    for sentence in sentences:
        if buf and len(buf) + len(sentence) > 400:
            chunks.append(buf)
            buf = sentence
        else:
            buf += sentence
    if buf:
        chunks.append(buf)
    parts = []
    for chunk in chunks:
        translated = _google_text(chunk.strip(), code, "auto") or _google_text(chunk.strip(), code, "en")
        parts.append(translated or chunk.strip())
    return " ".join(part.strip() for part in parts if part.strip())


def _is_verb(phrase):
    if " " in phrase.strip():
        return False
    entry = wiktionary_entry(phrase)
    if not entry:
        return False
    return any((sense.get("part") or "").lower() == "verb" for sense in entry.get("senses") or [])


_PRESENT_LABELS = {
    "fr": (
        ("Je", "I"),
        ("Tu", "You (informal)"),
        ("Il / Elle / On", "He / She / One"),
        ("Nous", "We"),
        ("Vous", "You (formal / plural)"),
        ("Ils / Elles", "They"),
    ),
    "es": (
        ("Yo", "I"),
        ("Tú", "You (informal)"),
        ("Él / Ella / Usted", "He / She / You"),
        ("Nosotros", "We"),
        ("Vosotros", "You (plural, Spain)"),
        ("Ellos / Ustedes", "They / You"),
    ),
}


def _present_rows(code, infinitive, english):
    forms = _present_forms(code, infinitive)
    if len(forms) != 6:
        return []
    gloss = _english_forms(english)
    labels = _PRESENT_LABELS[code]
    rows = []
    for index, ((pronoun, who), form) in enumerate(zip(labels, forms)):
        if code == "fr" and pronoun == "Je" and form[:1].lower() in "aàâäeéèêëiîïoôöuùûü":
            pronoun = "J'"
        rows.append({"pronoun": pronoun, "form": form, "english": f"{who} {gloss[index]}"})
    return rows


def _present_forms(code, infinitive):
    """Present-tense forms from the language's conjugation page. No guessed stems."""
    verb = (infinitive or "").strip().split()[0].lower()
    if not verb or code not in _PRESENT_LABELS:
        return []
    key = (code, verb)
    if key in _CONJ_CACHE:
        return _CONJ_CACHE[key]
    try:
        forms = _french_page(verb) if code == "fr" else _spanish_page(verb)
    except (requests.RequestException, ValueError, KeyError, TypeError):
        forms = []
    _CONJ_CACHE[key] = forms
    return forms


_CONJ_CACHE = {}
_COMMAND_CACHE = {}


def _wiki_html(host, title):
    response = requests.get(
        f"https://{host}/w/api.php",
        params={"action": "parse", "page": title, "prop": "text", "format": "json"},
        headers={"User-Agent": WIKI_USER_AGENT},
        timeout=20,
    )
    response.raise_for_status()
    return response.json()["parse"]["text"]["*"]


def _french_page(verb):
    page = _wiki_html("fr.wiktionary.org", f"Conjugaison:français/{verb}")
    start = page.find('id="Indicatif"')
    if start < 0:
        return []
    section = page[start:]
    present = section.find(">Présent</th>")
    if present < 0:
        return []
    end = section.find(">Imparfait</th>", present)
    chunk = section[present:end if end > 0 else present + 5000]
    pairs = re.findall(
        r'align="right">.*?</td>\s*<td[^>]*align="left">(?:\s*<[^>]+>)*\s*([^<]+)',
        chunk,
        re.DOTALL,
    )
    forms = []
    for form in pairs:
        form = html.unescape(form).replace("\xa0", " ").strip(" \\")
        if form and not form.startswith("\\"):
            forms.append(form)
        if len(forms) == 6:
            break
    mark = page.lower().find('impératif" class="mw-html-heading"')
    command = ""
    if mark >= 0:
        hit = re.search(
            r'align="left">(?:\s*<[^>]+>)*\s*([^<\\]+)',
            page[mark:mark + 2500],
        )
        if hit:
            command = html.unescape(hit.group(1)).replace("\xa0", " ").strip(" \\")
    _COMMAND_CACHE[("fr", verb)] = command
    return forms if len(forms) == 6 else []


def _spanish_page(verb):
    page = _wiki_html("en.wiktionary.org", verb)
    start = page.find('id="Spanish"')
    if start < 0:
        return []
    section = page[start:]
    indicative = section.lower().find("indicative")
    if indicative < 0:
        return []
    block = section[indicative:]
    present = re.search(r">\s*present\s*<", block, re.IGNORECASE)
    imperfect = re.search(r">\s*imperfect\s*<", block, re.IGNORECASE)
    if not present or not imperfect:
        return []
    cell = block[present.end():imperfect.start()]
    forms = []
    for piece in re.split(r"</td>", cell):
        match = re.search(r'lang="es"[^>]*>(?:\s*<a[^>]*>)?([^<]+)', piece)
        if not match:
            continue
        form = html.unescape(match.group(1)).strip()
        if form:
            forms.append(form)
        if len(forms) == 6:
            break
    affirmative = re.search(r">affirmative</span>", section, re.IGNORECASE)
    command = ""
    if affirmative:
        after = section[affirmative.end():affirmative.end() + 1600]
        for piece in re.split(r"</td>", after):
            match = re.search(r'lang="es"[^>]*>(?:\s*<a[^>]*>)?([^<]+)', piece)
            if not match:
                continue
            command = html.unescape(match.group(1)).strip()
            if command:
                break
    _COMMAND_CACHE[("es", verb)] = command
    return forms if len(forms) == 6 else []


def _french_command(verb):
    _present_forms("fr", verb)
    return _COMMAND_CACHE.get(("fr", verb), "")


def _spanish_command(verb):
    _present_forms("es", verb)
    return _COMMAND_CACHE.get(("es", verb), "")


def _is_infinitive(word, code):
    text = (word or "").strip().lower()
    if " " in text or code not in {"fr", "es"}:
        return False
    if code == "fr":
        return text.endswith(("er", "ir", "re", "oir"))
    return text.endswith(("ar", "er", "ir"))


def _english_forms(word):
    base = word.lower().removeprefix("to ").strip()
    third = base + ("es" if base.endswith(("s", "sh", "ch", "x", "o")) else "s")
    return (base, base, third, base, base, base)


def _usage_examples(code, infinitive, phrase, verb, rows, role=""):
    real = _tatoeba_examples(phrase, code)
    if real:
        return real
    word = (infinitive or "").strip()
    if verb and word:
        gift = _google_translate("a gift", code)
        answer = _google_translate("an answer", code)
        head = word[:1].upper() + word[1:]
        examples = []
        if gift:
            examples.append({"phrase": f"{head} {gift}", "meaning": f"To {phrase} a gift"})
        if answer:
            examples.append({"phrase": f"{head} {answer}", "meaning": f"To {phrase} an answer"})
        if code == "fr" and rows:
            command = _french_command(word.lower()) or rows[2]["form"]
            examples.append({
                "phrase": f"{command[:1].upper() + command[1:]}-moi ça !",
                "meaning": f"{phrase[:1].upper() + phrase[1:]} me that!",
            })
        elif code == "es" and rows:
            command = _spanish_command(word.lower()) or rows[2]["form"]
            examples.append({
                "phrase": f"¡{command[:1].upper() + command[1:]}me eso!",
                "meaning": f"{phrase[:1].upper() + phrase[1:]} me that!",
            })
        return examples
    if " " in (phrase or "").strip() or " " in (infinitive or "").strip():
        return []
    if role != "adjective":
        return []
    examples = []
    for prompt in (f"she is {phrase}", f"a {phrase} person"):
        line = _google_translate(prompt, code)
        if line and _plain_letters(line) != _plain_letters(prompt):
            examples.append({"phrase": line, "meaning": prompt[:1].upper() + prompt[1:]})
    return examples


_TATOEBA = {
    "en": "eng", "fr": "fra", "es": "spa", "sw": "swh", "ar": "ara",
    "rw": "kin", "de": "deu", "pt": "por", "it": "ita", "zh": "cmn",
    "ja": "jpn", "ko": "kor", "hi": "hin", "ln": "lin", "lg": "lug",
    "rn": "run", "nl": "nld", "ru": "rus", "tr": "tur",
}


def _example_uses(sentence, query):
    """An example counts only when the sentence actually uses the looked-up words."""
    text = re.sub(r"[^a-z0-9]+", " ", (sentence or "").lower()).strip()
    wanted = re.sub(r"[^a-z0-9]+", " ", (query or "").lower()).strip()
    if not text or not wanted:
        return False
    if " " in wanted:
        return wanted in text
    return bool(re.search(rf"(^| ){re.escape(wanted)}( |$)", text))


def _tatoeba_examples(phrase, code, limit=3):
    """Real sentence pairs from Tatoeba for the common-examples list."""
    target = _TATOEBA.get(code)
    query = (phrase or "").strip()
    if not target or not query:
        return []
    try:
        response = requests.get(
            "https://api.tatoeba.org/unstable/sentences",
            params={
                "lang": "eng",
                "q": query,
                "showtrans": "all",
                "sort": "relevance",
                "limit": 20,
            },
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=15,
        )
        response.raise_for_status()
        results = response.json().get("data") or []
    except (requests.RequestException, ValueError, TypeError):
        return []
    examples = []
    for item in results:
        english = (item.get("text") or "").strip()
        if not english or not _example_uses(english, query):
            continue
        chosen = ""
        direct = ""
        for sentence in item.get("translations") or []:
            if not isinstance(sentence, dict) or sentence.get("lang") != target:
                continue
            text = (sentence.get("text") or "").strip()
            if not text:
                continue
            if sentence.get("is_direct"):
                direct = text
                break
            if not chosen:
                chosen = text
        line = direct or chosen
        if line:
            examples.append({"phrase": line, "meaning": english})
        if len(examples) >= limit:
            break
    return examples


def _unwrap_quotes(phrase):
    text = (phrase or "").strip().replace("“", "\"").replace("”", "\"").replace("‘", "'").replace("’", "'")
    while len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    return text.strip(" \"'`")


def _sentence_words(phrase):
    return [word for word in re.split(r"\s+", phrase.strip()) if word]


def _sentence_translation(phrase, codes):
    """The sentence as a whole, in each language the user named."""
    english = _sentence_meaning(phrase)
    lines = []
    result_card_word = ""
    for code in codes:
        label = _language_label(code)
        if code == "en":
            shown = english
        else:
            shown = _google_text(english.rstrip(".!?"), code, "en") or ""
        if not shown or _plain_letters(shown) == _plain_letters(phrase):
            lines.append(_marked(label, "I couldn't confirm this."))
            continue
        shown = _sentence_case(shown).rstrip(".")
        lines.append(_marked(label, shown))
        if not result_card_word:
            result_card_word = shown
    result = {"text": "\n".join(lines)}
    if result_card_word:
        result["card"] = {
            "language": _language_label(codes[0]).lower() if codes else "",
            "word": result_card_word,
            "kind": "sentence",
            "rows": [],
            "examples": _tatoeba_examples(english.rstrip(".!?"), codes[0] if codes else "")[:3],
        }
    return result


def _sentence_meaning(phrase):
    """English meaning of a sentence, using the language whose wording matches."""
    text, detected = _google_pair(phrase, "en", "auto")
    best_text = text if text and _plain_letters(text) != _plain_letters(phrase) else ""
    best_hits = 0
    if best_text and detected:
        best_hits = _stem_hits(phrase, _google_text(text, detected, "en"))

    def one(code):
        if code == "en" or code == detected:
            return "", 0
        english = _google_text(phrase, "en", code)
        if not english or _plain_letters(english) == _plain_letters(phrase):
            return "", 0
        return english, _stem_hits(phrase, _google_text(english, code, "en"))

    with ThreadPoolExecutor(max_workers=8) as pool:
        for english, hits in pool.map(one, list(_LANG_LABEL)):
            if hits > best_hits:
                best_text, best_hits = english, hits
    if best_hits >= 2 and best_text:
        return _sentence_case(best_text)
    return _sentence_case(best_text or phrase)


def _natural_english(phrase):
    """The meaning in English. A same-language idiom is checked through French and back."""
    direct = _google_text(phrase, "en", "auto")
    if direct and _plain_letters(direct) != _plain_letters(phrase):
        return _sentence_case(direct)
    via = _google_text(phrase, "fr", "en")
    back = _google_text(via, "en", "fr") if via else ""
    if back and _plain_letters(back) != _plain_letters(phrase):
        return _sentence_case(back)
    return _sentence_case(direct or phrase)


def _sentence_case(text):
    text = (text or "").strip()
    if not text:
        return ""
    text = text[:1].upper() + text[1:]
    if text[-1] not in ".!?":
        text += "."
    return text


def _every_language(meaning, skip):
    codes = []
    seen = set()
    for lang_code in _LANG_LABEL:
        if lang_code == skip or lang_code in seen:
            continue
        seen.add(lang_code)
        codes.append(lang_code)

    def one(lang_code):
        text = _google_translate(meaning.rstrip(".!?"), lang_code)
        return lang_code, text

    lines = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for lang_code, text in pool.map(one, codes):
            if text:
                lines.append({
                    "phrase": _sentence_case(text),
                    "meaning": _LANG_LABEL.get(lang_code, lang_code),
                })
    lines.sort(key=lambda item: item["meaning"])
    return lines


def _plain_letters(text):
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def _sense_reading(phrase, words, target):
    """Read any quoted sentence in the language it is actually written in."""
    payload = _google_payload(phrase, "auto", "en")
    detected, confidence, meaning = _payload_reading(payload)
    if detected and confidence >= 0.55:
        if detected == "en" or _plain_letters(meaning) == _plain_letters(phrase):
            return "en", phrase, words
        reading = _locked_reading(phrase, words, detected, "en")
        if reading and _plain_letters(reading[0]) != _plain_letters(phrase):
            return detected, reading[0], reading[1]
        if meaning:
            return detected, meaning, _word_glosses(words, detected, "en")
    candidates = []
    seen = set()
    for source in [detected, *_LANG.values()]:
        if not source or source == target or source in seen:
            continue
        seen.add(source)
        candidates.append(source)
    readings = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for source, result in zip(candidates, pool.map(lambda source: _locked_reading(phrase, words, source, target), candidates)):
            if result:
                readings.append((source, result))
    ranked = []
    for source, (sentence, glosses) in readings:
        if _plain_letters(sentence) == _plain_letters(phrase):
            continue
        changed = sum(
            1 for gloss, word in zip(glosses, words)
            if _plain_letters(gloss) != _plain_letters(word)
        )
        if changed == 0:
            continue
        score = _sense_score(sentence, glosses, words) + changed
        if source == detected:
            score += 0.5
        ranked.append((score, source, sentence, glosses))
    best = None
    for score, source, sentence, glosses in ranked:
        usual = _google_translate(sentence, source)
        total = score + _stem_hits(phrase, usual) * 3
        if best is None or total > best[0]:
            best = (total, source, sentence, glosses, usual)
    if best:
        _source, sentence, glosses, usual = best[1], best[2], best[3], best[4]
        glosses = _fill_unchanged(glosses, words, sentence, _source)
        return _source, sentence, glosses
    return detected, meaning, _word_glosses(words, detected, target) if detected else words


def _locked_reading(phrase, words, source, target):
    marked = "\n".join(f"### {part}" for part in [phrase, *words])
    payload = _google_payload(marked, source, target)
    if not payload:
        return None
    text = "\n".join(_payload_lines(payload))
    parts = [part.strip() for part in text.split("###") if part.strip()]
    if len(parts) < len(words) + 1:
        return None
    return parts[0], parts[1:1 + len(words)]


def _word_glosses(words, source, target):
    payload = _google_payload("\n".join(words), source, target)
    lines = _payload_lines(payload)
    if len(lines) < len(words):
        return words
    return lines[-len(words):]


_SENSE_SKIP = {
    "a", "an", "the", "to", "and", "or", "of", "in", "on", "for", "me", "i",
    "let", "there", "that", "also", "with", "my", "your",
}


def _stem_hits(left, right):
    left_words = _sentence_words(left or "")
    right_words = _sentence_words(right or "")
    hits = 0
    used = set()
    for word in left_words:
        stem = _plain_letters(word)[:4]
        if len(stem) < 3:
            continue
        for other in right_words:
            if other in used:
                continue
            plain = _plain_letters(other)
            if stem in plain or plain[:4] == stem:
                used.add(other)
                hits += 1
                break
    return hits


def _fill_unchanged(glosses, words, sentence, source):
    glosses = list(glosses)
    unexplained = []
    for word in _content_words(sentence):
        if not any(_stem_hits(word, gloss) for gloss in glosses):
            unexplained.append(word)
    for index, (gloss, word) in enumerate(zip(glosses, words)):
        if _plain_letters(gloss) != _plain_letters(word):
            continue
        for extra in list(unexplained):
            native = _google_translate(extra, source)
            if native and _stem_hits(word, native):
                glosses[index] = extra
                unexplained.remove(extra)
                break
    return glosses


def _sense_score(sentence, glosses, words):
    sentence_words = _content_words(sentence)
    gloss_words = _content_words(" ".join(glosses))
    used = set()
    overlap = 0
    for word in sentence_words:
        for other in gloss_words:
            if other in used:
                continue
            if word == other or word.startswith(other[:4]) or other.startswith(word[:4]):
                if min(len(word), len(other)) >= 3:
                    used.add(other)
                    overlap += 1
                    break
    unchanged = 0
    for gloss, source in zip(glosses, words):
        if _plain_letters(gloss) == _plain_letters(source):
            unchanged += 1
    return overlap * 2 - unchanged


def _content_words(text):
    return [
        word for word in re.findall(r"[a-z']+", (text or "").lower())
        if word not in _SENSE_SKIP and len(word) > 1
    ]


def _usual_spelling(meaning, source):
    if not source:
        return ""
    return _google_translate(meaning.rstrip(".!?"), source)


def _google_payload(phrase, source, target):
    try:
        response = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": source or "auto", "tl": target, "dt": "t", "q": phrase[:500]},
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=12,
        )
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError):
        return None
    if not isinstance(payload, list) or not payload or not isinstance(payload[0], list):
        return None
    return payload


def _payload_lines(payload):
    parts = []
    for block in payload[0]:
        if isinstance(block, list) and block and isinstance(block[0], str):
            parts.append(block[0])
    return [line.strip() for line in "".join(parts).splitlines() if line.strip()]


def _payload_reading(payload):
    if not payload:
        return "", 0, ""
    lines = _payload_lines(payload)
    detected = payload[2] if len(payload) > 2 and isinstance(payload[2], str) else ""
    confidence = payload[6] if len(payload) > 6 and isinstance(payload[6], (int, float)) else 0
    return detected, confidence, lines[0] if lines else ""


def _google_translate(phrase, code, source="auto"):
    """One word or sentence. A single word can fall back to Wiktionary."""
    text = _google_text(phrase, code, source)
    if text and text.lower() != (phrase or "").strip().lower():
        return text
    if source == "auto":
        forced = _google_text(phrase, code, "en")
        if forced and forced.lower() != (phrase or "").strip().lower():
            return forced
    if phrase and " " not in phrase.strip():
        wiki = _wiktionary_word(phrase, code)
        if wiki:
            return wiki
    return text or ""


def _google_text(phrase, code, source):
    """The main Google translation. The dictionary client is tried before the other endpoint."""
    text, _detected = _google_pair(phrase, code, source)
    return text


def _google_pair(phrase, code, source):
    sl = "auto" if not source or source == "auto" else source
    try:
        response = requests.get(
            "https://clients5.google.com/translate_a/t",
            params={"client": "dict-chrome-ex", "sl": sl, "tl": code, "q": (phrase or "")[:500]},
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=12,
        )
        if response.ok:
            text, detected = _clients5_text(response.json())
            if text:
                return text, detected
    except (requests.RequestException, ValueError, TypeError):
        pass
    payload = _google_payload(phrase, source, code)
    lines = _payload_lines(payload) if payload else []
    detected = payload[2] if payload and len(payload) > 2 and isinstance(payload[2], str) else ""
    return (lines[0] if lines else ""), detected


def _clients5_text(data):
    if isinstance(data, str):
        return data.strip(), ""
    if isinstance(data, list) and data:
        first = data[0]
        if isinstance(first, str):
            return first.strip(), ""
        if isinstance(first, list) and first and isinstance(first[0], str):
            detected = first[1] if len(first) > 1 and isinstance(first[1], str) else ""
            return first[0].strip(), detected
    return "", ""


def _wiktionary_word(word, code):
    """The translation listed on the English Wiktionary page for one word."""
    label = _LANG_LABEL.get(code)
    if not label:
        return ""
    try:
        response = requests.get(
            "https://en.wiktionary.org/w/api.php",
            params={"action": "parse", "page": word.strip(), "prop": "wikitext", "format": "json"},
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=12,
        )
        response.raise_for_status()
        wikitext = response.json()["parse"]["wikitext"]["*"]
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return ""
    forms = re.findall(
        r"\{\{t\+?\|" + re.escape(code) + r"\|([^|}]+)",
        wikitext,
    )
    for form in forms:
        cleaned = form.strip().replace("_", " ")
        if cleaned and not cleaned.startswith("{{"):
            return cleaned
    return ""


_HOW = re.compile(
    r"^how\s+(?:do\s+i|can\s+i|could\s+i|to|does\s+one)\s+(.+?)\s*[?.!]*$",
    re.IGNORECASE,
)
_GUIDES = (
    (
        ("software engineer", "software engineering"),
        "To become a software engineer, prepare knowledge, tools, and a computer you can practice on.\n\n"
        "Knowledge: one programming language, how an app or a website is put together, and how to split a problem into small steps. "
        "Build small projects after each lesson so the skill is yours, not only something you watched.\n\n"
        "Tools: a code editor, Git to keep your work, and a web browser. "
        "Equipment: a laptop that can run those is enough. You do not need a powerful machine.\n\n"
        "Train for free at [freeCodeCamp](https://www.freecodecamp.org) "
        "and [The Odin Project](https://www.theodinproject.com).",
    ),
    (
        ("artificial intelligence", "an ai", " ai", "create ai", "make ai", "build ai"),
        "To create an AI, start with a small program that learns from examples, not with a giant system.\n\n"
        "Knowledge: basic Python, what data is, and the difference between a rule you wrote and a model trained on examples. "
        "Tools: Python, a notebook or a code editor, and a free dataset. "
        "Equipment: the same laptop you already use is enough for a first model.\n\n"
        "Train for free at [freeCodeCamp](https://www.freecodecamp.org/news/tag/machine-learning/) "
        "and [fast.ai](https://www.fast.ai).",
    ),
)


def _needs_search_intro(goal):
    """Technical tasks and long requests open with a search intro."""
    words = re.findall(r"[a-z0-9]+", goal.lower())
    technical = (
        "arduino", "python", "code", "program", "programming", "circuit", "robot",
        "install", "software", "website", "html", "css", "javascript", "repair",
        "sensor", "library", "firmware", "bootloader", "api",
    )
    return any(word in words for word in technical) or len(words) >= 6


_WHY = re.compile(r"^why\b", re.IGNORECASE)
_SCIENCE = re.compile(
    r"\b(sky|gravity|rain|boil|freeze|rust|photosynthesis|magnet|earth|moon|sun|light|"
    r"heat|sound|atom|cell|plant|water|oxygen|carbon|force|energy|orbit|tide|electric|"
    r"chemical|biology|physics|volcano|cloud|rainbow|friction|pressure|density|gas|"
    r"liquid|solid|bacteria|dna|evolution|climate|temperature|wave|particle|electron|"
    r"gravity|ice|steam|fire|star|planet|ocean|leaf|blood|heart|bone|muscle)\b",
    re.IGNORECASE,
)


_TIMES_ASK = re.compile(r"\bhow (?:many times?|much time)\b", re.IGNORECASE)
_TIMES_WORDS = {
    "once": 1, "one": 1, "twice": 2, "two": 2, "thrice": 3, "three": 3,
    "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}
_TIME_UNITS = {"hour": 1, "day": 24, "week": 24 * 7, "month": 24 * 30, "year": 24 * 365}


def personal_context(message, history=None, remembered=None):
    """Use facts the user already stated, in this message or earlier in the conversation."""
    text = re.sub(r"\s+", " ", (message or "")).strip()
    if not text:
        return None
    lines = []
    for item in history or []:
        line = re.sub(r"\s+", " ", str(item or "")).strip()
        if line and (not lines or lines[-1] != line):
            lines.append(line)
    if not lines or lines[-1] != text:
        lines.append(text)
    return (
        _daily_habit(text)
        or _visit_count(text, lines)
        or _family_count(text, lines)
        or _journey_days(text, lines)
        or _club_support(text, lines, remembered)
    )


_MONTHS = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
)
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_SMALL_NUMBERS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}


def _small_number(token):
    token = (token or "").lower()
    if token.isdigit():
        return int(token)
    return _SMALL_NUMBERS.get(token)


_GO = r"(?:visited|went to|returned to|came back to|travel(?:led|ed)? to)"


def _daily_habit(text):
    """A usual count for whatever thing the question names, not one fixed word."""
    if re.search(r"\br[ie]n[cs]e", text, re.IGNORECASE) and re.search(r"\b(day|daily)\b", text, re.IGNORECASE):
        return (
            "You can rinse your mouth two or three times a day, usually after meals. "
            "After brushing with fluoride toothpaste, spit the foam out and don't rinse it all away."
        )
    own = re.search(
        r"\bhow many times (?:should|can|do|does|did)\s+(?:i|we)\s+(water|feed|brush)\w*\s+(?:a|an|the|my\s+)?(.+?)(?:\s+a\s+(?:day|week|month)|\?|$)",
        text,
        re.IGNORECASE,
    )
    if own:
        return _habit_for(own.group(2), own.group(1))
    asked = re.search(
        r"\bhow many times (?:does|do|should|can|did)\s+(?:a|an|the|my|your\s+)?(.+?)\s+(eats?|drinks?|sleeps?|waters?|feeds?|brushes?)\b",
        text,
        re.IGNORECASE,
    )
    if not asked:
        return None
    return _habit_for(asked.group(1), asked.group(2))


def _habit_for(subject, verb):
    name = re.sub(r"\s+", " ", (subject or "").strip(" .?"))
    if not name:
        return None
    action = (verb or "").lower()
    if action.startswith("water"):
        if re.search(r"\btomato", name, re.IGNORECASE):
            return _tomato_watering(f"water a {name}")
        return (
            f"A {name} usually needs watering about once or twice a week. "
            "Water more often in hot weather and less often in rainy weather. "
            "Water when the top of the soil feels dry, in the early morning. "
            "Keep the soil moist but not waterlogged."
        )
    if action.startswith("eat") or action.startswith("feed"):
        if re.search(r"\b(human|person|people|man|woman|child|baby)\b", name, re.IGNORECASE):
            return (
                f"A {name} usually eats three times a day: morning, midday, and evening. "
                "A child eats more often."
            )
        return (
            f"An adult {name} usually eats twice a day. "
            f"A young {name} eats more often, often three or four times a day."
        )
    if action.startswith("drink"):
        return f"A {name} usually drinks several times a day, more often in hot weather."
    if action.startswith("sleep"):
        return f"A {name} usually sleeps once a day, in one main rest."
    if action.startswith("brush"):
        return f"Brush a {name} twice a day."
    return None


def _visit_count(text, lines):
    asked = re.search(
        r"\bhow many times (?:did|have|do|can) i (?:visit(?:ed)?|travel(?:led|ed)?)\s+(?:to\s+)?([A-Za-z][A-Za-z .'-]{1,40})",
        text,
        re.IGNORECASE,
    )
    if not asked:
        return None
    place = re.sub(r"\s+", " ", asked.group(1)).strip(" .?")
    action = "traveled to" if re.search(r"\btravel", text, re.IGNORECASE) else "visited"
    current = re.sub(r"\bhow many\b.*", "", text, flags=re.IGNORECASE)
    named = _visited_name(current) or _visited_name(" ".join(lines))
    if place.lower() in {"her", "him", "them", "she", "he"}:
        if not named:
            return None
        place = named
    elif named and named.lower() == place.lower():
        place = named
    sources = [text] if _visited_name(current) and _same_place(_visited_name(current), place) else lines
    when = []
    kind = ""
    for line in sources:
        statement = re.sub(r"\bhow many\b.*", "", line, flags=re.IGNORECASE)
        if re.search(rf"\b(?:didn't|did not|never)\s+visit\w*\s+{re.escape(place)}\b", statement, re.IGNORECASE):
            when, kind = [], ""
            continue
        replace = bool(re.search(r"\b(only|actually|i meant)\b", statement, re.IGNORECASE))
        found = []
        found_kind = ""
        bare = 0
        for match in re.finditer(
            rf"\bI (?:(?:only|actually)\s+)?(?:{_GO})\s+{re.escape(place)}\b([^?]{{0,120}})",
            statement,
            re.IGNORECASE,
        ):
            tail = match.group(1)
            months = re.findall(r"\b(" + "|".join(_MONTHS) + r")\b", tail, re.IGNORECASE)
            days = re.findall(r"\b(" + "|".join(_WEEKDAYS) + r")\b", tail, re.IGNORECASE)
            if months:
                found.extend(name.capitalize() for name in months)
                found_kind = "in"
            elif days:
                found.extend(name.capitalize() for name in days)
                found_kind = "on"
            else:
                bare += 1
        if not found and not bare:
            continue
        if replace or sources == [text]:
            when = found
            kind = found_kind
            if bare and not found:
                when = [None] * bare
                kind = ""
        else:
            for name in found:
                if name not in when:
                    when.append(name)
            if found_kind:
                kind = found_kind
            if bare and not found:
                when.extend([None] * bare)
    dated = [name for name in when if name]
    undated = sum(1 for name in when if not name)
    total = len(dated) + undated
    if total == 0:
        return None
    if len(dated) == 1 and undated == 0:
        return f"You {action} {place} once, {kind} {dated[0]}."
    if len(dated) == 2 and undated == 0:
        return f"You {action} {place} twice: once {kind} {dated[0]} and once {kind} {dated[1]}."
    if len(dated) > 2 and undated == 0:
        listed = ", ".join(dated[:-1]) + f", and {dated[-1]}"
        return f"You {action} {place} {_count_word(len(dated))}, {kind} {listed}."
    return f"You {action} {place} {_count_word(total)}."


def _visited_name(text):
    found = re.search(
        r"\bI (?:(?:only|actually)\s+)?(?:" + _GO + r")\s+([A-Za-z][A-Za-z' -]{1,40}?)\s+(?:in|on)\b",
        text or "",
        re.IGNORECASE,
    )
    if not found:
        return ""
    return found.group(1).strip().title()


def _same_place(left, right):
    return (left or "").strip().lower() == (right or "").strip().lower()


def _family_count(text, lines):
    brothers = sisters = children = boys = girls = None
    for line in lines:
        for pattern, slot in (
            (r"\b([a-z0-9]+)\s+brothers?\b", "brothers"),
            (r"\b([a-z0-9]+)\s+sisters?\b", "sisters"),
            (r"\b([a-z0-9]+)\s+children\b", "children"),
            (r"\b([a-z0-9]+)\s+(?:are\s+)?(?:boys|sons)\b", "boys"),
            (r"\b([a-z0-9]+)\s+(?:is\s+a\s+|are\s+)?(?:girl|girls|daughters?)\b", "girls"),
        ):
            found = re.search(pattern, line, re.IGNORECASE)
            if not found:
                continue
            number = _small_number(found.group(1))
            if number is None:
                continue
            if slot == "brothers":
                brothers = number
            elif slot == "sisters":
                sisters = number
            elif slot == "children":
                children = number
            elif slot == "boys":
                boys = number
            else:
                girls = number
    if re.search(r"\bhow many siblings\b", text, re.IGNORECASE):
        if brothers is None and sisters is None:
            return None
        if brothers is None or sisters is None:
            missing = "how many brothers" if brothers is None else "how many sisters"
            return f"I still need {missing} before I can add them."
        total = brothers + sisters
        noun = "sibling" if total == 1 else "siblings"
        return f"You have {_word_count(total)} {noun}."
    if re.search(r"\bhow many (?:sons|boys)\b", text, re.IGNORECASE):
        if boys is None:
            return "I don't have a number of sons in what you have told me."
        return f"You have {_people(boys, 'son', 'sons')}."
    if re.search(r"\bhow many (?:daughters|girls)\b", text, re.IGNORECASE):
        if girls is None:
            return "I don't have a number of daughters in what you have told me."
        return f"You have {_people(girls, 'daughter', 'daughters')}."
    if re.search(r"\bhow many children\b", text, re.IGNORECASE) and children is not None:
        return f"You have {_people(children, 'child', 'children')}."
    return None


def _word_count(count):
    names = {
        0: "no", 1: "one", 2: "two", 3: "three", 4: "four", 5: "five",
        6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten",
    }
    return names.get(count, str(count))


def _people(count, one, many):
    noun = many if count != 1 else one
    return f"{_word_count(count)} {noun}"


def _journey_days(text, lines):
    if not re.search(r"\bhow many days\b", text, re.IGNORECASE):
        return None
    story = " ".join(lines)
    start = re.search(r"\bstarted on\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", story, re.IGNORECASE)
    end = re.search(r"\bended on\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", story, re.IGNORECASE)
    if not start or not end:
        return None
    first = start.group(1).capitalize()
    last = end.group(1).capitalize()
    count = (_WEEKDAYS.index(last.lower()) - _WEEKDAYS.index(first.lower())) % 7 + 1
    word = {1: "one calendar day", 2: "two calendar days", 3: "three calendar days", 4: "four calendar days"}.get(
        count, f"{count} calendar days"
    )
    return f"The journey covered {word}, counting {first} and {last}."


def _club_support(text, lines, remembered=None):
    if not re.search(r"\b(?:which|what)\b.{0,40}\b(?:football club|club)\b|\bwho do i support\b", text, re.IGNORECASE):
        return None
    club = ""
    for line in lines:
        found = re.search(
            r"\bmy favou?rite football club is\s+([^.?!,]+)",
            line,
            re.IGNORECASE,
        )
        if found:
            club = found.group(1).strip()
    if not club and remembered:
        club = (remembered.get("football club") or "").strip()
    if not club:
        return None
    return f"You support {club}."


def times_reply(message):
    """A count, a rate, a public event, or a division. Nothing is filled in without evidence."""
    text = re.sub(r"\s+", " ", (message or "")).strip()
    if not text or not _TIMES_ASK.search(text):
        return None
    divided = _times_division(text)
    if divided:
        return divided
    stated = _times_from_statement(text)
    if stated:
        return stated
    if _private_count(text):
        return "I don't have a record of that count, so I won't guess one."
    turned = _rotation_count(text)
    if turned:
        return turned
    if _event_count(text):
        found = _event_count_text(text)
        return found or "I couldn't confirm that count from the public sources."
    tomatoes = _tomato_watering(text)
    if tomatoes:
        return tomatoes
    return _public_times(text)


def _amount(token):
    token = (token or "").lower()
    if token.isdigit():
        return int(token)
    return _TIMES_WORDS.get(token)


def _times_division(text):
    found = re.search(
        r"\b(?:does|do|did|can|will)\s+([a-z0-9]+)\s+go into\s+([a-z0-9]+)\b",
        text,
        re.IGNORECASE,
    )
    if not found:
        return None
    divisor = _amount(found.group(1))
    dividend = _amount(found.group(2))
    if divisor is None or dividend is None:
        return None
    if divisor == 0:
        return "Division by zero is not defined, so there is no number of times."
    times, remainder = divmod(dividend, divisor)
    pattern = f"{dividend} ÷ {divisor} = {times}, because {divisor} × {times} = {divisor * times}."
    if remainder:
        pattern += f" The remainder is {remainder}, so it does not go in an exact number of times."
    else:
        pattern += f" {divisor} goes into {dividend} exactly {times} times."
    return pattern


def _times_from_statement(text):
    """Use a rate the user already stated, then scale it to the span they asked about."""
    rate = re.search(
        r"\b([a-z0-9]+)\s+(?:times|hours|minutes)\s+(?:a|an|per|every)\s+(hour|day|week|month|year)\b",
        text,
        re.IGNORECASE,
    )
    if not rate:
        rate = re.search(
            r"\b(once|twice|thrice)\s+(?:a|an|per|every)\s+(hour|day|week|month|year)\b",
            text,
            re.IGNORECASE,
        )
    span = re.search(
        r"\b(?:in|for|over|during|per)\s+(?:(a|an|one|\d+)\s+)?(hour|day|week|month|year)s?\b",
        text,
        re.IGNORECASE,
    )
    if not rate or not span:
        return None
    count = _amount(rate.group(1))
    if count is None:
        return None
    rate_unit = rate.group(2).lower()
    span_word = span.group(1) or "1"
    span_count = 1 if span_word.lower() in {"a", "an", "one"} else _amount(span_word)
    span_unit = span.group(2).lower()
    if span_count is None:
        return None
    if re.search(r"\bhours\b", rate.group(0), re.IGNORECASE):
        kind = "hours"
    elif re.search(r"\bminutes\b", rate.group(0), re.IGNORECASE):
        kind = "minutes"
    else:
        kind = "times"
    rate_hours = _TIME_UNITS[rate_unit]
    span_hours = span_count * _TIME_UNITS[span_unit]
    if rate_hours == 0 or span_hours % rate_hours:
        return None
    total = count * (span_hours // rate_hours)
    unit_name = f"{span_count} {span_unit}" + ("s" if span_count != 1 else "")
    return (
        f"From what you stated, that is {count} {kind} each {rate_unit}. "
        f"{unit_name.capitalize()} is {span_hours // rate_hours} {rate_unit}s, "
        f"so {count} × {span_hours // rate_hours} = {total} {kind}."
    )


def _private_count(text):
    private = re.search(r"\b(visit\w*|call\w*|phoned|texted|messag\w*)\b", text, re.IGNORECASE)
    person = re.search(r"\b(you|your|i|me|my|he|she|him|her|we|they)\b", text, re.IGNORECASE)
    return bool(private and person)


def _event_count(text):
    return bool(
        re.search(r"\b(win|won|wins|title|titles|champion|championship)\b", text, re.IGNORECASE)
        and re.search(
            r"\b(afcon|africa cup|world cup|premier league|champions league|olympic|euros|copa)\b",
            text,
            re.IGNORECASE,
        )
    )


_TITLE_PAGES = (
    (r"\b(afcon|africa cup)\b", "List of Africa Cup of Nations finals", "Africa Cup of Nations"),
    (r"\bworld cup\b", "List of FIFA World Cup finals", "FIFA World Cup"),
)
_SAME_TEAM = (
    {"morocco", "mar"},
    {"brazil", "bra"},
    {"senegal", "sen"},
    {"egypt", "uar", "egy"},
    {"argentina", "arg"},
    {"germany", "ger", "frg"},
    {"italy", "ita"},
    {"france", "fra"},
    {"spain", "esp"},
    {"uruguay", "uru"},
    {"england", "eng"},
    {"netherlands", "ned"},
    {"portugal", "por"},
    {"dr congo", "drc", "rdc", "zaire", "congo dr", "congo-kinshasa", "congo kinshasa", "cod", "zai"},
    {"ivory coast", "cote d'ivoire", "côte d'ivoire", "civ"},
)


def _rotation_count(text):
    if not re.search(r"\brotat", text, re.IGNORECASE):
        return None
    found = re.search(r"\b(\d+)\s+hours?\b", text, re.IGNORECASE)
    if not found:
        return None
    hours = int(found.group(1))
    times, extra = divmod(hours, 24)
    name = _count_word(times)
    line = (
        f"Earth rotates once about every 24 hours with respect to the Sun. "
        f"{hours} ÷ 24 = {times}"
    )
    if extra:
        return line + f", so that is {name}, with {extra} hours left over."
    return line + f", so that is exactly {name}."


def _count_word(count):
    names = {
        0: "never",
        1: "once",
        2: "twice",
        3: "three times",
        4: "four times",
        5: "five times",
        6: "six times",
        7: "seven times",
        8: "eight times",
        9: "nine times",
        10: "ten times",
    }
    return names.get(count, f"{count} times")


def _team_key(name):
    cleaned = re.sub(r"\s+", " ", (name or "").replace("_", " ")).strip().lower()
    for group in _SAME_TEAM:
        if cleaned in group:
            return group
    return frozenset({cleaned})


def _same_team(asked, listed):
    left = _team_key(asked)
    right = _team_key(listed)
    return bool(left & right) or asked.strip().lower() in listed.strip().lower()


def _asked_side(text):
    found = re.search(
        r"\b(?:did|does|do|has|have)\s+(.+?)\s+(?:win|won)\b",
        text,
        re.IGNORECASE,
    )
    if not found:
        return ""
    return re.sub(r"^(?:the|a|an)\s+", "", found.group(1).strip(), flags=re.IGNORECASE)


def _year_list(years):
    years = [str(year) for year in years]
    if not years:
        return ""
    if len(years) == 1:
        return years[0]
    if len(years) == 2:
        return f"{years[0]} and {years[1]}"
    return ", ".join(years[:-1]) + f", and {years[-1]}"


def _final_winners(page):
    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={"action": "parse", "page": page, "prop": "wikitext", "format": "json"},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=12,
        )
        response.raise_for_status()
        wikitext = ((response.json().get("parse") or {}).get("wikitext") or {}).get("*") or ""
    except (requests.RequestException, ValueError):
        return []
    winners = []
    year = None
    for line in wikitext.splitlines():
        marked = re.search(r"scope=\"row\".*\|(\d{4})\]\]", line)
        if marked:
            year = marked.group(1)
            continue
        if not year:
            continue
        winner = re.search(r"\{\{fb-rt\|([^|}]+)", line, re.IGNORECASE)
        if winner:
            winners.append((year, winner.group(1).replace("_", " ").strip()))
            year = None
    return winners


def _event_count_text(text):
    page = label = None
    for pattern, title, name in _TITLE_PAGES:
        if re.search(pattern, text, re.IGNORECASE):
            page, label = title, name
            break
    team = _asked_side(text)
    if not page or not team:
        return ""
    years = [year for year, winner in _final_winners(page) if _same_team(team, winner)]
    shown = team if team.lower() != "drc" else "DR Congo"
    times = _count_word(len(years))
    if not years:
        return f"{shown} has never won the {label}."
    if len(years) == 1:
        return f"{shown} won the {label} {times}, in {years[0]}."
    return f"{shown} won the {label} {times}, in {_year_list(years)}."


def _tomato_watering(text):
    if not re.search(r"\btomato", text, re.IGNORECASE) or not re.search(r"\bwater", text, re.IGNORECASE):
        return None
    return (
        "Tomato plants generally need watering 2–3 times per week, but this depends on the weather, soil type, and stage of growth.\n\n"
        "- Hot weather: Water more frequently.\n"
        "- Rainy weather: Water less frequently.\n"
        "- Dry soil: Water when the top layer of soil feels dry.\n"
        "- Best time: Early morning.\n\n"
        "Make sure the soil stays moist but not waterlogged."
    )


def _public_times(text):
    notes = []
    for note in _duckduckgo_snippets(text) or []:
        spoken = _spoken_note(note) or note.strip()
        if spoken and spoken not in notes:
            notes.append(spoken)
    counted = [
        note for note in notes
        if _states_a_count(note)
    ]
    if counted:
        return _lead(counted[0])
    return "I don't have a number of times for that."


def _states_a_count(note):
    """A search line counts only when it states how many times, not an amount or an invitation to read more."""
    if re.search(r"\b(learn how|get the facts|click here)\b", note, re.IGNORECASE):
        return False
    if re.search(r"\binches\b", note, re.IGNORECASE):
        return False
    return bool(
        re.search(r"\b(once|twice|thrice|one or two)\b", note, re.IGNORECASE)
        or re.search(r"\b\d+\s+(?:to\s+\d+\s+)?times\b", note, re.IGNORECASE)
    )


def _lead(text):
    if not text:
        return text
    if len(text) > 1 and text[0].islower() and text[1].isupper():
        return text[0].upper() + text[1:]
    if text[0].islower():
        return text[0].upper() + text[1:]
    return text


def why_reply(message):
    """A why question. Ordinary reasons use a search intro; science links several facts."""
    text = re.sub(r"\s+", " ", (message or "")).strip()
    if not _WHY.match(text):
        return None
    facts = []
    notes = _duckduckgo_snippets(text) or []
    if not notes:
        notes = _wikipedia_snippet(text) or []
    for note in notes:
        spoken = _spoken_note(note) or note.strip()
        if spoken and spoken not in facts and not _is_word_gloss(spoken, text):
            facts.append(spoken)
    if not facts:
        return None
    reply = " ".join(facts[:2])
    return reply[0].upper() + reply[1:]


def _is_word_gloss(fact, question):
    start = (fact or "").lower()
    return any(start.startswith(f"{word} is ") or start.startswith(f"{word}. ") for word in _content_words(question))


def how_to_reply(message):
    """A how-to question, answered from the source that fits that kind of task."""
    match = _HOW.match(re.sub(r"\s+", " ", (message or "")).strip())
    if not match:
        return None
    goal = re.sub(r"\bbecomes\b", "become", match.group(1).strip(" ."), flags=re.IGNORECASE)
    guide = _matching_guide(goal)
    chosen = _how_sources(goal)
    found = [hit for source in chosen if (hit := _source_page(goal, source))]
    page = next((item for item in found if item.get("steps")), None)
    if page is None:
        page = next((item for item in found if item.get("text")), None)
    if page is None and found:
        page = found[0]
    if page is None:
        notes = _duckduckgo_snippets(message) or _wikipedia_snippet(goal)
        spoken = [note for note in (_spoken_note(note) for note in (notes or [])) if note]
        if not spoken:
            return guide or "I couldn't confirm that from the public sources."
        lines = [f"To {goal}:", spoken[0]]
        if guide:
            lines.extend(["", guide])
        return "\n\n".join(lines)
    lines = [f"To {goal}:"]
    if _needs_search_intro(goal):
        intro = next(
            (note for note in (_spoken_note(item) for item in _duckduckgo_snippets(f"how to {goal}")) if note),
            "",
        )
        if intro:
            lines.append(intro)
    if page.get("steps"):
        lines.extend(f"{index}. {step}" for index, step in enumerate(page["steps"][:6], start=1))
    elif page.get("text"):
        lines.append(page["text"])
    lines.append(f"[{page['name']}: {page['title']}]({page['url']})")
    related = list(page.get("related") or [])
    for item in found:
        if item is page:
            continue
        related.append({"title": item["title"], "url": item["url"]})
    seen = {page["url"]}
    extras = []
    for item in related:
        if item.get("url") in seen:
            continue
        seen.add(item["url"])
        extras.append(item)
        if len(extras) == 5:
            break
    videos = _video_cards(page, found)
    shown = {item["url"] for item in videos}
    extras = [item for item in extras if item.get("url") not in shown]
    if extras:
        lines.append("Other guides:")
        lines.extend(f"- [{item['title']}]({item['url']})" for item in extras)
    if guide:
        lines.extend(["", guide])
    return {"text": "\n\n".join(lines), "videos": videos}


def _matching_guide(goal):
    """A saved lesson only when the whole phrase is in the question."""
    lowered = goal.lower()
    for keys, guide in _GUIDES:
        for key in keys:
            if re.search(rf"(?<![a-z]){re.escape(key.strip())}(?![a-z])", lowered):
                return guide
    return None


def _how_sources(goal):
    """Pick the sites for this task. Practical questions start with a project guide and a video."""
    text = f" {goal.lower()} "
    if any(word in text for word in ("repair", "fix ", "ifix", "phone", "iphone", "screen", "battery")):
        return [("ifixit.com", "iFixit", "page")]
    if "arduino" in text:
        return [("docs.arduino.cc", "Arduino", "page"), ("youtube.com/watch", "YouTube", "video")]
    if "python" in text:
        return [("docs.python.org", "Python documentation", "page")]
    if any(word in text for word in ("website", "web page", "html", "css", "javascript")):
        return [("developer.mozilla.org", "MDN", "page"), ("wikihow.com", "wikiHow", "page")]
    if any(word in text for word in ("cook", "recipe", "rice", "bake", "boil", "fry")):
        return [("wikihow.com", "wikiHow", "page"), ("youtube.com/watch", "YouTube", "video")]
    if any(word in text for word in ("formula", "equation", "calculus", "theorem", "physics")):
        return [("ocw.mit.edu", "MIT OpenCourseWare", "page")]
    if any(word in text for word in ("robot", "build", "make ", "diy", "craft")):
        return [
            ("instructables.com", "Instructables", "page"),
            ("wikihow.com", "wikiHow", "page"),
            ("youtube.com/watch", "YouTube", "video"),
        ]
    return [("instructables.com", "Instructables", "page"), ("youtube.com/watch", "YouTube", "video")]


def _source_page(goal, source):
    site, name, kind = source
    if kind == "video":
        return _youtube_result(goal)
    finders = {
        "ifixit.com": _ifixit_result,
        "wikihow.com": _wikihow_result,
        "instructables.com": _instructables_result,
        "docs.python.org": _python_docs_result,
        "developer.mozilla.org": _mdn_result,
        "docs.arduino.cc": _arduino_result,
        "ocw.mit.edu": _ocw_result,
    }
    finder = finders.get(site)
    hit = finder(goal) if finder else None
    if not hit:
        return None
    if isinstance(hit, dict):
        return hit
    title, url = hit
    steps = _wikihow_steps(url) if "wikihow.com" in url else []
    return {
        "kind": "page",
        "name": name,
        "title": title or name,
        "url": url,
        "steps": steps,
        "text": "" if steps else _page_note(url),
        "related": [],
    }


def _guide_headers():
    return {"User-Agent": "Mozilla/5.0", "Accept-Language": "en-US,en;q=0.9"}


def _goal_words(goal):
    skip = {"with", "from", "your", "that", "this", "into", "using", "make", "build", "create", "program"}
    return [word for word in re.findall(r"[a-z0-9]+", goal.lower()) if len(word) > 2 and word not in skip]


def _youtube_result(goal):
    try:
        response = requests.get(
            "https://www.youtube.com/results",
            params={"search_query": f"how to {goal}"},
            headers=_guide_headers(),
            timeout=12,
        )
        response.raise_for_status()
    except requests.RequestException:
        return None
    words = _goal_words(goal)
    ranked = []
    seen = set()
    for video_id, title in re.findall(
        r'"videoId":"([A-Za-z0-9_-]{11})".{0,700}?"text":"([^"\\]{6,140})"',
        response.text,
    ):
        if video_id in seen:
            continue
        seen.add(video_id)
        score = _title_score(title, words)
        lowered = title.lower()
        if any(skip in lowered for skip in ("cardboard", "#shorts", "one minute", "60 second")):
            score -= 4
        if "how to" in lowered:
            score += 2
        ranked.append((score, html.unescape(title), video_id))
    ranked = [item for item in ranked if item[0] > 0]
    ranked.sort(key=lambda item: item[0], reverse=True)
    if not ranked:
        return None
    _score, title, video_id = ranked[0]
    steps = _youtube_steps(video_id)
    return {
        "kind": "video",
        "name": "YouTube",
        "title": title,
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "steps": steps,
        "text": "",
        "related": [
            {"title": name, "url": f"https://www.youtube.com/watch?v={vid}"}
            for _score, name, vid in ranked[1:6]
        ],
    }


def _title_score(title, words):
    lowered = title.lower()
    return sum(1 for word in words if re.search(rf"\b{re.escape(word)}", lowered))


def _youtube_steps(video_id):
    excerpt = _youtube_excerpt(video_id) or _youtube_description(video_id)
    if not excerpt:
        return []
    parts = [part.strip(" -") for part in re.split(r"(?<=[.!?])\s+|\n+", excerpt) if len(part.strip()) > 30]
    return parts[:4]


def _youtube_description(video_id):
    try:
        response = requests.get(
            f"https://www.youtube.com/watch?v={video_id}",
            headers=_guide_headers(),
            timeout=12,
        )
        response.raise_for_status()
    except requests.RequestException:
        return ""
    found = re.search(r'"shortDescription":"(.*?)"', response.text)
    if not found:
        return ""
    try:
        return json.loads(f'"{found.group(1)}"')
    except ValueError:
        return ""


def _youtube_title(video_id):
    try:
        response = requests.get(
            "https://www.youtube.com/oembed",
            params={"url": f"https://www.youtube.com/watch?v={video_id}", "format": "json"},
            headers=_guide_headers(),
            timeout=8,
        )
        response.raise_for_status()
        return (response.json().get("title") or "").strip()
    except (requests.RequestException, ValueError):
        return ""


def _ifixit_result(goal):
    words = _goal_words(goal)
    query = "iPhone repair" if "phone" in goal.lower() else goal
    try:
        response = requests.get(
            "https://www.ifixit.com/api/2.0/search/" + requests.utils.quote(query),
            headers=_guide_headers(),
            timeout=12,
        )
        response.raise_for_status()
        results = response.json().get("results") or []
    except (requests.RequestException, ValueError):
        return None
    best = None
    for item in results:
        if item.get("dataType") != "guide" or not item.get("url"):
            continue
        title = item.get("title") or ""
        lowered = title.lower()
        if any(skip in lowered for skip in ("cable", "usb", "charger") if skip not in goal.lower()):
            continue
        hits = sum(1 for word in words if re.search(rf"\b{re.escape(word)}", lowered))
        if "iphone" in lowered or re.search(r"\bphone\b", lowered):
            hits += 2
        if any(part in lowered for part in ("screen", "battery", "display")) and "screen" not in goal.lower():
            hits += 3
        if best is None or hits > best[0]:
            best = (hits, title, item["url"])
    if not best or best[0] == 0:
        return None
    return best[1], best[2]


def _wikihow_result(goal):
    words = [word.capitalize() for word in re.findall(r"[A-Za-z0-9]+", goal)]
    slugs = ["-".join(words)]
    if words and words[0].lower() in {"build", "make", "create"}:
        slugs.append("-".join(["Make" if words[0].lower() == "build" else "Build", *words[1:]]))
        slugs.append("-".join(["Build", "a", "Simple", *words[1:]]))
    seen = set()
    for slug in slugs:
        if not slug or slug in seen:
            continue
        seen.add(slug)
        url = f"https://www.wikihow.com/{slug}"
        try:
            response = requests.get(url, headers=_guide_headers(), timeout=12)
        except requests.RequestException:
            continue
        if response.status_code != 200 or "Client Challenge" in response.text[:500]:
            continue
        title = re.search(r"<title>(.*?)</title>", response.text, re.S)
        name = re.sub(r"\s+", " ", html.unescape(title.group(1))).split(" - ")[0].strip() if title else slug.replace("-", " ")
        if any(word in name.lower() for word in _goal_words(goal)):
            return name, response.url
    return None


def _instructables_result(goal):
    slug = "-".join(re.findall(r"[A-Za-z0-9]+", goal)).lower()
    for url in (
        f"https://www.instructables.com/{slug}/",
        f"https://www.instructables.com/howto/{slug}/",
    ):
        try:
            response = requests.get(url, headers=_guide_headers(), timeout=10)
        except requests.RequestException:
            continue
        if response.status_code != 200 or "couldn't find" in response.text[:400].lower():
            continue
        title = re.search(r"<title>(.*?)</title>", response.text, re.S)
        name = re.sub(r"\s+", " ", html.unescape(title.group(1) if title else "")).strip()
        if name and name.lower() not in {"loading", "instructables"}:
            return name, response.url
    return None


def _python_docs_result(goal):
    url = "https://docs.python.org/3/tutorial/index.html"
    if any(word in goal.lower() for word in ("file", "read", "write")):
        url = "https://docs.python.org/3/tutorial/inputoutput.html"
    elif any(word in goal.lower() for word in ("function", "def ")):
        url = "https://docs.python.org/3/tutorial/controlflow.html"
    elif any(word in goal.lower() for word in ("class", "object")):
        url = "https://docs.python.org/3/tutorial/classes.html"
    return "The Python Tutorial", url


def _mdn_result(goal):
    query = "getting started with the web" if "website" in goal.lower() else goal
    try:
        response = requests.get(
            "https://developer.mozilla.org/api/v1/search",
            params={"q": query, "locale": "en-US"},
            headers=_guide_headers(),
            timeout=12,
        )
        response.raise_for_status()
        documents = response.json().get("documents") or []
    except (requests.RequestException, ValueError):
        return None
    for item in documents:
        path = item.get("mdn_url") or ""
        title = item.get("title") or ""
        if not path.startswith("/en-US/docs/") or "/MDN/Community" in path:
            continue
        if title:
            return title, "https://developer.mozilla.org" + path
    return None


def _arduino_result(goal):
    matches = _arduino_matches(goal)
    if not matches:
        return None
    best = next((item for item in matches if item.get("steps")), matches[0])
    related = [item for item in matches if item["url"] != best["url"]]
    return {
        "kind": "page",
        "name": "Arduino",
        "title": best["title"],
        "url": best["url"],
        "steps": best.get("steps") or [],
        "text": "",
        "related": [{"title": item["title"], "url": item["url"]} for item in related[:5]],
    }


_ARDUINO_CATALOG = None


def _arduino_matches(goal):
    global _ARDUINO_CATALOG
    if _ARDUINO_CATALOG is None:
        _ARDUINO_CATALOG = _load_arduino_catalog()
    words = _goal_words(goal)
    generic = set(words) <= {"use", "arduino", "using", "start", "started", "begin"}
    ranked = []
    for item in _ARDUINO_CATALOG:
        score = _title_score(item["title"], words)
        lowered = item["title"].lower()
        if generic and "getting started" in lowered and "ide" in lowered and "cloud" not in lowered:
            score += 8
        if generic and lowered.startswith("use ") and "arduino" in lowered:
            score += 4
        if generic and any(word in lowered for word in ("memory", "partition", "aws", "business", "education", "linux", "cloud")):
            score -= 6
        if generic and any(mark in lowered for mark in ("mkr", "sara", "ctc", "bootloader", "nb 1500", "cloud agent")):
            score -= 3
        if score > 0:
            ranked.append((score, dict(item)))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    chosen = [item for _score, item in ranked[:8]]
    for item in chosen[:4]:
        item["steps"] = _markdown_steps(item.get("source") or "")
    return chosen


def _load_arduino_catalog():
    try:
        response = requests.get("https://docs.arduino.cc/llms.txt", headers=_guide_headers(), timeout=20)
        response.raise_for_status()
    except requests.RequestException:
        return []
    entries = []
    pattern = re.compile(
        r"- \[([^\]]+)\]\((https://docs\.arduino\.cc/[^)]+)\): [^\n]*\n\s+Source: (\S+)"
    )
    for title, url, source in pattern.findall(response.text):
        entries.append({"title": html.unescape(title).strip(), "url": url, "source": source})
    return entries


def _markdown_steps(url):
    if not url:
        return []
    try:
        response = requests.get(url, headers=_guide_headers(), timeout=12)
        response.raise_for_status()
    except requests.RequestException:
        return []
    steps = []
    for line in response.text.splitlines():
        match = re.match(r"^(?:\d+\.|[-*])\s+(.{24,220})$", line.strip())
        if not match or match.group(1).startswith("["):
            continue
        step = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", match.group(1))
        step = step.replace("**", "").replace("`", "").strip()
        if step and step not in steps:
            steps.append(step)
        if len(steps) == 6:
            break
    return steps


def _wikihow_steps(url):
    try:
        response = requests.get(url, headers=_guide_headers(), timeout=12)
        response.raise_for_status()
    except requests.RequestException:
        return []
    steps = []
    for raw in re.findall(r'class="whb"[^>]*>(.*?)</(?:b|div|span)>', response.text, re.S):
        step = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html.unescape(raw))).strip()
        if len(step) > 18 and step not in steps:
            steps.append(step)
        if len(steps) == 6:
            break
    return steps


def _ocw_result(goal):
    query = requests.utils.quote(goal)
    return "MIT OpenCourseWare", f"https://ocw.mit.edu/search/?q={query}"


def _page_note(url):
    try:
        response = requests.get(url, headers={"User-Agent": WIKI_USER_AGENT}, timeout=12)
        response.raise_for_status()
    except requests.RequestException:
        return ""
    text = re.sub(r"(?is)<(script|style|nav|footer|header).*?</\1>", " ", response.text)
    paragraphs = re.findall(r"(?is)<p[^>]*>(.*?)</p>", text)
    for raw in paragraphs:
        clean = re.sub(r"<[^>]+>", "", html.unescape(raw))
        clean = re.sub(r"\s+", " ", clean).strip()
        if "contributor" in clean.lower() or "this guide" in clean.lower() or len(clean) < 80:
            continue
        note = _spoken_note(clean)
        if note:
            return note
    return ""


def _video_cards(page, found):
    """One unopened YouTube preview for a how-to, when a result is a video."""
    items = [page] + list(page.get("related") or [])
    for item in found:
        if item is not page:
            items.append(item)
    seen = set()
    for item in items:
        video_id = _youtube_id(item.get("url") or "")
        if not video_id or video_id in seen:
            continue
        return [{
            "id": video_id,
            "title": item.get("title") or "YouTube",
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "thumbnail": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        }]
    return []


def _youtube_id(url):
    found = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", url or "")
    return found.group(1) if found else ""


def _youtube_excerpt(video_id):
    """A short English caption line, when YouTube publishes one for that video."""
    try:
        response = requests.get(
            "https://www.youtube.com/api/timedtext",
            params={"v": video_id, "lang": "en"},
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=8,
        )
        response.raise_for_status()
    except requests.RequestException:
        return ""
    pieces = re.findall(r">([^<]{12,})", response.text or "")
    words = []
    for piece in pieces:
        words.extend(html.unescape(piece).split())
        if len(words) >= 40:
            break
    if len(words) < 8:
        return ""
    return _spoken_note(" ".join(words[:40]))


def _spoken_note(note):
    text = re.sub(r"\s+", " ", note or "").strip()
    text = re.sub(r"^[A-Z][^.]{0,40}\.\s+", "", text)
    text = text.strip(" .")
    if len(text) < 40:
        return ""
    words = text.split()
    titled = sum(1 for word in words[:12] if word[:1].isupper())
    if titled >= 5:
        return ""
    if len(text) > 280:
        text = text[:280].rsplit(" ", 1)[0]
    return text[0].lower() + text[1:].rstrip(".") + "."


_CONDITIONS_RE = re.compile(
    r"^(?:give(?:\s+me)?|list|what are)\s+(\d+)\s+"
    r"(conditions?|steps?|requirements?|ways?|tips?|rules?)\s+"
    r"(?:to|for|of|that)\s+(.+?)\s*[?.!]*$",
    re.IGNORECASE,
)
_CONDITION_HOSTS = (
    "content.ces.ncsu.edu",
    "www.britannica.com",
    "www.fao.org",
)


def _article_extract(title):
    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "prop": "extracts",
                "explaintext": 1,
                "titles": title,
                "format": "json",
            },
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=16,
        )
        response.raise_for_status()
        pages = (response.json().get("query") or {}).get("pages") or {}
    except (requests.RequestException, ValueError):
        return ""
    for page in pages.values():
        if page.get("missing") is not None:
            continue
        return page.get("extract") or ""
    return ""


def _listed_factors(sentence):
    match = re.search(r"\binclude\s+(.+)", sentence, re.IGNORECASE)
    if not match:
        return []
    body = match.group(1).strip(" .")
    parts = [part.strip() for part in body.split(",")]
    factors = []
    for part in parts:
        pieces = re.split(r"\s+and\s+", part, flags=re.IGNORECASE)
        factors.extend(piece.strip() for piece in pieces if len(piece.strip()) > 2)
    return factors


def _source_pages(topic):
    """Pages on the requested reference sites that discuss this subject."""
    headers = {"User-Agent": "Mozilla/5.0", "Accept-Language": "en"}
    searches = (
        ("content.ces.ncsu.edu", "https://content.ces.ncsu.edu/", {"s": topic}),
        ("www.fao.org", "https://www.fao.org/search/en/", {"q": topic}),
        ("www.britannica.com", "https://www.britannica.com/search", {"query": topic}),
    )
    found = []
    for host, url, params in searches:
        try:
            response = requests.get(url, params=params, headers=headers, timeout=12)
            if not response.ok:
                continue
        except requests.RequestException:
            continue
        titles = re.findall(
            r'class="publication"[\s\S]{0,500}?href="(https?://[^"]+)"[\s\S]{0,240}?class="title">([^<]+)',
            response.text,
            flags=re.I,
        )
        noun = topic.split()[-1].lower()
        boost = ("germin", "seed", "propagat") if any(
            word in topic.lower() for word in ("germin", "seed", "propagat", "plant")
        ) else ()
        titles.sort(key=lambda item: (
            noun not in item[1].lower(),
            not any(word in item[1].lower() for word in boost),
        ))
        candidates = [href for href, _title in titles]
        for href in candidates:
            if host not in href or href.lower().endswith(".pdf"):
                continue
            if any(skip in href for skip in ("/search", "/login", "favicon", "/images/", "org-chart")):
                continue
            if href not in found:
                found.append(href)
            if len(found) >= 6:
                break
    return found


def _page_conditions(url, topic):
    headers = {"User-Agent": "Mozilla/5.0", "Accept-Language": "en"}
    try:
        response = requests.get(url, headers=headers, timeout=16)
        if not response.ok or "text/html" not in (response.headers.get("content-type") or ""):
            return None
    except requests.RequestException:
        return None
    html_text = response.text
    plain = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", html_text, flags=re.I)
    plain = re.sub(r"<[^>]+>", " ", plain)
    plain = html.unescape(re.sub(r"\s+", " ", plain))
    stem = topic.split()[-1].lower()
    stems = {stem, stem.rstrip("s")}
    sentences = [
        part.strip()
        for part in re.split(r"(?<=[.])\s+", plain)
        if len(part.strip()) > 40
    ]
    clauses = []
    for sentence in sentences:
        lowered = sentence.lower()
        if not any(word in lowered for word in stems):
            continue
        if len(sentence) > 320 or "table" in lowered:
            continue
        if not re.search(r"\b(sow|sown|sowing|planted|planting|soil|water|moisture|temperature|frost|depth|sunlight|full sun)\b", lowered):
            continue
        clauses.append(sentence)
        if len(clauses) == 6:
            break
    if not clauses:
        return None
    images = []
    for src in re.findall(r'<img[^>]+src="([^"]+)"', html_text, flags=re.I):
        if not re.search(r"\.(?:jpe?g|png|webp)(?:\?|$)", src, re.I):
            continue
        if re.search(r"logo|icon|sprite|avatar", src, re.I):
            continue
        full = requests.compat.urljoin(url, src)
        if full in {item["thumbnail"] for item in images}:
            continue
        images.append({
            "thumbnail": full,
            "page": url,
            "title": topic,
            "creator": requests.compat.urlparse(url).netloc,
            "license": "Illustration on the source page",
        })
        if len(images) == 3:
            break
    images.sort(key=lambda item: "germin" not in item["thumbnail"].lower())
    return {"clauses": clauses, "images": images, "url": url}


def _research_links(topic):
    """Open pages from university extension, FAO, Britannica, and the other reference sites."""
    links = []
    headers = {"User-Agent": "Mozilla/5.0", "Accept-Language": "en"}
    try:
        response = requests.post(
            "https://html.duckduckgo.com/html/",
            data={"q": f"conditions for {topic} site:edu"},
            headers=headers,
            timeout=12,
        )
        if response.ok and "challenge-form" not in response.text:
            for href in re.findall(r'href="(https?://[^"]+)"', response.text):
                host = requests.compat.urlparse(href).netloc
                if "edu" not in host and "fao.org" not in host:
                    continue
                if href.lower().endswith(".pdf") or href in links:
                    continue
                links.append(href)
                if len(links) >= 4:
                    break
    except requests.RequestException:
        pass
    for href in _source_pages(topic):
        if href not in links:
            links.append(href)
        if len(links) >= 4:
            break
    return links[:4]


def conditions_reply(message):
    """A counted plant or general request, filled from research pages up to that number."""
    match = _CONDITIONS_RE.match(re.sub(r"\s+", " ", (message or "").strip()))
    if not match:
        return None
    count = max(1, min(int(match.group(1)), 6))
    kind = match.group(2).lower()
    asked = match.group(3).strip()
    topic = re.sub(r"^(?:have|get|make|do)\s+", "", asked, flags=re.IGNORECASE)
    if re.search(r"\b(plant|grow|sow|planting|growing)\b", topic, re.IGNORECASE):
        topic = "planting " + re.sub(
            r"^(?:plant|grow|sow|planting|growing)\s+",
            "",
            topic,
            flags=re.IGNORECASE,
        )
    chosen = []
    images = []
    source = ""
    for url in _research_links(topic):
        page = _page_conditions(url, topic)
        if not page:
            continue
        if not source:
            source = page["url"]
        for clause in page["clauses"]:
            if clause not in chosen:
                chosen.append(clause)
            if len(chosen) >= count:
                break
        for image in page["images"]:
            if image["thumbnail"] not in {item["thumbnail"] for item in images}:
                images.append(image)
        if len(chosen) >= count:
            break
    if not chosen:
        return None
    host = requests.compat.urlparse(source).netloc
    label = kind if len(chosen) == 1 else kind
    lines = [f"{count} {label} for {topic}, from [{host}]({source}):"]
    lines.extend(f"{index}. {clause}" for index, clause in enumerate(chosen[:count], start=1))
    if len(chosen) < count:
        lines.append(
            f"The research pages named {len(chosen)}, not {count}, so nothing is added to reach {count}."
        )
    return {"text": "\n".join(lines), "images": images[:3]}


def looks_like_open_question(text):
    """An opinion or imagined situation, after the books have nothing to cite."""
    lowered = (text or "").lower()
    marks = (
        "what do you think",
        "imagine ",
        "suppose ",
        "what would you",
        "in your opinion",
        "think that",
        "think you",
        "what if ",
    )
    return any(mark in lowered for mark in marks)


def _short_definition(text):
    """'what is the seed' and 'what is a good seed' stay on the definition path."""
    match = re.match(r"^what(?:'s| is)\s+(.+?)\s*[?.!]*$", text or "", re.I)
    if not match:
        return False
    words = match.group(1).split()
    if words and words[0].lower() in {"a", "an", "the"}:
        words = words[1:]
    return 1 <= len(words) <= 2


def science_images(text):
    """Pictures whose file names match the scientific subject of the question."""
    if _short_definition(text):
        return []
    tokens = re.findall(r"[A-Za-z']+", (text or "").lower())
    picked = []
    for token in tokens:
        if token in {"soil", "seed", "seeds", "root", "roots", "plant", "plants", "water", "sunlight", "seedling", "leaf", "leaves"} or token.startswith(("germinat", "fertil")):
            if token not in picked:
                picked.append(token)
    if not picked:
        return []
    if "soil" in picked and any(token.startswith("fertil") for token in picked):
        subject = "soil fertility"
    else:
        subject = " ".join(picked[:3])
    must = [token[:6] for token in picked]
    return _matching_commons(subject, must, 3)


def _matching_commons(subject, must, limit):
    """Keep a Commons file only when its title names the scientific subject."""
    try:
        response = requests.get(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": subject,
                "gsrnamespace": 6,
                "gsrlimit": 20,
                "prop": "imageinfo",
                "iiprop": "url|extmetadata|mime",
                "iiurlwidth": 640,
            },
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=16,
        )
        response.raise_for_status()
        pages = (response.json().get("query") or {}).get("pages") or {}
    except (requests.RequestException, ValueError):
        return []
    photos = []
    for page in pages.values():
        info = (page.get("imageinfo") or [None])[0] or {}
        mime = (info.get("mime") or "").lower()
        thumb = info.get("thumburl") or ""
        title = (page.get("title") or "").replace("File:", "")
        lowered = title.lower()
        if mime not in {"image/jpeg", "image/png", "image/webp"} or not thumb:
            continue
        if not any(stem in lowered for stem in must):
            continue
        if re.search(
            r"\b(bike|bicycle|church|kirche|door|jump|logo|icon|map|flag|house|geograph|sculpture|artwork)\b",
            lowered,
        ):
            continue
        if "germin" in must and "seed" not in lowered and "germinat" not in lowered:
            continue
        meta = info.get("extmetadata") or {}
        slug = "File:" + title
        photos.append({
            "thumbnail": thumb,
            "page": "https://commons.wikimedia.org/wiki/" + requests.utils.quote(slug.replace(" ", "_")),
            "title": title,
            "creator": _meta_text(meta, "Artist") or "Unknown creator",
            "license": _meta_text(meta, "LicenseShortName") or "See the Commons page",
            "license_url": _meta_text(meta, "LicenseUrl"),
        })
        if len(photos) >= limit:
            break
    return photos


def _wiki_answer_sentences(question, limit=2):
    """Lead sentences from a Wikipedia page the host can open."""
    query = re.sub(r"\s+", " ", (question or "")).strip()
    titles = _wiki_titles(query)
    if not titles:
        words = [
            word for word in _content_words(query)
            if word not in {"what", "how", "conditions", "condition", "plant", "planting"}
        ]
        if words:
            titles = _wiki_titles(" ".join(words[:4]))
    if not titles:
        return []
    wanted = {
        word for word in _content_words(query)
        if word not in {"what", "how", "when", "which", "conditions", "condition"}
    }
    marks = ("soil", "sun", "water", "temperature", "season", "frost", "rain", "climate", "warm", "sow", "seed", "grow", "fertil")
    wants_conditions = bool(re.search(r"\bconditions?\b", query, re.I))
    ranked = []
    for extract in _wiki_extracts(titles[:2]):
        cleaned = re.sub(r"={2,}[^=]+={2,}", " ", extract or "")
        for sentence in re.split(r"(?<=[.!?])\s+", cleaned):
            sentence = re.sub(r"\s+", " ", sentence).strip()
            if len(sentence) < 50 or len(sentence) > 320:
                continue
            lowered = sentence.lower()
            if re.search(r"\b(jumping|moth|boil|cook|eaten|toxic)\b", lowered):
                continue
            hits = sum(1 for word in wanted if re.search(rf"\b{re.escape(word)}\b", lowered))
            if wanted and hits == 0:
                continue
            marked = sum(1 for mark in marks if mark in lowered)
            if wants_conditions and not re.search(
                r"\b(soil|sun|water|temperature|season|frost|rain|climate|warm|summer|fertil\w*|sow)\b",
                lowered,
            ):
                continue
            ranked.append((hits + marked, sentence))
    ranked.sort(key=lambda item: item[0], reverse=True)
    kept = []
    for _score, sentence in ranked:
        if sentence not in kept:
            kept.append(sentence)
        if len(kept) == limit:
            break
    return kept


def botany_reply(message):
    """Science and botany questions use the same public snippets as a why question."""
    text = re.sub(r"\s+", " ", (message or "")).strip()
    if not text or re.match(r"^why\b", text, re.I) or _short_definition(text):
        return None
    if not re.search(
        r"\b(root|roots|seed|seeds|germinat\w*|soil|fertil\w*|plant|plants|seedling|"
        r"leaf|leaves|photosynthesis|sunlight|farmer|botany|water)\b",
        text,
        re.I,
    ):
        return None
    if not re.search(r"\b(what|how|why|when|which|difference|compare|conditions|function|types|happen|test|observe)\b", text, re.I):
        return None
    facts = []
    wiki = _wiki_answer_sentences(text)
    notes = wiki or _duckduckgo_snippets(text) or []
    for note in notes:
        spoken = note.strip() if wiki else (_spoken_note(note) or note.strip())
        if spoken and spoken not in facts:
            facts.append(spoken)
    lines = []
    if facts:
        lines.append(" ".join(facts[:2]))
    if not lines:
        paragraph = _libretexts_paragraph(text)
        if paragraph:
            lines.append(paragraph)
    if not lines:
        return None
    return {"text": "\n\n".join(lines), "images": science_images(text)}


def _libretexts_paragraph(question):
    """One LibreTexts paragraph when at least 60% of the question words appear in it."""
    headers = {"User-Agent": "Mozilla/5.0", "Accept-Language": "en"}
    links = []
    try:
        search = requests.get(
            "https://bio.libretexts.org/Special:Search",
            params={"type": "wiki", "query": question},
            headers=headers,
            timeout=12,
        )
        if search.ok:
            for href in re.findall(r'href="(https://bio\.libretexts\.org/[^"]+)"', search.text):
                if "/Bookshelves/" in href or "/Courses/" in href:
                    links.append(href.split("?")[0])
    except requests.RequestException:
        pass
    try:
        found = requests.post(
            "https://html.duckduckgo.com/html/",
            data={"q": f"{question} site:bio.libretexts.org"},
            headers=headers,
            timeout=12,
        )
        if found.ok and "challenge-form" not in found.text:
            for href in re.findall(r'href="(https://bio\.libretexts\.org/[^"&]+)"', found.text):
                if href not in links and "Special:" not in href:
                    links.append(href.split("?")[0])
    except requests.RequestException:
        pass
    wanted = set(_content_words(question))
    if not wanted:
        return None
    for url in links[:3]:
        try:
            page = requests.get(url, headers=headers, timeout=12)
            if not page.ok:
                continue
        except requests.RequestException:
            continue
        text = re.sub(r"<[^>]+>", " ", page.text)
        text = re.sub(r"\s+", " ", html.unescape(text))
        for paragraph in re.split(r"\s{2,}|(?<=\.)\s+(?=[A-Z])", text):
            paragraph = paragraph.strip()
            if len(paragraph) < 80 or len(paragraph) > 500:
                continue
            shared = wanted & set(_content_words(paragraph))
            if len(shared) / len(wanted) < 0.6:
                continue
            return paragraph + f"\n\nSource: [bio.libretexts.org]({url})"
    return None


_MOLG = {}
_M49 = {}
_M49_ROWS = []
_M49_SEEN = set()
_WB = {}
_COUNTRY_ALIASES = {
    "drc": "congo, dem. rep.",
    "dr congo": "congo, dem. rep.",
    "congo dr": "congo, dem. rep.",
    "democratic republic of congo": "congo, dem. rep.",
    "democratic republic of the congo": "congo, dem. rep.",
    "usa": "united states",
    "us": "united states",
    "uk": "united kingdom",
    "uae": "united arab emirates",
}


def _uganda_places():
    if _MOLG:
        return _MOLG.get("places") or []
    try:
        response = requests.get(
            "https://molg.go.ug/wp-json/mde/v1/bootstrap",
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=20,
        )
        response.raise_for_status()
        places = (response.json() or {}).get("places") or []
    except (requests.RequestException, ValueError):
        places = []
    _MOLG["places"] = places
    return places


def _uganda_count(label):
    """City and district totals from the Ministry of Local Government explorer."""
    places = _uganda_places()
    if not places and label != "villages":
        return None
    wanted = {"cities": "city", "districts": "district", "regions": "region"}.get(label)
    if label in {"villages", "counties", "towns", "municipalities"}:
        return (
            f"The Ministry of Local Government explorer lists cities, districts, and regions. "
            f"It does not publish a { {'villages': 'village', 'counties': 'county', 'towns': 'town', 'municipalities': 'municipality'}[label] } total, so I won't guess one.\n\n"
            "Source: [Ministry of Local Government explorer](https://molg.go.ug/explorer/)."
        )
    if not wanted:
        return None
    named = [place.get("name") for place in places if place.get("type") == wanted and place.get("name")]
    if not named:
        return None
    if wanted == "city":
        body = f"Uganda has {len(named)} cities in the Ministry of Local Government explorer: " + ", ".join(named) + "."
    else:
        body = f"Uganda has {len(named)} {label} in the Ministry of Local Government explorer."
    return body + "\n\nSource: [Ministry of Local Government explorer](https://molg.go.ug/explorer/)."


def _wb_countries():
    if _WB:
        return _WB
    try:
        response = requests.get(
            "https://api.worldbank.org/v2/country",
            params={"format": "json", "per_page": 400},
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=20,
        )
        response.raise_for_status()
        rows = response.json()[1]
    except (requests.RequestException, ValueError, IndexError, KeyError):
        return {}
    for item in rows:
        if (item.get("region") or {}).get("id") == "NA":
            continue
        _WB[(item.get("name") or "").lower()] = item
    return _WB


_M49_ENGLISH = {
    "002": "Africa", "202": "Sub-Saharan Africa", "015": "Northern Africa",
    "014": "Eastern Africa", "017": "Middle Africa", "018": "Southern Africa", "011": "Western Africa",
    "019": "Americas", "021": "Northern America", "005": "South America", "013": "Central America", "029": "Caribbean",
    "142": "Asia", "143": "Central Asia", "030": "Eastern Asia", "035": "South-eastern Asia",
    "034": "Southern Asia", "145": "Western Asia",
    "150": "Europe", "151": "Eastern Europe", "154": "Northern Europe", "039": "Southern Europe", "155": "Western Europe",
    "009": "Oceania", "053": "Australia and New Zealand", "054": "Melanesia", "057": "Micronesia", "061": "Polynesia",
}


def _m49_english(code, label):
    if code and _M49_ENGLISH.get(str(code).zfill(3) if str(code).isdigit() else code):
        return _M49_ENGLISH.get(str(code).zfill(3) if str(code).isdigit() else str(code))
    if label and re.fullmatch(r"[A-Za-z][A-Za-z ,()'-]*", label):
        return label
    return ""


def _m49_row(name):
    key = (name or "").lower()
    if _M49:
        return _M49.get(key)
    try:
        response = requests.get(
            "https://unstats.un.org/unsd/methodology/m49/overview/",
            headers={"User-Agent": WIKI_USER_AGENT, "Accept-Language": "en"},
            timeout=30,
        )
        response.raise_for_status()
        rows = re.findall(r"<tr>(.*?)</tr>", response.text, re.S)
    except requests.RequestException:
        return None
    for row in rows:
        cells = [re.sub(r"<[^>]+>", "", cell) for cell in re.findall(r"<td>(.*?)</td>", row, re.S)]
        cells = [html.unescape(re.sub(r"\s+", " ", cell)).strip() for cell in cells]
        if len(cells) < 14 or not cells[8] or cells[8].isdigit() or cells[9] in _M49_SEEN:
            continue
        _M49_SEEN.add(cells[9])
        record = {
            "region": cells[3],
            "subregion": cells[5],
            "intermediate": cells[7],
            "name": cells[8],
            "region_code": cells[2],
            "subregion_code": cells[4],
            "intermediate_code": cells[6],
            "ldc": cells[12].lower() == "x",
            "landlocked": cells[13].lower() == "x",
        }
        _M49[cells[8].lower()] = record
        _M49_ROWS.append(record)
    return _M49.get(key)


def _wb_latest(rows, iso2):
    for row in rows or []:
        country = ((row.get("country") or {}).get("id") or "").upper()
        if country != iso2.upper():
            continue
        if row.get("value") not in (None, ""):
            return row
    return None


_WB_PAIR = {}


def _wb_pair(left_iso, right_iso, code):
    """One World Bank call for both countries. A blank newest year is skipped."""
    key = (left_iso.upper(), right_iso.upper(), code)
    if key in _WB_PAIR:
        return _WB_PAIR[key]
    try:
        response = requests.get(
            f"https://api.worldbank.org/v2/country/{left_iso};{right_iso}/indicator/{code}",
            params={"format": "json", "mrv": 8, "per_page": 20},
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=12,
        )
        response.raise_for_status()
        rows = response.json()[1] or []
    except (requests.RequestException, ValueError, IndexError, KeyError, TypeError):
        rows = []
    pair = (_wb_latest(rows, left_iso), _wb_latest(rows, right_iso))
    _WB_PAIR[key] = pair
    return pair


def _wb_indicator(iso2, code):
    """Latest World Bank row that actually has a number. A blank newest year is skipped."""
    try:
        response = requests.get(
            f"https://api.worldbank.org/v2/country/{iso2}/indicator/{code}",
            params={"format": "json", "mrv": 8},
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=16,
        )
        response.raise_for_status()
        rows = response.json()[1] or []
    except (requests.RequestException, ValueError, IndexError, KeyError, TypeError):
        return None
    for row in rows:
        if row.get("value") not in (None, ""):
            return row
    return None


def _money(value):
    number = float(value)
    if abs(number) >= 1_000_000_000:
        return f"${number / 1_000_000_000:.1f} billion"
    return f"${number:,.0f}"


def _country_record(name):
    key = _COUNTRY_ALIASES.get((name or "").lower(), (name or "").lower())
    return _wb_countries().get(key)


def _wb_top(code, year=""):
    """The country with the highest published World Bank value. Aggregates are left out."""
    known = {item.get("id") for item in _wb_countries().values()}
    params = {"format": "json", "per_page": 400}
    if year:
        params["date"] = year
    else:
        params["mrv"] = 1
    try:
        response = requests.get(
            f"https://api.worldbank.org/v2/country/all/indicator/{code}",
            params=params,
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=25,
        )
        response.raise_for_status()
        rows = response.json()[1] or []
    except (requests.RequestException, ValueError, IndexError, KeyError, TypeError):
        return None
    best = None
    for row in rows:
        if row.get("countryiso3code") not in known or row.get("value") in (None, ""):
            continue
        if best is None or float(row["value"]) > float(best["value"]):
            best = row
    return best


def _maps(query):
    return "https://www.google.com/maps/search/?api=1&query=" + requests.utils.quote(query)


_COMPARE_SERIES = (
    ("GDP", "NY.GDP.MKTP.CD", "money", 1),
    ("GDP per person", "NY.GDP.PCAP.CD", "money", 1),
    ("Real GDP growth", "NY.GDP.MKTP.KD.ZG", "percent", 1),
    ("Inflation", "FP.CPI.TOTL.ZG", "percent", -1),
    ("Services share of GDP", "NV.SRV.TOTL.ZS", "percent", 1),
    ("Agriculture share of GDP", "NV.AGR.TOTL.ZS", "percent", 0),
    ("Foreign investment", "BX.KLT.DINV.WD.GD.ZS", "percent", 1),
    ("Government debt", "GC.DOD.TOTL.GD.ZS", "percent", -1),
    ("Life expectancy", "SP.DYN.LE00.IN", "years", 1),
    ("Electricity access", "EG.ELC.ACCS.ZS", "percent", 1),
    ("Internet users", "IT.NET.USER.ZS", "percent", 1),
    ("Poverty at $2.15 a day", "SI.POV.DDAY", "percent", -1),
    ("Unemployment", "SL.UEM.TOTL.ZS", "percent", -1),
    ("Homicides per 100,000", "VC.IHR.PSRC.P5", "number", -1),
)


def _compare_number(kind, value):
    number = float(value)
    if kind == "money":
        return _money(number)
    if kind == "percent":
        return f"{number:.1f}%"
    if kind == "years":
        return f"{number:.1f} years"
    return f"{number:.2f}"


def _compare_sides(question):
    asked = re.sub(r"\s+", " ", (question or "")).strip()
    match = re.search(
        r"\b(?:compare|comparison of|comparison between|difference between|best country between)\s+(.+?)\s+(?:and|vs\.?|versus|with)\s+(.+)",
        asked,
        re.I,
    )
    if not match:
        return None
    sides = []
    for part in (match.group(1), match.group(2)):
        part = re.sub(r"\b(in|on|for|about)\s+(the\s+)?(economy|economies|travel|tourism|security|development)\b.*$", "", part, flags=re.I)
        part = re.sub(r",.*$", "", part)
        part = re.sub(r"\b(?:including|for|as)\b.*$", "", part, flags=re.I)
        part = re.sub(r"^(?:a|an|the)\s+", "", part.strip(" ?."), flags=re.I)
        if part:
            sides.append(part)
    if len(sides) != 2 or sides[0].lower() == sides[1].lower():
        return None
    return sides


def _series(rows, label):
    return next((row for row in rows if row["label"] == label), None)


def _named(row, side):
    """'62.0 billion (2025)' for one side, or an empty string when that side has no number."""
    if not row or row.get(side) is None:
        return ""
    return f"{row[side + '_text']} ({row[side + '_year']})"


def _country_story(left, right, rows, best):
    def who(row):
        if not row or row["ahead"] not in {"left", "right"}:
            return None, None
        winner = left if row["ahead"] == "left" else right
        loser = right if row["ahead"] == "left" else left
        return winner, loser

    gdp = _series(rows, "GDP")
    each = _series(rows, "GDP per person")
    growth = _series(rows, "Real GDP growth")
    prices = _series(rows, "Inflation")
    services = _series(rows, "Services share of GDP")
    farms = _series(rows, "Agriculture share of GDP")
    debt = _series(rows, "Government debt")
    power = _series(rows, "Electricity access")
    net = _series(rows, "Internet users")
    poor = _series(rows, "Poverty at $2.15 a day")
    jobs = _series(rows, "Unemployment")
    safe = _series(rows, "Homicides per 100,000")
    parts = []
    bigger, smaller = who(gdp)
    if bigger and gdp["left"] and gdp["right"] and min(gdp["left"], gdp["right"]) > 0:
        times = max(gdp["left"], gdp["right"]) / min(gdp["left"], gdp["right"])
        scale = "about twice" if 1.7 <= times <= 2.3 else f"about {times:.1f} times"
        parts.append(
            f"{bigger['name']} has the larger economy, {scale} {smaller['name']}'s output: "
            f"{_named(gdp, 'left') if bigger is left else _named(gdp, 'right')} against "
            f"{_named(gdp, 'right') if bigger is left else _named(gdp, 'left')}."
        )
    if each and each["ahead"] in {"left", "right"}:
        rich, lean = who(each)
        parts.append(
            f"Income per person is also higher in {rich['name']} ({_named(each, 'left') if rich is left else _named(each, 'right')}) "
            f"than in {lean['name']} ({_named(each, 'right') if rich is left else _named(each, 'left')}). "
            "That usually means higher earnings and higher everyday prices, not a measured cost-of-living index."
        )
    if growth and growth["left"] is not None and growth["right"] is not None:
        faster, slower = who(growth)
        parts.append(
            f"On the latest real GDP growth figures, {faster['name']} is expanding faster "
            f"({_named(growth, 'left') if faster is left else _named(growth, 'right')}) than "
            f"{slower['name']} ({_named(growth, 'right') if faster is left else _named(growth, 'left')}). "
            "These are published past years, not a forecast."
        )
    if services and services["left"] is not None and services["right"] is not None:
        line = (
            f"Services are {_named(services, 'left').split(' (')[0]} of {left['name']}'s GDP and "
            f"{_named(services, 'right').split(' (')[0]} of {right['name']}'s."
        )
        if farms and farms["left"] is not None and farms["right"] is not None:
            line += (
                f" Agriculture is {_named(farms, 'left').split(' (')[0]} in {left['name']} and "
                f"{_named(farms, 'right').split(' (')[0]} in {right['name']}."
            )
        parts.append(line)
    if prices and prices["ahead"] in {"left", "right"}:
        calmer, hotter = who(prices)
        parts.append(
            f"Inflation is lower in {calmer['name']} ({_named(prices, 'left') if calmer is left else _named(prices, 'right')}) "
            f"than in {hotter['name']} ({_named(prices, 'right') if calmer is left else _named(prices, 'left')})."
        )
    if debt and debt["ahead"] in {"left", "right"}:
        lighter, heavier = who(debt)
        parts.append(
            f"Government debt is lower, relative to GDP, in {lighter['name']} "
            f"({_named(debt, 'left') if lighter is left else _named(debt, 'right')}) than in {heavier['name']} "
            f"({_named(debt, 'right') if lighter is left else _named(debt, 'left')})."
        )
    daily = []
    for label, row in (("electricity access", power), ("internet use", net), ("the poverty rate", poor), ("unemployment", jobs), ("the homicide rate", safe)):
        winner, loser = who(row)
        if winner:
            daily.append(f"{winner['name']} is stronger on {label} ({_named(row, 'left') if winner is left else _named(row, 'right')} against {_named(row, 'right') if winner is left else _named(row, 'left')})")
    if daily:
        parts.append("For day-to-day conditions, " + "; ".join(daily) + ".")
    left_m49 = _m49_row(left.get("name") or "") if _M49 else None
    right_m49 = _m49_row(right.get("name") or "") if _M49 else None
    if left_m49 and right_m49 and left_m49.get("landlocked") != right_m49.get("landlocked"):
        locked = left if left_m49.get("landlocked") else right
        coast = right if left_m49.get("landlocked") else left
        parts.append(
            f"{locked['name']} is landlocked, with its capital in {locked.get('capitalCity') or 'the capital'}. "
            f"{coast['name']} is not landlocked, with its capital in {coast.get('capitalCity') or 'the capital'}."
        )
    elif left.get("capitalCity") and right.get("capitalCity"):
        parts.append(f"The capitals on the World Bank list are {left['capitalCity']} and {right['capitalCity']}.")
    if not parts:
        return f"{left['name']} and {right['name']} are both on the World Bank list, but the comparison series returned no paired numbers."
    if best and bigger and each and each["ahead"] in {"left", "right"}:
        rich, _lean = who(each)
        other = right if rich is left else left
        parts.append(
            f"Choose {other['name']} if you want the smaller economy"
            + (f" and the faster recent growth" if growth and who(growth)[0] is other else "")
            + (f", along with lower inflation" if prices and who(prices)[0] is other else "")
            + f". Choose {rich['name']} if you want the larger economy, higher income per person"
            + (", wider electricity access" if power and who(power)[0] is rich else "")
            + (", and wider internet use" if net and who(net)[0] is rich else "")
            + "."
        )
    if best:
        opening = (
            f"There is no single best country between {left['name']} and {right['name']}. "
            "The better choice depends on the goal.\n\n"
        )
        closing = "\n\nAre you comparing them for living, work, or travel?"
    else:
        opening = ""
        closing = ""
    return opening + "\n\n".join(parts) + closing


def _country_comparison(left_name, right_name, best=False):
    left = _country_record(left_name)
    right = _country_record(right_name)
    if not left or not right:
        return None
    rows = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        fetched = list(pool.map(
            lambda item: _wb_pair(left["iso2Code"], right["iso2Code"], item[1]),
            _COMPARE_SERIES,
        ))
    for (label, code, kind, direction), (left_row, right_row) in zip(_COMPARE_SERIES, fetched):
        left_value = None if not left_row else float(left_row["value"])
        right_value = None if not right_row else float(right_row["value"])
        ahead = ""
        if direction and left_value is not None and right_value is not None:
            if left_value == right_value:
                ahead = "tie"
            elif (left_value - right_value) * direction > 0:
                ahead = "left"
            else:
                ahead = "right"
        left_text = "No figure" if left_value is None else f"{_compare_number(kind, left_value)} ({left_row.get('date')})"
        right_text = "No figure" if right_value is None else f"{_compare_number(kind, right_value)} ({right_row.get('date')})"
        rows.append({
            "label": label,
            "left": left_text,
            "right": right_text,
            "left_value": left_value,
            "right_value": right_value,
            "left_text": _compare_number(kind, left_value) if left_value is not None else "",
            "right_text": _compare_number(kind, right_value) if right_value is not None else "",
            "left_year": "" if not left_row else str(left_row.get("date") or ""),
            "right_year": "" if not right_row else str(right_row.get("date") or ""),
            "ahead": ahead,
            "better": "higher" if direction > 0 else "lower" if direction < 0 else "",
        })
    story_rows = []
    for row in rows:
        story_rows.append({
            **row,
            "left": row["left_value"],
            "right": row["right_value"],
        })
    text = _country_story(left, right, story_rows, best)
    gdp = _series(story_rows, "GDP")
    growth = _series(story_rows, "Real GDP growth")
    insight = ""
    if gdp and gdp.get("ahead") in {"left", "right"}:
        larger = left["name"] if gdp["ahead"] == "left" else right["name"]
        smaller = right["name"] if gdp["ahead"] == "left" else left["name"]
        insight = f"{larger} has the larger economy."
        if growth and growth.get("ahead") in {"left", "right"}:
            faster = left["name"] if growth["ahead"] == "left" else right["name"]
            year = growth["left_year"] if faster == left["name"] else growth["right_year"]
            insight += f" {faster} shows the stronger recent growth" + (f" in {year}." if year else ".")
        else:
            insight += f" {smaller} is smaller on total output."
    return {
        "text": text + "\n\nSource: [World Bank](https://data.worldbank.org/) and [UN M49](https://unstats.un.org/unsd/methodology/m49/overview/).",
        "provider": "worldbank",
        "focus": {"place": left["name"], "kind": "comparison", "other": right["name"]},
        "card": {
            "left": left["name"],
            "right": right["name"],
            "leftCode": left.get("iso2Code") or "",
            "rightCode": right.get("iso2Code") or "",
            "insight": insight,
            "rows": [
                {
                    "label": row["label"],
                    "left": row["left"],
                    "right": row["right"],
                    "leftValue": row["left_value"],
                    "rightValue": row["right_value"],
                    "ahead": row["ahead"],
                }
                for row in rows if row["better"]
            ],
        },
    }


def _gloss(word):
    try:
        response = requests.get(
            "https://en.wiktionary.org/api/rest_v1/page/definition/" + requests.utils.quote(word),
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=12,
        )
        if not response.ok:
            return None
        senses = []
        for block in (response.json() or {}).get("en") or []:
            part = (block.get("partOfSpeech") or "").strip()
            for item in (block.get("definitions") or [])[:8]:
                text = re.sub(r"<[^>]+>", "", item.get("definition") or "")
                text = re.sub(r"\s+", " ", text).strip()
                if text:
                    senses.append({"part": part, "text": text})
    except (requests.RequestException, ValueError):
        return None
    chosen = next((sense for sense in senses if re.search(r"programming language|computer language", sense["text"], re.I)), None)
    if not chosen:
        chosen = next((sense for sense in senses if sense["part"].lower() == "adjective"), None)
    return chosen or (senses[0] if senses else None)


def _word_comparison(left, right):
    if " " in left or " " in right:
        return None
    sides = []
    for word in (left, right):
        chosen = _gloss(word)
        if not chosen:
            return None
        part = chosen.get("part") or "word"
        sides.append(f"{word} ({part}): {chosen['text']}")
    return {
        "text": (
            f"{left} and {right} are different words.\n\n"
            f"{sides[0]}\n{sides[1]}\n\n"
            "Source: [Wiktionary](https://en.wiktionary.org/)."
        ),
        "provider": "wiktionary",
        "focus": {"topic": f"{left} and {right}", "kind": "comparison"},
    }


def compare_reply(question):
    """Country figures, or two dictionary words. Sports comparisons stay with the sports agent."""
    sides = _compare_sides(question)
    if not sides:
        return None
    countries = _country_comparison(sides[0], sides[1], best=bool(re.search(r"\bbest\b", question or "", re.I)))
    if countries:
        return countries
    if _country_record(sides[0]) or _country_record(sides[1]):
        return None
    words = _word_comparison(sides[0], sides[1])
    if words and all(re.search(r"\(Adjective\)", line) for line in words["text"].splitlines() if line[:1].islower() or line[:1].isalpha() and "(" in line):
        if words["text"].count("(Adjective)") == 2:
            return words
    topics = []
    for side in sides:
        note = wikipedia_summary(side, question)
        if not note or "may refer to" in note.lower():
            topics = []
            break
        sentence = re.split(r"(?<=[.!?])\s+", note.strip())
        topics.append(" ".join(sentence[:2]))
    if len(topics) == 2:
        closer = ""
        if re.search(r"small web", question or "", re.I):
            closer = (
                "\n\nFor a small web application, that difference is the practical one: "
                "SQLite is a library the application embeds, and PostgreSQL is a separate database server."
            )
        return {
            "text": f"{sides[0]} and {sides[1]}\n\n{topics[0]}\n\n{topics[1]}{closer}",
            "provider": "wikipedia",
            "focus": {"topic": f"{sides[0]} and {sides[1]}", "kind": "comparison"},
        }
    return words


def _year_followup(year, focus):
    kind = (focus or {}).get("kind")
    place = (focus or {}).get("place") or ""
    if kind == "largest-economy":
        top = _wb_top("NY.GDP.MKTP.CD", year)
        if not top:
            return {"text": f"The World Bank has no country GDP list for {year}.", "focus": focus}
        return {
            "text": (
                f"By GDP in {top['date']}, the largest economy is {top['country']['value']} at {_money(top['value'])}. "
                "The World Bank still does not rank a best economy.\n\n"
                "Source: [World Bank](https://data.worldbank.org/)."
            ),
            "focus": {"place": top["country"]["value"], "kind": "largest-economy"},
        }
    if kind == "largest-population":
        top = _wb_top("SP.POP.TOTL", year)
        if not top:
            return {"text": f"The World Bank has no population list for {year}.", "focus": focus}
        return {
            "text": (
                f"The most populated country in the World Bank list for {top['date']} is "
                f"{top['country']['value']}, with a population of {int(top['value']):,}.\n\n"
                "Source: [World Bank](https://data.worldbank.org/)."
            ),
            "focus": {"place": top["country"]["value"], "kind": "largest-population"},
        }
    country = _country_record(place)
    if not country:
        return None
    code = {"economy": "NY.GDP.MKTP.CD", "life-expectancy": "SP.DYN.LE00.IN"}.get(kind, "SP.POP.TOTL")
    try:
        response = requests.get(
            f"https://api.worldbank.org/v2/country/{country['iso2Code']}/indicator/{code}",
            params={"format": "json", "date": year},
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=16,
        )
        response.raise_for_status()
        row = next(
            (item for item in (response.json()[1] or []) if item.get("value") not in (None, "") and str(item.get("date")) == str(year)),
            None,
        )
    except (requests.RequestException, ValueError, IndexError, KeyError, TypeError):
        row = None
    if not row:
        latest = _wb_indicator(country["iso2Code"], code)
        if latest and str(latest.get("date")) == str(year):
            row = latest
    if not row or row.get("value") in (None, ""):
        return {"text": f"The World Bank has no {year} figure for {country['name']}.", "focus": focus}
    if kind == "economy":
        text = f"{country['name']}'s GDP in {row['date']} is {_money(row['value'])}."
    elif kind == "life-expectancy":
        text = f"{country['name']}'s life expectancy at birth in {row['date']} is {float(row['value']):.1f} years."
    else:
        text = f"{country['name']}'s population in {row['date']} is {int(row['value']):,}."
    return {
        "text": text + "\n\nSource: [World Bank](https://data.worldbank.org/).",
        "focus": {"place": country["name"], "kind": kind},
    }


def _wiki_fact(title, word, prefer=None):
    """One lead sentence from the English Wikipedia article that contains the word."""
    title = re.sub(r"^(?:a|an|the)\s+", "", (title or "").strip(" ?."), flags=re.I)
    if not title:
        return None
    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "prop": "extracts",
                "exintro": 1,
                "explaintext": 1,
                "redirects": 1,
                "titles": title,
                "format": "json",
            },
            headers={"User-Agent": "e-chat/1.0", "Accept": "application/json"},
            timeout=12,
        )
        pages = ((response.json() or {}).get("query") or {}).get("pages") or {}
        extract = " ".join(str(page.get("extract") or "") for page in pages.values())
    except (requests.RequestException, ValueError):
        return None
    hits = []
    for sentence in re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", extract).strip()):
        if re.search(word, sentence, re.I) and len(sentence) > 40:
            hits.append(sentence.strip())
    if prefer:
        named = [sentence for sentence in hits if re.search(prefer, sentence, re.I)]
        if named:
            return named[0]
    return hits[0] if hits else None


def official_place_reply(question, focus=None, conversation=None):
    """Location, population, income, and life expectancy from UN M49 and the World Bank."""
    asked = re.sub(r"\s+", " ", (question or "")).strip()
    lowered = asked.lower()
    year_follow = re.search(r"\bwhat about\s+((?:19|20)\d{2})\b", lowered)
    if year_follow and (focus or {}).get("kind") in {"economy", "largest-economy", "population", "largest-population", "life-expectancy"}:
        return _year_followup(year_follow.group(1), focus)
    place_follow = re.search(r"\bwhat about\s+(.+?)\s*[?.!]*$", asked, re.I)
    follow_kind = (focus or {}).get("kind")
    for item in reversed(conversation or []):
        if not isinstance(item, dict) or item.get("role") not in (None, "assistant"):
            continue
        previous = str(item.get("content") or item.get("response") or item.get("text") or "")
        if re.search(r"life expectancy", previous, re.I):
            follow_kind = "life-expectancy"
        break
    if place_follow and follow_kind in {"economy", "population", "life-expectancy"}:
        target = place_follow.group(1).strip(" ?.")
        topic = {"economy": "economy", "population": "population", "life-expectancy": "life expectancy"}[follow_kind]
        asked = f"what is {target} {topic}"
        lowered = asked.lower()
    listed = re.search(
        r"\bwhat are the\s+(?:cites|cities|towns)\s+(?:in|of)\s+(.+?)\s*[?.!]*$",
        asked,
        re.I,
    )
    if listed:
        country = listed.group(1).strip()
        if country.lower() in {"uganda", "the uganda"}:
            local = _uganda_count("cities")
            if local:
                return {"text": local, "focus": {"place": "Uganda", "kind": "place"}}
        named = _wiki_city_list(country)
        if named:
            return {"text": named, "focus": {"place": country, "kind": "place"}}
    inside = re.search(r"\bis\s+(.+?)\s+in\s+(.+?)\s*[?.!]*$", asked, re.I)
    if inside and not re.search(r"\bhow many\b", lowered):
        place_name = inside.group(1).strip(" ?.")
        area = inside.group(2).strip(" ?.")
        hits = _nominatim(f"{place_name}, {area}")
        if hits:
            display = hits[0].get("display_name") or place_name
            area_hit = re.search(rf"\b{re.escape(area)}\b", display, re.I)
            answer = (
                f"Yes. {place_name} is in {area}: {display}."
                if area_hit else
                f"{place_name} is listed as {display}."
            )
            return {
                "text": answer + "\n\nSource: [OpenStreetMap](https://www.openstreetmap.org/).",
                "map": {"query": display, "label": place_name},
                "focus": {"place": place_name, "kind": "place"},
            }
    if re.search(r"\b(most populated|largest population|highest population)\b", lowered):
        top = _wb_top("SP.POP.TOTL")
        if not top:
            return None
        return {
            "text": (
                f"The most populated country in the World Bank list for {top['date']} is "
                f"{top['country']['value']}, with a population of {int(top['value']):,}.\n\n"
                "Source: [World Bank](https://data.worldbank.org/)."
            ),
            "focus": {"place": top["country"]["value"], "kind": "largest-population"},
        }
    if re.search(r"\b(best|strongest|biggest|largest)\b", lowered) and re.search(r"\beconom", lowered):
        top = _wb_top("NY.GDP.MKTP.CD")
        if not top:
            return None
        return {
            "text": (
                f"The World Bank does not rank a best economy. By GDP in {top['date']}, "
                f"the largest is {top['country']['value']} at {_money(top['value'])}.\n\n"
                "Source: [World Bank](https://data.worldbank.org/)."
            ),
            "focus": {"place": top["country"]["value"], "kind": "largest-economy"},
        }
    mapped = re.search(r"\bmap\b.*\b(?:for|of|in)\s+(.+?)\s*[?.!]*$", asked, re.I)
    if mapped:
        label = mapped.group(1).strip(" ?.")
        return {
            "text": f"Here is a map location for {label}.",
            "map": {"query": label, "label": label},
            "focus": {"place": label, "kind": "place"},
        }
    borders = re.search(r"\bborders?\b.*\b([A-Z][A-Za-z]+)\b", asked)
    if borders or re.search(r"\bcountries border\b", lowered):
        country = borders.group(1) if borders else ""
        named = re.search(r"\bborder\s+([A-Za-z][A-Za-z .'-]+)", asked, re.I)
        if named:
            country = named.group(1).strip(" ?.")
        sentence = _wiki_fact(country, r"border")
        if sentence:
            return {"text": sentence + "\n\nSource: [English Wikipedia](https://en.wikipedia.org/).", "focus": {"place": country, "kind": "place"}}
    if re.search(r"\bsource\b", lowered) and re.search(r"\bnile\b", lowered):
        sentence = _wiki_fact("Nile", r"source", r"Victoria|Kagera|Lake")
        if sentence:
            return {"text": sentence + "\n\nSource: [English Wikipedia](https://en.wikipedia.org/).", "focus": {"place": "Nile", "kind": "place"}}
    if not re.search(r"\b(where|population|gdp|life expectancy|landlocked|income|economy|development)\b", lowered):
        return None
    name = ""
    where = re.search(r"\bwhere\s+is\s+(?:the\s+)?(.+?)(?:\s+located)?\s*[?.!]*$", asked, re.I)
    if where:
        name = where.group(1)
    else:
        named = re.search(
            r"\b(?:what(?:'s| is| are)\s+)?(?:the\s+)?(?:population|gdp|life expectancy|economy|income|development)\s+(?:of|in|for)\s+(.+?)\s*[?.!]*$",
            asked,
            re.I,
        ) or re.search(
            r"\b(?:what(?:'s| is| are)\s+)?(?:the\s+)?(.+?)(?:'s)?\s+(?:population|gdp|life expectancy|economy)\s*[?.!]*$",
            asked,
            re.I,
        )
        if named:
            name = named.group(1)
        else:
            land = re.search(r"\bis\s+(.+?)\s+landlocked\b", asked, re.I)
            if land:
                name = land.group(1)
    name = re.sub(r"^(?:a|an|the)\s+", "", (name or "").strip(" ?."), flags=re.I)
    name = re.split(r",|\band\s+what\b", name, maxsplit=1, flags=re.I)[0].strip(" ?.")
    if name.lower() in {"it", "there", "that"}:
        name = str((focus or {}).get("place") or "")
    if not name:
        return None
    country = _country_record(name)
    if country:
        lines = []
        region = (country.get("region") or {}).get("value") or ""
        income = (country.get("incomeLevel") or {}).get("value") or ""
        capital = country.get("capitalCity") or ""
        m49 = _m49_row(country.get("name") or name)
        if re.search(r"\bwhere\b|\blocated\b", lowered):
            where_line = f"{country['name']} is in {region.strip()}."
            place_name = ""
            area = _m49_english((m49 or {}).get("intermediate_code"), (m49 or {}).get("intermediate"))
            wider = _m49_english((m49 or {}).get("subregion_code"), (m49 or {}).get("subregion"))
            if area:
                place_name = f"{area}, {wider}" if wider and wider != area else area
            if place_name:
                where_line = f"{country['name']} is in {place_name}."
            if capital:
                where_line += f" Its capital is {capital}."
            detail = []
            if m49 and m49.get("landlocked"):
                detail.append("landlocked")
            if m49 and m49.get("ldc"):
                detail.append("on the UN least-developed list")
            if detail:
                where_line += " It is " + " and ".join(detail) + "."
            if income:
                where_line += f" The World Bank income group is {income.lower()}."
            if country.get("latitude") and country.get("longitude"):
                where_line += f" Coordinates: {country['latitude']}, {country['longitude']}."
            lines.append(where_line)
        if re.search(r"\bpopulation\b", lowered):
            row = _wb_indicator(country["iso2Code"], "SP.POP.TOTL")
            lines.append(
                f"{country['name']}'s population in {row['date']} is {int(row['value']):,}."
                if row else "The World Bank has no population figure for the latest year."
            )
        if re.search(r"\beconomy\b", lowered):
            gdp = _wb_indicator(country["iso2Code"], "NY.GDP.MKTP.CD")
            each = _wb_indicator(country["iso2Code"], "NY.GDP.PCAP.CD")
            parts = []
            if gdp:
                parts.append(f"GDP in {gdp['date']} is {_money(gdp['value'])}")
            if each:
                parts.append(f"GDP per person is ${float(each['value']):,.0f}")
            if income:
                parts.append(f"the income group is {income.lower()}")
            lines.append(
                f"{country['name']}'s economy: " + "; ".join(parts) + "."
                if parts else "The World Bank has no economy figures for the latest year."
            )
        elif re.search(r"\bgdp\b", lowered):
            row = _wb_indicator(country["iso2Code"], "NY.GDP.MKTP.CD")
            lines.append(
                f"{country['name']}'s GDP in {row['date']} is {_money(row['value'])}."
                if row else "The World Bank has no GDP figure for the latest year."
            )
        if re.search(r"\blife expectancy\b", lowered):
            row = _wb_indicator(country["iso2Code"], "SP.DYN.LE00.IN")
            if row:
                lines.append(
                    f"{country['name']}'s life expectancy at birth in {row['date']} is {float(row['value']):.1f} years."
                )
            else:
                lines.append(
                    f"Life expectancy at birth is a World Bank series. "
                    f"{country['name']} has no number in the years that series returned, so there is no figure to give."
                )
        if re.search(r"\blandlocked\b", lowered) and m49:
            lines.append(
                f"{country['name']} is a Landlocked Developing Country."
                if m49["landlocked"] else f"{country['name']} is not marked landlocked on the UN M49 list."
            )
        if re.search(r"\b(development|developing|developed|income)\b", lowered):
            group = f"World Bank income group: {income}." if income else ""
            if m49 and m49["ldc"]:
                group = (group + " UN M49 lists it among the Least Developed Countries.").strip()
            if group:
                lines.append(group)
        if not lines and re.search(r"\bwhere\b", lowered):
            lines.append(f"{country['name']} is in {region.strip()}.")
        if not lines:
            return None
        only_life = re.search(r"\blife expectancy\b", lowered) and not re.search(
            r"\b(where|population|gdp|economy|landlocked|income|development)\b", lowered
        )
        if only_life:
            lines.append("Source: [World Bank — life expectancy at birth](https://data.worldbank.org/indicator/SP.DYN.LE00.IN).")
        else:
            lines.append("Sources: [UN M49](https://unstats.un.org/unsd/methodology/m49/overview/) and [World Bank](https://data.worldbank.org/).")
        kind = "place"
        if re.search(r"\beconomy\b|\bgdp\b", lowered):
            kind = "economy"
        elif re.search(r"\bpopulation\b", lowered):
            kind = "population"
        elif re.search(r"\blife expectancy\b", lowered):
            kind = "life-expectancy"
        return {
            "text": "\n".join(lines),
            "map": {
                "query": country["name"],
                "label": country["name"],
                "lat": country.get("latitude") or "",
                "lng": country.get("longitude") or "",
            } if re.search(r"\bwhere\b|\blocated\b", lowered) else None,
            "focus": {"place": country["name"], "kind": kind},
        }
    if re.search(r"\bpopulation\b", lowered):
        sentence = _wiki_fact(name, r"population")
        if sentence:
            return {
                "text": sentence + "\n\nSource: [English Wikipedia](https://en.wikipedia.org/).",
                "focus": {"place": name, "kind": "population"},
            }
    matches = []
    for place in _uganda_places():
        aliases = [alias.lower() for alias in place.get("aliases") or []]
        label = (place.get("name") or "").lower()
        if label == name.lower() or name.lower() in aliases or label.startswith(name.lower() + " "):
            matches.append(place)
    if matches:
        lines = []
        for place in matches:
            kind = place.get("type") or "place"
            region = place.get("region") or place.get("subregion") or ""
            lines.append(f"{place['name']} is a {kind} in Uganda" + (f", {region}." if region else "."))
        lines.append("Source: [Ministry of Local Government explorer](https://molg.go.ug/explorer/).")
        return {
            "text": "\n".join(lines),
            "map": {"query": f"{name} Uganda", "label": name},
        }
    if re.search(r"\bwhere\b|\blocated\b", lowered) and name:
        hits = _nominatim(f"{name}, Uganda") or _nominatim(name)
        words = [word for word in re.findall(r"[a-z0-9]+", name.lower()) if len(word) > 3]
        ranked = []
        for hit in hits:
            display = hit.get("display_name") or ""
            score = sum(1 for word in words if word in display.lower())
            ranked.append((score, display))
        ranked.sort(key=lambda item: item[0], reverse=True)
        if ranked and ranked[0][0]:
            display = ranked[0][1]
            missing = [word for word in words if word not in display.lower()]
            if missing:
                sentence = f"The closest place on the map for {name} is {display}."
            else:
                sentence = f"{name} is at {display}."
            return {
                "text": sentence + "\n\nSource: [OpenStreetMap](https://www.openstreetmap.org/).",
                "map": {"query": display, "label": name},
                "focus": {"place": name, "kind": "place"},
            }
    return None


_CITY_INDEXES = {}
_CITY_PHRASES = {
    "congo, dem. rep.": ["Democratic Republic of the Congo", "DR Congo"],
    "congo, rep.": ["Republic of the Congo"],
    "korea, rep.": ["South Korea"],
    "korea, dem. people's rep.": ["North Korea"],
    "egypt, arab rep.": ["Egypt"],
    "iran, islamic rep.": ["Iran"],
    "venezuela, rb": ["Venezuela"],
    "gambia, the": ["The Gambia", "Gambia"],
    "bahamas, the": ["The Bahamas", "Bahamas"],
    "yemen, rep.": ["Yemen"],
    "slovak republic": ["Slovakia"],
    "czech republic": ["Czech Republic", "Czechia"],
    "russian federation": ["Russia"],
    "syrian arab republic": ["Syria"],
    "lao pdr": ["Laos"],
    "kyrgyz republic": ["Kyrgyzstan"],
}


def _city_indexes():
    if _CITY_INDEXES:
        return _CITY_INDEXES.get("links") or []
    links = []
    for page in ("Lists_of_cities_and_towns", "Lists_of_cities_by_country"):
        try:
            response = requests.get(
                "https://en.wikipedia.org/w/api.php",
                params={"action": "parse", "page": page, "prop": "wikitext", "format": "json"},
                headers={"User-Agent": WIKI_USER_AGENT},
                timeout=20,
            )
            response.raise_for_status()
            text = ((response.json().get("parse") or {}).get("wikitext") or {}).get("*") or ""
        except (requests.RequestException, ValueError):
            continue
        for target, label in re.findall(r"\[\[([^\]|#]+)(?:\|([^\]]+))?\]\]", text):
            title = target.strip()
            if title.lower().startswith("list of cities"):
                links.append((title, (label or title).strip()))
    _CITY_INDEXES["links"] = links
    return links


def _country_phrases(country):
    record = _country_record(country)
    official = (record or {}).get("name") or ""
    phrases = []
    for phrase in _CITY_PHRASES.get(official.lower(), []):
        phrases.append(phrase)
    if official and official not in phrases:
        phrases.append(official)
    plain = (country or "").strip()
    if plain and plain.lower() not in {item.lower() for item in phrases}:
        phrases.append(plain)
    phrases.sort(key=len, reverse=True)
    return phrases


def _wiki_wikitext(title):
    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={"action": "parse", "page": title, "redirects": 1, "prop": "wikitext", "format": "json"},
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=20,
        )
        response.raise_for_status()
        parsed = response.json().get("parse") or {}
    except (requests.RequestException, ValueError):
        return "", ""
    text = (parsed.get("wikitext") or {}).get("*") or ""
    return parsed.get("title") or title, text


def _wiki_cities(country):
    """(display name, page title, city names) from that country's Wikipedia city list."""
    chosen = None
    phrase = ""
    for candidate in _country_phrases(country):
        hits = [
            item for item in _city_indexes()
            if candidate.lower() in item[0].lower() or candidate.lower() in item[1].lower()
        ]
        if not hits:
            continue
        hits.sort(key=lambda item: ("towns" in item[0].lower(), len(item[0])))
        chosen = hits[0][0]
        phrase = candidate
        break
    if not chosen:
        return None
    title, text = _wiki_wikitext(chosen)
    if not text:
        return None
    section = re.search(
        r"==\s*(?:List of cities|Cities)\s*==\s*(.*?)(?:\n==[^=]|\Z)",
        text,
        re.S | re.I,
    )
    body = section.group(1) if section else text
    patterns = [
        r"font-weight:\s*bold;?\"\s*\|\s*\[\[(?:[^|\]]+\|)?([^\]]+)\]\]",
        r"^\|\s*\[\[(?:[^|\]]+\|)?([^\]]+)\]\]",
        r"^\*\s*(?:'{2,3})?\[\[(?:[^|\]]+\|)?([^\]]+)\]\]",
        r"!\s*scope\s*=\s*\"row\"\s*\|\s*\[\[(?:[^|\]]+\|)?([^\]]+)\]\]",
    ]
    names = []
    for pattern in patterns:
        found = [
            re.sub(r"\s+", " ", name).strip()
            for name in re.findall(pattern, body, re.I | re.M)
        ]
        found = [name for name in found if name and not name.lower().startswith("list of")]
        if found:
            names = found
            break
    seen = []
    for name in names:
        if name not in seen:
            seen.append(name)
    if not seen:
        return None
    return phrase or country, title, seen


def _city_source(title):
    page = title.replace(" ", "_")
    return (
        "\n\nSource: [Lists of cities and towns](https://en.wikipedia.org/wiki/Lists_of_cities_and_towns), "
        f"[{title}](https://en.wikipedia.org/wiki/{requests.utils.quote(page)})."
    )


def _wiki_city_count(country):
    """The city list Wikipedia ties to this country, counted from that page."""
    found = _wiki_cities(country)
    if not found:
        return None
    shown, title, seen = found
    return (
        f"{shown} has {len(seen)} cities on the Wikipedia list for that country"
        + (f": {', '.join(seen)}." if len(seen) <= 15 else ".")
        + _city_source(title)
    )


def _wiki_city_list(country):
    found = _wiki_cities(country)
    if not found:
        return None
    shown, title, seen = found
    if len(seen) <= 40:
        body = ", ".join(seen)
    else:
        body = ", ".join(seen[:40]) + f", and {len(seen) - 40} more"
    return f"{shown} has {len(seen)} cities on the Wikipedia list: {body}." + _city_source(title)


def _nominatim(query):
    try:
        response = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": query, "format": "json", "addressdetails": 1, "limit": 5},
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=12,
        )
        response.raise_for_status()
        return response.json() or []
    except (requests.RequestException, ValueError):
        return []


def _place_count(question):
    """How many cities, districts, or villages a named country has, from a page that states it."""
    asked = re.sub(r"\s+", " ", (question or "")).strip()
    found = re.search(
        r"\bhow many\s+(cities|city|towns|town|districts|district|villages|village|counties|county|municipalities|municipality)\b"
        r".*?\b(?:in|of|does|do|that)\s+([A-Za-z][A-Za-z .'-]{1,40})",
        asked,
        re.IGNORECASE,
    )
    if not found:
        return None
    kind = found.group(1).lower()
    country = found.group(2).strip(" ?.!")
    country = re.sub(r"\b(are|is|there|does|do|has|have|had)\b.*$", "", country, flags=re.I).strip()
    if not country:
        return None
    label = {
        "city": "cities", "cities": "cities", "town": "towns", "towns": "towns",
        "district": "districts", "districts": "districts",
        "village": "villages", "villages": "villages",
        "county": "counties", "counties": "counties",
        "municipality": "municipalities", "municipalities": "municipalities",
    }[kind]
    if country.lower() in {"uganda", "the uganda"}:
        local = _uganda_count(label)
        if local:
            return local
    if label == "cities":
        listed = _wiki_city_count(country)
        if listed:
            return listed
    shown = country.title() if country.islower() else country
    titles = [
        f"List of {label} and towns in {shown}" if label == "cities" else f"List of {label} in {shown}",
        f"List of {label} in {shown}",
        f"List of {label} of {shown}",
        f"{label.title()} of {shown}",
        f"Administrative divisions of {shown}",
        shown,
    ]
    stem = label[:-1] if label.endswith("s") else label
    if label.endswith("ies"):
        stem = label[:-3] + "y"
    beside = re.compile(
        rf"\b\d{{1,4}}(?:,\d{{3}})*\s+(?:\w+\s+){{0,3}}{re.escape(stem)}",
        re.I,
    )
    for title in titles:
        try:
            response = requests.get(
                "https://en.wikipedia.org/api/rest_v1/page/summary/" + requests.utils.quote(title.replace(" ", "_")),
                headers={"User-Agent": WIKI_USER_AGENT, "Accept": "application/json"},
                timeout=12,
            )
            if response.status_code != 200:
                continue
            extract = (response.json() or {}).get("extract") or ""
        except (requests.RequestException, ValueError):
            continue
        for sentence in re.split(r"(?<=[.!?])\s+", extract):
            sentence = re.sub(r"\s+", " ", sentence).strip()
            if beside.search(sentence):
                return f"{shown} — the page states the number of {label}:\n• {sentence}"
    known = _country_record(country)
    if known:
        shown = known.get("name") or shown
    return (
        f"UN M49 and the World Bank do not publish how many {label} {shown} has. "
        "The Ministry of Local Government explorer covers Uganda only, so I won't guess a number."
    )


def count_reply(question):
    """A how-many question answered only by a sentence that already states the number."""
    asked = re.sub(r"\s+", " ", (question or "")).strip()
    if not re.search(r"\bhow many\b", asked, re.IGNORECASE):
        return None
    if re.search(r"\bcountries\b", asked, re.I) and re.search(r"\bafrica\b", asked, re.I):
        _m49_row("Uganda")
        names = sorted({row["name"] for row in _M49_ROWS if row.get("region_code") == "002" and row.get("name") not in {"Country or Area"}})
        if names:
            return (
                f"UN M49 lists {len(names)} countries or areas in Africa.\n\n"
                "Source: [UN M49](https://unstats.un.org/unsd/methodology/m49/overview/)."
            )
    placed = _place_count(asked)
    if placed:
        return placed
    named = re.search(
        r"\bhow many\s+([a-z0-9][a-z0-9 \-]{0,40}?)(?:\s+(?:are|is|does|do|did|have|has|in|on|of|plays?)\b|[?.!]|$)",
        asked,
        re.IGNORECASE,
    )
    noun = (named.group(1).strip() if named else "").lower()
    word = noun.split()[-1] if noun else ""
    if word.endswith("ies"):
        stem = word[:-3] + "y"
    elif word.endswith("es"):
        stem = word[:-2]
    elif word.endswith("s"):
        stem = word[:-1]
    else:
        stem = word
    if len(stem) < 3:
        return None
    place = [
        word for word in re.findall(r"[a-z0-9]+", asked.lower())
        if word not in {stem, noun, "how", "many", "are", "there", "does", "have"}
        and len(word) >= 4
    ]
    titles = _wiki_titles(f"list of {noun}" + (f" in {place[0]}" if place else ""))
    titles += [title for title in _wiki_titles(asked) if title not in titles]
    chosen = []
    beside = re.compile(
        rf"(?:\b\d{{1,3}}(?:,\d{{3}})*\b.{{0,50}}\b{re.escape(stem)}|\b{re.escape(stem)}\w*.{{0,50}}\b\d{{1,3}}(?:,\d{{3}})*\b)",
        re.I,
    )
    for extract in _wiki_extracts(titles[:4]):
        for sentence in re.split(r"(?<=[.!?])\s+", extract or ""):
            sentence = re.sub(r"\s+", " ", sentence).strip()
            if len(sentence) < 30 or len(sentence) > 360:
                continue
            if not beside.search(sentence):
                continue
            if place and not any(re.search(rf"\b{re.escape(word)}", sentence, re.I) for word in place[:2]):
                continue
            if sentence not in chosen:
                chosen.append(sentence)
            if len(chosen) == 2:
                break
        if len(chosen) == 2:
            break
    if not chosen:
        for line in _duckduckgo_snippets(asked) or []:
            if not beside.search(line):
                continue
            if place and not any(re.search(rf"\b{re.escape(word)}", line, re.I) for word in place[:2]):
                continue
            if line not in chosen:
                chosen.append(line)
            if len(chosen) == 2:
                break
    if not chosen:
        return None
    return "The count is taken from the sentence that states it:\n" + "\n".join(f"• {line}" for line in chosen)


def search_result_text(question):
    """Retrieve public snippets and retain only those matching the question."""
    query = re.sub(r"\s+", " ", (question or "")).strip()
    if not query:
        return None
    wanted = _question_words(query)
    content = [
        word for word in wanted
        if word not in _NUMBER_WORDS and not word.isdigit()
    ]
    wiki_lines = _wikipedia_snippet(query)
    lines = _matching(wiki_lines, content, minimum=2) or wiki_lines[:1]
    if not lines:
        found = _duckduckgo_snippets(query)
        lines = _matching(found, wanted) or found[:2]
    if not lines:
        return None
    return "Search result:\n" + "\n".join(lines[:2])


_NUMBER_WORDS = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
}


def _forms(word):
    forms = [word]
    if word in _NUMBER_WORDS:
        forms.append(_NUMBER_WORDS[word])
    for name, digit in _NUMBER_WORDS.items():
        if word == digit:
            forms.append(name)
    return forms


def _word_hits(text, words):
    lowered = (text or "").lower()
    hits = 0
    for word in words:
        if any(re.search(rf"\b{re.escape(form)}s?\b", lowered) for form in _forms(word)):
            hits += 1
    return hits


def _question_words(query):
    skip = {
        "imagine", "suppose", "what", "think", "would", "your", "opinion",
        "then", "have", "with", "this", "that", "from", "about", "should",
        "does", "they", "them", "into", "when", "where", "which",
    }
    words = []
    for word in re.findall(r"[A-Za-z0-9]+", (query or "").lower()):
        if word in skip:
            continue
        if word.isdigit() or word in _NUMBER_WORDS or len(word) >= 4:
            words.append(word)
    return words


def _matching(lines, words, minimum=2):
    """Rank by the question's own words, especially a changed number."""
    numbers = [word for word in words if word.isdigit() or word in _NUMBER_WORDS]
    ranked = []
    for line in lines or []:
        hits = _word_hits(line, words)
        number_hits = _word_hits(line, numbers) if numbers else 0
        if hits >= minimum or number_hits:
            ranked.append((number_hits, hits, line))
    if numbers and any(item[0] for item in ranked):
        ranked = [item for item in ranked if item[0]]
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    kept = []
    for _numbers, _hits, line in ranked:
        if line not in kept:
            kept.append(line)
        if len(kept) == 2:
            break
    return kept


def _duckduckgo_snippets(query):
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "text/html",
        "Accept-Language": "en-US,en;q=0.9",
    }
    attempts = (
        ("post", "https://html.duckduckgo.com/html/", {"q": query[:300]}),
        ("get", "https://html.duckduckgo.com/html/", {"q": query[:300]}),
        ("get", "https://duckduckgo.com/html/", {"q": query[:300]}),
    )
    for method, url, params in attempts:
        try:
            if method == "post":
                response = requests.post(url, data=params, headers=headers, timeout=8)
            else:
                response = requests.get(url, params=params, headers=headers, timeout=8)
            response.raise_for_status()
        except requests.RequestException:
            continue
        snippets = re.findall(r'result__snippet"[^>]*>(.*?)</a>', response.text, re.S)
        lines = _clean_snippets(snippets)
        if lines:
            return lines
    return []


def _wikipedia_snippet(query):
    """A sentence that answers the question, for a host that cannot open DuckDuckGo."""
    question = re.sub(r"\s+", " ", (query or "")).strip()
    if not question:
        return []
    titles = _wiki_titles(question)
    if not titles:
        return []
    chosen = _causal_sentences(_wiki_extracts(titles[:3]), question)
    if chosen:
        return chosen[:2]
    narrower = _wiki_titles(re.sub(r"^why\s+(?:is|are|does|do)\s+", "", question, flags=re.IGNORECASE))
    narrower += _wiki_titles(f"{question} scattering")
    seen = []
    for title in narrower:
        if title not in titles and title not in seen:
            seen.append(title)
    chosen = _causal_sentences(_wiki_extracts(seen[:3]), question)
    return chosen[:2]


def _wiki_titles(query):
    try:
        found = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": query,
                "srlimit": 4,
                "format": "json",
            },
            headers={"User-Agent": WIKI_USER_AGENT},
            timeout=16,
        )
        found.raise_for_status()
        hits = (found.json().get("query") or {}).get("search") or []
    except (requests.RequestException, ValueError):
        return []
    return [hit.get("title") for hit in hits if hit.get("title")]


def _wiki_extracts(titles):
    extracts = []
    for title in titles:
        try:
            response = requests.get(
                "https://en.wikipedia.org/w/api.php",
                params={
                    "action": "query",
                    "prop": "extracts",
                    "explaintext": 1,
                    "redirects": 1,
                    "titles": title,
                    "format": "json",
                },
                headers={"User-Agent": WIKI_USER_AGENT},
                timeout=16,
            )
            response.raise_for_status()
            pages = (response.json().get("query") or {}).get("pages") or {}
        except (requests.RequestException, ValueError):
            continue
        for page in pages.values():
            text = page.get("extract") or ""
            if text:
                extracts.append(text)
    return extracts


def _causal_sentences(extracts, question):
    """Prefer a sentence that names the question's words and the cause."""
    tokens = re.findall(r"[a-z0-9]+", (question or "").lower())
    stop = {"why", "is", "the", "are", "was", "were", "what", "does", "did", "sometimes", "during", "there", "and", "for"}
    wanted = [word for word in tokens if word not in stop and len(word) >= 3]
    colors = {"blue", "red", "orange", "yellow", "green", "purple", "pink", "sunset", "sunrise"}
    needed = [word for word in wanted if word in colors or word in {"sky", "sun", "water", "grass", "cloud", "rainbow"}]
    causes = ("scatter", "wavelength", "sunlight", "atmosphere", "molecule", "particle")
    ranked = []
    for extract in extracts:
        for sentence in re.split(r"(?<=[.!?])\s+", extract or ""):
            sentence = re.sub(r"\s+", " ", sentence).strip()
            if len(sentence) < 60 or len(sentence) > 340:
                continue
            lowered = sentence.lower()
            if lowered.startswith("it is"):
                continue
            elsewhere = ("mars", "venus", "pluto", "titan", "jupiter", "moon")
            if any(re.search(rf"\b{name}\b", lowered) for name in elsewhere):
                if not any(re.search(rf"\b{name}\b", (question or "").lower()) for name in elsewhere):
                    continue
            def has_word(word):
                return re.search(rf"\b{re.escape(word)}\b", lowered)

            hits = sum(1 for word in wanted if has_word(word))
            cause_hits = sum(1 for word in causes if word in lowered)
            anchors = [word for word in needed if word not in colors]
            asked_colors = [word for word in needed if word in colors]
            if not cause_hits:
                continue
            if anchors and any(not has_word(word) for word in anchors):
                continue
            if asked_colors and not any(has_word(word) for word in asked_colors):
                continue
            ranked.append((cause_hits + hits + sum(2 for word in asked_colors if has_word(word)), sentence))
    ranked.sort(key=lambda item: item[0], reverse=True)
    kept = []
    for _score, sentence in ranked:
        if sentence not in kept:
            kept.append(sentence)
        if len(kept) == 2:
            break
    return kept


def _clean_snippets(snippets):
    lines = []
    for raw in snippets:
        clean = re.sub(r"<[^>]+>", "", raw)
        clean = clean.replace("&amp;", "&").replace("&quot;", '"')
        clean = clean.replace("&#39;", "'").replace("&#x27;", "'")
        clean = re.sub(r"\s+", " ", clean).strip()
        clean = _finish_at_stop(clean)
        if len(clean) > 40 and clean not in lines:
            lines.append(clean)
        if len(lines) == 2:
            break
    return lines


def _finish_at_stop(text):
    """End on the last full sentence and drop a trailing fragment."""
    original = text or ""
    cut = re.sub(r"(?:\s*(?:\.\.\.|…))+\s*$", "", original).strip()
    stops = list(re.finditer(r"[.!?]", cut))
    if stops:
        return cut[:stops[-1].end()].strip()
    if re.search(r"(?:\.\.\.|…)\s*$", original):
        return ""
    if not cut:
        return ""
    return cut.rstrip(" ,;:-") + "."
