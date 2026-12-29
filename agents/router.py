"""Route questions to deterministic reasoning and locally indexed knowledge."""

import re
from datetime import date

from agents.image_agent import explain_saved_image, image_question, interpret_image
from agents.independent_agent import (
    IndependentAgent,
    arithmetic_reply,
    code_reply,
    creative_reply,
    plain_lesson,
    uncertain_subject,
)
from agents.bible_agent import bible_reply
from agents.book_agent import BookAgent
from agents.knowledge_agent import (
    described_pair,
    detect_lookup,
    looks_like_open_question,
    search_result_text,
    alamy_image,
    commons_image,
    commons_images,
    composed_words,
    google_images,
    _colors_in_photo,
    object_color_fallback,
    picture_request,
    wikidata_current,
    wikidata_image,
    wikidata_research,
    how_to_reply,
    times_reply,
    count_reply,
    official_place_reply,
    compare_reply,
    personal_context,
    why_reply,
    translate_reply,
    rain_follow_place,
    weather_reply,
    conditions_reply,
    botany_reply,
    science_images,
    _one_edit,
    article_image,
    place_image,
    place_subject,
    _common_senses,
    etymology_reply,
    explain_word_reply,
    sense_list_reply,
    wikipedia_definition,
    word_contrast,
    wikipedia_summary,
)
from agents.reasoning_patterns import concept_terms, pattern_answer
from agents.sports_agent import sports_reply

_independent_agent = None
_book_agent = None


def configure(trained_knowledge, word_meanings):
    global _independent_agent, _book_agent
    _independent_agent = IndependentAgent(trained_knowledge, word_meanings)
    _book_agent = BookAgent()


def _remembered_focus(text, focus, conversation):
    """Use the saved subject, or the last weather or fact answer in this chat."""
    found = dict(focus or {})
    if not found.get("place"):
        place = _place_from_weather(conversation)
        if place:
            found["place"] = place
            found["kind"] = found.get("kind") or "weather"
    if not found.get("person") and _recent_topic(conversation) not in {"sport", "weather", "ranking"}:
        person = _person_from_chat(conversation)
        if person:
            found["person"] = person
            found["kind"] = "person"
            found["topic"] = person
    if found.get("place") or found.get("person") or found.get("topic"):
        return found
    for item in reversed(conversation or []):
        content = str(item.get("content") or "")
        if "Open-Meteo" in content or "Last reading" in content or "Tomorrow" in content:
            match = re.search(r"([A-Z][A-Za-z .'-]{2,40}) is \d", content)
            if match:
                found["place"] = match.group(1).split(",")[0].strip()
                return found
        if "capital of" in content.lower():
            match = re.search(r"capital of ([A-Z][A-Za-z .'-]+)", content)
            if match:
                found["place"] = match.group(1).strip(" .")
                found["topic"] = found["place"]
                return found
    return found


def _reuse_subject(text, focus, conversation=None):
    """A short follow-up keeps the last match, city, person, or topic."""
    lowered = re.sub(r"\s+", " ", (text or "").lower()).strip(" ?!.")
    weekday = re.fullmatch(r"(?:what about |and )?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)", lowered)
    if weekday and _recent_topic(conversation) == "sport" and _followed_best_matches(conversation, lowered):
        return f"best matches {weekday.group(1)}"
    if lowered in {"and tomorrow", "tomorrow", "what about tomorrow", "and today", "today", "what about today"} or lowered in {"and tonight", "tonight"}:
        when = "tomorrow" if "tomorrow" in lowered else "tonight" if "tonight" in lowered else "today"
        if _recent_topic(conversation) == "weather":
            place = (focus or {}).get("place")
            if place:
                return f"what is the weather {when} in {place}"
        if lowered not in {"and tonight", "tonight"} and _recent_topic(conversation) == "sport":
            when = "tomorrow" if "tomorrow" in lowered else "today"
            if _followed_best_matches(conversation, lowered):
                return f"best matches {when}"
            return f"what football matches are listed {when}"
    about = re.fullmatch(r"(?:what about|and) (.+)", lowered)
    honour_year = re.fullmatch(r"(?:what about |and )?(?:in )?((?:19|20)\d{2}|last year)", lowered)
    if honour_year or (about and re.fullmatch(r"(?:in )?((?:19|20)\d{2}|last year)", about.group(1))):
        raw_year = honour_year.group(1) if honour_year else about.group(1).replace("in ", "")
        year = str(date.today().year - 1) if raw_year == "last year" else raw_year
        honour = _last_honour(conversation)
        if honour == "host":
            return f"which country hosted AFCON in {year}"
        if honour == "winner":
            return f"who won AFCON in {year}"
        if honour == "africa-award":
            return f"who won the African Footballer of the Year in {year}"
        if honour == "world-award":
            return f"who won the Ballon d'Or in {year}"
    if about and (_recent_topic(conversation) == "sport" or (focus or {}).get("team")):
        return f"when is {about.group(1).strip()} playing"
    if about and (focus or {}).get("kind") == "afcon-standing":
        return f"what is the {about.group(1).strip()} AFCON standing"
    if about and (_recent_topic(conversation) == "ranking" or (focus or {}).get("kind") == "ranking"):
        return f"fifa ranking of {about.group(1).strip()}"
    if lowered in {"in africa", "africa", "in afcon", "afcon", "in caf"} and _recent_topic(conversation) == "sport":
        when = "tomorrow" if _recent_mentions(conversation, "tomorrow") else ""
        return f"what are the AFCON matches {when}".strip()
    place = (focus or {}).get("place")
    if place and lowered in {
        "and tomorrow", "tomorrow", "what about tomorrow", "tomorrows weather",
        "and tonight", "tonight",
    }:
        when = "tomorrow" if "tomorrow" in lowered else "tonight"
        return f"what is the weather {when} in {place}"
    if _about_creator(conversation) and re.search(r"\b(he|him|his)\b", lowered) and "efatha" not in lowered:
        if re.fullmatch(r"(?:who is|tell me about|about|and)?\s*(?:he|him)", lowered):
            return "who is Efatha"
        rewritten = re.sub(r"\bhis\b", "Efatha's", lowered)
        return re.sub(r"\b(he|him)\b", "Efatha", rewritten)
    person = (focus or {}).get("person")
    if person and lowered in {"who is that", "and him", "and her", "and them"}:
        return f"who is {person}"
    if person and (focus or {}).get("kind") == "person" and re.search(r"\b(he|him|his|she|her)\b", lowered):
        if re.fullmatch(r"(?:who is|tell me about|about|and)?\s*(?:he|she|him|her)", lowered):
            return f"who is {person}"
        rewritten = re.sub(r"\b(his|her)\b", f"{person}'s", lowered)
        return re.sub(r"\b(he|she|him)\b", person, rewritten)
    topic = (focus or {}).get("topic")
    if topic and lowered in {"tell me more", "more", "and that", "what about it"}:
        return f"what is {topic}"
    return None


def _about_creator(conversation):
    """The latest assistant reply is about Efatha, so his and him stay with him."""
    for item in reversed(conversation or []):
        if isinstance(item, dict) and item.get("role") not in (None, "assistant"):
            continue
        content = str((item.get("content") if isinstance(item, dict) else "") or "").lower()
        if not content:
            continue
        body = re.sub(r"^[a-z .'-]{1,40},\s+", "", content)
        return "efatha" in body
    return False


def _followed_best_matches(conversation, current):
    """The previous turn was a best-matches answer, not the follow-up itself."""
    for item in reversed(conversation or []):
        content = str(item.get("content") or "")
        norm = re.sub(r"\s+", " ", content.lower()).strip(" ?!.")
        if not norm or norm == current:
            continue
        role = item.get("role")
        if role in (None, "assistant") and (
            "popular teams playing" in norm
            or "next popular fixtures" in norm
            or "no popular club is listed" in norm
        ):
            return True
        if role in (None, "user") and re.search(r"\b(top|best|biggest|popular)\b", content, re.IGNORECASE) and re.search(r"\bmatch", content, re.IGNORECASE):
            return True
        if content.strip():
            return False
    return False


def _recent_topic(conversation):
    """The latest assistant answer decides whether a short follow-up is still about sport."""
    for item in reversed(conversation or []):
        if item.get("role") not in (None, "assistant"):
            continue
        content = str(item.get("content") or "").lower()
        if not content:
            continue
        if "°c" in content or "overcast" in content or "open-meteo" in content or "current hour" in content or "last reading" in content:
            return "weather"
        if "world ranking" in content or "fifa world ranking" in content:
            return "ranking"
        if any(mark in content for mark in (
            "football fixtures", "fixtures listed", "is scheduled for", "is listed for",
            "football match", "listed as live", "listed match", "espn team",
            "thesportsdb", "finished ", "not listed to play", "starting 11",
            "top matches", "last starting", "fotmob",
        )):
            return "sport"
    return ""


def _recent_mentions(conversation, word):
    for item in reversed(conversation or []):
        if word in str(item.get("content") or "").lower():
            return True
    return False


def _weather_hour_reply(text, conversation):
    """A follow-up about the current hour stays on the weather reading just given."""
    if not re.search(r"\b(current hour|last reading)\b", text or "", re.IGNORECASE):
        return ""
    if _recent_topic(conversation) != "weather":
        return ""
    for item in reversed(conversation or []):
        if item.get("role") not in (None, "assistant"):
            continue
        content = str(item.get("content") or "")
        current = re.search(r"current hour, ([^.]+)", content, re.IGNORECASE)
        if current:
            return f"Yes. That reading is the current hour, {current.group(1).strip()}."
        last = re.search(r"last reading, ([^.]+)", content, re.IGNORECASE)
        if last:
            return f"No. That was the last reading, {last.group(1).strip()}, not the current hour."
        if content.strip():
            return ""
    return ""


def _place_from_weather(conversation):
    """The city in the latest weather sentence, before the temperature."""
    for item in reversed(conversation or []):
        if item.get("role") not in (None, "assistant"):
            continue
        content = str(item.get("content") or "")
        match = re.search(r"([A-Z][^.]{2,60}?) is -?\d+\s*°C", content)
        if match:
            return match.group(1).split(",")[0].strip()
        if content.strip():
            return ""
    return ""


def _person_from_chat(conversation):
    """The last person the user asked about by name."""
    for item in reversed(conversation or []):
        if item.get("role") not in (None, "user"):
            continue
        content = str(item.get("content") or "")
        match = re.search(
            r"\bwho is ([A-Z][\w'’.-]+(?:\s+[A-Z][\w'’.-]+){0,3})",
            content,
        )
        if match and match.group(1).lower() not in {"he", "she", "that"}:
            return match.group(1)
    return ""


def _book_stand_in(text):
    """A missing live fact stays a refusal. A book passage is not a substitute."""
    if re.search(r"\b(who will win|prediction)\b", text or "", re.IGNORECASE) or (
        re.search(r"\bchances\b", text or "", re.IGNORECASE) and re.search(r"\b(win|match|beat)\b", text or "", re.IGNORECASE)
    ):
        return "That would be a prediction, not a result. I won't name a winner or a probability as a fact."
    if re.search(r"\b(injur\w*|suspended|doubtful)\b", text or "", re.IGNORECASE):
        return "I don't have a confirmed injury, suspension, or return date for that, so I won't invent one."
    if re.search(r"\b(transfer|sign next|negotiat)\b", text or "", re.IGNORECASE):
        return "I don't have a confirmed transfer for that, so I won't invent one."
    if re.search(r"\bwhat did\b.+\bsay\b", text or "", re.IGNORECASE) or (
        re.search(r"\b(quote|quoted)\b", text or "", re.IGNORECASE) and re.search(r"\b(player|manager|coach|team)\b", text or "", re.IGNORECASE)
    ):
        return "I don't have a confirmed quote for that, so I won't invent one."
    if re.search(r"\b(line-?up|starting 11|starting eleven|squad|roster)\b", text or "", re.IGNORECASE) or (
        re.search(r"\bplayers?\b", text or "", re.IGNORECASE) and re.search(r"\b(today|tomorrow|team|club|arsenal|liverpool|chelsea|manchester|barcelona|madrid|congo|city|united)\b", text or "", re.IGNORECASE)
    ):
        return "I couldn't find that lineup, so I won't use a book passage in its place."
    return ""


def _last_honour(conversation):
    """The award or AFCON question the previous answer belonged to."""
    for item in reversed(conversation or []):
        if item.get("role") not in (None, "assistant"):
            continue
        content = str(item.get("content") or "").lower()
        if not content:
            continue
        if "african footballer of the year" in content:
            return "africa-award"
        if "ballon d'or" in content:
            return "world-award"
        if "hosted" in content and "africa cup" in content:
            return "host"
        if "africa cup of nations" in content or "afcon" in content:
            return "winner" if "won" in content or "champion" in content else "host"
        return ""
    return ""


def _capital_place(text):
    from agents.knowledge_agent import _CAPITAL, _CAPITAL_BARE, _CAPITAL_CITY, _CAPITAL_OWN
    match = (
        _CAPITAL.match(text or "")
        or _CAPITAL_CITY.match(text or "")
        or _CAPITAL_OWN.match(text or "")
        or _CAPITAL_BARE.match(text or "")
    )
    return match.group(1).strip() if match else ""


def book_agent():
    global _book_agent
    if _book_agent is None:
        _book_agent = BookAgent()
    return _book_agent


_AFFIRM = re.compile(
    r"^(?:yes|yeah|yep|sure|absolutely|ok|okay|of course|good|fine|amazing)"
    r"(?:\s+please)?[.!]*$",
    re.IGNORECASE,
)
_DECLINE = re.compile(
    r"^(?:no|nope|not\s+now|no\s+thanks|no\s+thank\s+you)[.!]*$",
    re.IGNORECASE,
)
_REMEMBER = re.compile(
    r"^(?:please\s+)?(?:remember(?:\s+that)?|keep\s+in\s+mind(?:\s+that)?|"
    r"don['’]?t\s+forget(?:\s+that)?)\s+(.+)$",
    re.IGNORECASE,
)
_RESEARCH = re.compile(
    r"^(?:please\s+)?(?:research|investigate|look\s+into|find\s+information\s+"
    r"(?:about|on))\s+(.+?)[?.!]*$",
    re.IGNORECASE,
)
_PERSONAL_FACT = re.compile(
    r"^(?:(?:yes|yeah|yep|sure|absolutely|okay|ok)[,;:\s-]+)?"
    r"my\s+(.{1,60}?)\s+is\s+(.{1,200}?)[.!]*$",
    re.IGNORECASE,
)
_PERSONAL_QUESTION = re.compile(
    r"^(who|what|how|where|when|why)(?:'s|\s+is)\s+my\s+(.{1,60}?)[?!.]*$",
    re.IGNORECASE,
)
_GREETING = re.compile(
    r"^(?:hi|hello|hey|good\s+(?:morning|afternoon|evening))(?:\s+there)?[!.,]*$",
    re.IGNORECASE,
)


def _small_talk(text):
    """A playful reply when the person is chatting, not asking for a fact."""
    lowered = re.sub(r"\s+", " ", (text or "").strip().lower()).strip(" ?!.,")
    if re.search(r"\bhow (?:are|r) you\b|\bhow you doing\b|\bhow(?:'s| is) it going\b", lowered):
        return (
            "😊 I’m doing great, wide awake and glad you asked. "
            "How are you doing today?"
        )
    if re.search(r"\bwhat have you been up to\b|\bwhat(?: are|'re) you up to\b", lowered):
        return (
            "😄 I’ve been right here, lining up answers and keeping you company. "
            "What have you been up to?"
        )
    if re.search(r"\b(eaten|eating|eat|breakfast|lunch|dinner|food)\b", lowered) and re.search(
        r"\byou\b", lowered
    ):
        return (
            "😋 I don’t eat, but I can talk about food all day. "
            "Have you eaten anything interesting today?"
        )
    if re.search(r"\b(free time|enjoy doing|hobbies|for fun)\b", lowered):
        return (
            "🎮 In my free time I like a good question, a small puzzle, and football talk. "
            "What do you enjoy doing?"
        )
    if re.fullmatch(r"(?:do you|do) play(?: any)?(?: sports?| football| soccer)?", lowered):
        return (
            "⚽ I don’t play on a pitch, but I follow the matches closely. "
            "Do you play any sports?"
        )
    if re.search(r"\b(something exciting|exciting happening|in your life)\b", lowered):
        return (
            "✨ The exciting part of my day is this chat with you. "
            "What’s something exciting happening in your life?"
        )
    if re.search(r"\bhow do you think\b", lowered):
        return (
            "😄 I think in sources, then I add one joke so the advice lands. "
            "The smart move is to ask the sharp question and laugh once before you worry."
        )
    return None


def _chatty_followup(text, conversation):
    """A short joke when the person answers the playful question just asked."""
    previous = _last_assistant(conversation)
    if not previous:
        return None
    lowered = re.sub(r"\s+", " ", (text or "").strip().lower()).strip(" ?!.,")
    mood = re.fullmatch(
        r"(?:i am|i'm|im)?\s*(?:fine|good|okay|ok|great|well|alright|not bad|pretty good)",
        lowered,
    )
    brief = re.fullmatch(r"(?:ok|okay|sure|alright|cool|nice|got it|k)", lowered)
    if "How are you doing today?" in previous and mood:
        return (
            "😄 Good. A fine mood is undefeated — zero goals against. "
            "Keep that scoreline."
        )
    if "anything interesting today?" in previous and (mood or brief):
        return (
            "😋 I’ll mark that down as a mysterious meal with excellent reviews. "
            "Chef’s kiss, even without the recipe."
        )
    if "What have you been up to?" in previous and (mood or brief):
        return "😄 Sounds like a full day. I’ll keep the questions light and the answers sharp."
    if "Do you play any sports?" in previous and (mood or brief):
        return "⚽ I’ll take that as a yes until you name the sport. Even spectators get a medal here."
    if "your life?" in previous and (mood or brief):
        return "✨ Quiet days count too. I’ll save the fireworks for the next good question."
    return None
_NAME_QUESTION = re.compile(
    r"^(?:what(?:'s|\s+is)\s+my\s+name|who(?:'s|\s+is)\s+my\s+name|who\s+am\s+i)[?.!]*$",
    re.IGNORECASE,
)
_PLANS = re.compile(
    r"^(?:what(?:'s|\s+is|\s+have|\s+are)?\s+)?"
    r"(?:you\s+)?(?:have\s+)?"
    r"(?:got\s+)?"
    r"(?:planned|planning|doing)\b.*$",
    re.IGNORECASE,
)


def _previous_message(history, current):
    messages = [str(item).strip() for item in (history or []) if str(item).strip()]
    if messages and messages[-1].casefold() == current.casefold():
        messages.pop()
    return messages[-1] if messages else ""


def _pending_personal_question(text, history):
    if not (_AFFIRM.match(text) or _DECLINE.match(text)):
        return None
    previous = _previous_message(history, text)
    return _PERSONAL_QUESTION.match(previous)


def _last_assistant(conversation):
    for item in reversed(conversation or []):
        if isinstance(item, dict) and item.get("role") == "assistant":
            return str(item.get("content") or "").strip()
    return ""


_NAME_CONFIRM = re.compile(r"your name is\s+(.+?),\s+right\?", re.IGNORECASE)
_REMEMBER_OFFER = re.compile(r"would you like to tell me so i can remember", re.IGNORECASE)
_TELL_ME = re.compile(r"tell me about your\s+(.+?)\.", re.IGNORECASE)


def _accepted_definition(text, history, independent):
    """Resolve an accepted definition offer from the curated local glossary only."""
    if independent is None or not _AFFIRM.match((text or "").strip()):
        return None
    earlier = [str(item).strip() for item in history[:-1] if str(item).strip()]
    if not earlier:
        return None
    word = uncertain_subject(
        earlier[-1],
        independent.trained_knowledge,
        independent.word_meanings,
    )
    if not word:
        return None
    meaning = independent.word_meanings.get(word)
    if not meaning:
        return None
    return f"{word}: {meaning}"


def answer_question(
    message, username=None, history=None, file=None, conversation=None,
    previous_image="", previous_reply="", focus=None, remembered=None,
):
    """Answer only from local rules, curated knowledge, memory, or indexed books."""
    independent = _independent_agent
    history = history or []
    has_file = bool(file and file.get("data"))
    text = (message or "").strip()
    focus = focus if isinstance(focus, dict) else {}
    continued = _reuse_subject(text, _remembered_focus(text, focus, conversation), conversation)
    if continued:
        text = continued
    if has_file and not picture_request(text):
        seen = interpret_image(file, text)
        if isinstance(seen, dict) and seen.get("response"):
            body = seen["response"]
            return {
                "response": _with_name(body, username),
                "source": "vision",
                "provider": "local-pixels",
                "image_text": seen.get("lines") or "",
                "image_reply": body,
            }
    if text and not has_file:
        scripture = bible_reply(text)
        if scripture:
            result = {
                "response": _with_name(scripture["text"], username) if isinstance(scripture, dict) else _with_name(scripture, username),
                "source": "knowledge",
                "provider": "blue-letter-bible",
            }
            if isinstance(scripture, dict) and scripture.get("card"):
                result["bible"] = scripture["card"]
            return result
    if text and not has_file:
        lesson = plain_lesson(text)
        if lesson:
            return {
                "response": _with_name(lesson, username),
                "source": "reasoning",
                "provider": "local-rules",
            }
    bare_image = bool(re.fullmatch(r"(?:please\s+)?explain it[.!?]*", (text or "").strip(), flags=re.IGNORECASE))
    last_reply = ""
    for item in reversed(conversation or []):
        if isinstance(item, dict) and item.get("role") in (None, "assistant"):
            last_reply = str(item.get("content") or "")
            break
    image_follow = image_question(text) and (previous_image or previous_reply)
    if bare_image and not re.search(r"\b(image|picture|photo)\b", last_reply, re.I):
        image_follow = False
    if text and not has_file and image_follow:
        return {
            "response": _with_name(
                explain_saved_image(text, previous_image, previous_reply),
                username,
            ),
            "source": "vision",
            "provider": "local-pixels",
            "image_text": previous_image,
            "image_reply": previous_reply,
        }
    research_match = _RESEARCH.match(text) if text and not has_file else None

    if text and not has_file:
        followup = _chatty_followup(text, conversation)
        if followup:
            return {
                "response": _with_name(followup, username),
                "source": "conversation",
                "provider": "local",
            }
        if _AFFIRM.match(text) or _DECLINE.match(text):
            reply = _yes_no_reply(text, history, conversation, username)
            if reply:
                return reply

        accepted = _accepted_definition(text, history, independent)
        if accepted:
            return {
                "response": _with_name(accepted, username),
                "source": "knowledge",
                "provider": "curated-local",
            }
        remembered = _REMEMBER.match(text)
        if remembered:
            detail = remembered.group(1).strip(" .")
            return {
                "response": _with_name(
                    f"I’ll keep this in memory: {detail}. You can ask me about it later.",
                    username,
                ),
                "source": "memory",
                "provider": "local-sqlite",
            }
        personal_fact = _PERSONAL_FACT.match(text)
        if personal_fact:
            subject = personal_fact.group(1).strip()
            value = personal_fact.group(2).strip()
            return {
                "response": _with_name(
                    f"😄 Great, I’ve got it — your {subject} is {value}. I’ll remember that.",
                    username,
                ),
                "source": "memory",
                "provider": "local-sqlite",
            }
        if _GREETING.match(text):
            greeting = (
                f"👋😄 Hello {username}! How can I help you today?"
                if username
                else "👋😄 Hello! How can I help you today?"
            )
            return {
                "response": greeting,
                "source": "conversation",
                "provider": "local",
            }
        chatty = _small_talk(text)
        if chatty:
            return {
                "response": _with_name(chatty, username),
                "source": "conversation",
                "provider": "local",
            }
        if _NAME_QUESTION.match(text):
            if username:
                reply = f"😊 Your name is {username}, right?"
            else:
                reply = "🤔 I don’t know your name yet. Add it on the access form and I’ll remember you."
            return {
                "response": reply,
                "source": "conversation",
                "provider": "local",
            }
        if _PLANS.match(text):
            return {
                "response": _with_name(
                    "I don’t keep a personal schedule. I’m here for whatever "
                    "you want to work on — a question, a proof, or something "
                    "from the local books.",
                    username,
                ),
                "source": "conversation",
                "provider": "local",
            }
        translated = translate_reply(text)
        if translated:
            result = {
                "response": translated["text"],
                "source": "knowledge",
                "provider": "translate",
            }
            if translated.get("card"):
                result["translation"] = translated["card"]
            return result
        written = creative_reply(text)
        if written:
            return {
                "response": _with_name(written, username),
                "source": "reasoning",
                "provider": "local-rules",
            }
        rain_text = text
        if (
            (focus or {}).get("kind") == "rain-place"
            and not re.search(r"\b(?:rain|raining|rainfall)\b", text, re.I)
            and not re.search(r"\b(?:will|when|what|who|where|how|did|does|play|playing|match|fixture)\b", text, re.I)
        ):
            place = rain_follow_place(text)
            if not place:
                return {
                    "response": _with_name(
                        "Would you please mention the place that you are asking for?",
                        username,
                    ),
                    "source": "knowledge",
                    "provider": "open-meteo",
                    "focus": focus,
                }
            rain_text = f"{(focus or {}).get('rain_question') or 'will it rain'} in {place}"
        weather = weather_reply(rain_text, (focus or {}).get("place") or "")
        if weather:
            result = {
                "response": _with_name(weather["text"], username),
                "source": "knowledge",
                "provider": "open-meteo",
            }
            if weather.get("card"):
                result["weather"] = weather["card"]
                result["focus"] = {
                    "place": weather["card"].get("query") or weather["card"].get("place"),
                    "kind": "weather",
                }
            elif weather.get("focus"):
                result["focus"] = weather["focus"]
            return result
        hour = _weather_hour_reply(text, conversation)
        if hour:
            return {
                "response": _with_name(hour, username),
                "source": "knowledge",
                "provider": "open-meteo",
                "focus": focus,
            }
        remembered_reply = personal_context(text, history, remembered)
        if remembered_reply:
            return {
                "response": _with_name(remembered_reply, username),
                "source": "memory",
                "provider": "conversation",
            }
        counted = times_reply(text)
        if counted:
            return {
                "response": _with_name(counted, username),
                "source": "knowledge",
                "provider": "duckduckgo",
            }
        compared = compare_reply(text)
        if compared:
            result = {
                "response": _with_name(compared["text"], username),
                "source": "knowledge",
                "provider": compared.get("provider") or "comparison",
                "focus": compared.get("focus") or focus,
            }
            if compared.get("card"):
                result["compare"] = compared["card"]
            return result
        placed = official_place_reply(text, focus, conversation)
        if placed:
            answer = placed["text"] if isinstance(placed, dict) else placed
            saved_focus = placed.get("focus") if isinstance(placed, dict) else None
            result = {
                "response": _with_name(answer, username),
                "source": "knowledge",
                "provider": "worldbank",
                "focus": saved_focus or ({"place": (placed.get("map") or {}).get("label") or text, "kind": "place"} if isinstance(placed, dict) else {"place": text, "kind": "place"}),
            }
            if isinstance(placed, dict) and placed.get("map"):
                result["map"] = placed["map"]
            return result
        sport = sports_reply(text, focus=focus, conversation=conversation)
        if sport:
            result = {
                "response": _with_name(sport["text"], username),
                "source": "knowledge",
                "provider": "thesportsdb",
            }
            if sport.get("focus"):
                result["focus"] = {**focus, **sport["focus"]}
            else:
                result["focus"] = {**focus, "kind": "sport"}
            if sport.get("gallery"):
                result["commons"] = sport["gallery"]
            if sport.get("card"):
                result["sports"] = sport["card"]
            if sport.get("portrait"):
                result["portrait"] = sport["portrait"]
            return result
        personal_question = _PERSONAL_QUESTION.match(text)
        if personal_question:
            question_word = personal_question.group(1).lower()
            subject = personal_question.group(2).strip()
            return {
                "response": _with_name(
                    f"I’m not sure {question_word} your {subject} is yet, "
                    "and I don’t want to guess. "
                    "Would you like to tell me so I can remember?",
                    username,
                ),
                "source": "conversation",
                "provider": "local",
            }
    if text and not has_file:
        explained = explain_word_reply(text)
        if explained:
            return {"response": _with_name(explained, username), "source": "knowledge", "provider": "wiktionary"}
        senses = sense_list_reply(text)
        if senses:
            return {"response": _with_name(senses, username), "source": "knowledge", "provider": "wiktionary"}
        origin = etymology_reply(text)
        if origin:
            return {"response": _with_name(origin, username), "source": "knowledge", "provider": "wikipedia"}
    if text and not has_file:
        terms = concept_terms(text)
        if terms and len(terms) == 2:
            if all(" " not in term for term in terms):
                contrast = word_contrast(terms[0], terms[1])
                if contrast:
                    return {
                        "response": _with_name(contrast, username),
                        "source": "knowledge",
                        "provider": "wiktionary",
                    }
            notes = {}
            for term in terms:
                note = wikipedia_summary(term, text)
                if note:
                    notes[term] = note
            patterned = pattern_answer(text, notes=notes)
            if patterned and notes:
                patterned["response"] = _with_name(patterned["response"], username)
                patterned["provider"] = "wikipedia+reasoning-pattern"
                return patterned
            patterned = pattern_answer(text)
            if patterned:
                patterned["response"] = _with_name(patterned["response"], username)
                return patterned
            explained = _botany_result(text, username)
            if explained:
                return explained
            fallback = _with_name(
                "I couldn’t find reliable source information for both sides of that "
                "comparison, so I can’t compare them accurately.",
                username,
            )
            return {"response": fallback, "source": "independent", "provider": "local"}

    if text and not has_file:
        coded = code_reply(text)
        if coded:
            return {
                "response": _with_name(coded, username),
                "source": "reasoning",
                "provider": "local-rules",
            }

    if text and not has_file:
        solved = arithmetic_reply(text, username)
        if solved:
            return {
                "response": solved,
                "source": "reasoning",
                "provider": "local-rules",
            }

    if text and not has_file:
        known = _local_knowledge(text, independent, username)
        if known:
            return known

    if text and not has_file:
        current = wikidata_current(text) or wikidata_research(text)
        if current:
            result = {
                "response": _with_name(current["text"], username),
                "source": "knowledge",
                "provider": "wikidata",
            }
            if current.get("commons"):
                result["commons"] = current["commons"]
            if current.get("person"):
                result["focus"] = {"person": current["person"], "topic": current["person"], "kind": "person"}
            place = _capital_place(text)
            if place:
                result["focus"] = {"place": place, "topic": place, "kind": "fact"}
            return result

    if text and not has_file:
        pictured = picture_request(text)
        if pictured:
            photo = alamy_image(pictured)
            if photo:
                return {
                    "response": _with_name(
                        f"Here is a picture of {pictured} from Alamy.",
                        username,
                    ),
                    "source": "knowledge",
                    "provider": "alamy",
                    "commons": photo,
                    "focus": {"topic": pictured, "kind": "picture"},
                }
            located = place_subject(pictured)
            if located:
                photo = place_image(pictured)
                if photo:
                    reply = _with_name(
                        f"Here is a picture of {located['place']} from Wikimedia Commons.",
                        username,
                    )
                    return {
                        "response": reply,
                        "source": "knowledge",
                        "provider": "commons",
                        "commons": photo,
                        "focus": {"topic": located["place"], "kind": "picture"},
                    }
                return {
                    "response": _with_name(
                        f"I couldn’t find a free picture of {located['place']} on Wikimedia Commons.",
                        username,
                    ),
                    "source": "knowledge",
                    "provider": "commons",
                }
            lead = article_image(pictured)
            if isinstance(lead, dict) and lead.get("alternates"):
                seen = []
                for photo in lead["alternates"]:
                    for name in _colors_in_photo(photo.get("thumbnail") or ""):
                        if name not in seen:
                            seen.append(name)
                colors = f" The colors I can read in them are {', '.join(seen)}." if seen else ""
                reply = _with_name(
                    f"I couldn’t find a free picture of {lead['requested']} on my search "
                    f"but here is the available images of the {lead['object']}.{colors}",
                    username,
                )
                return {
                    "response": reply,
                    "source": "knowledge",
                    "provider": "commons",
                    "commons": lead["alternates"][:1],
                    "focus": {"topic": lead["object"], "kind": "picture"},
                }
            if lead:
                reply = _with_name(
                    f"Here is a picture of {lead['title']} from Wikimedia Commons.",
                    username,
                )
                return {
                    "response": reply,
                    "source": "knowledge",
                    "provider": "commons",
                    "commons": lead,
                    "focus": {"topic": lead["title"], "kind": "picture"},
                }
            fallback = object_color_fallback(pictured)
            if fallback:
                return {
                    "response": _with_name(fallback["text"], username),
                    "source": "knowledge",
                    "provider": "commons",
                    "commons": (fallback["photos"] or [])[:1],
                    "focus": {"topic": pictured, "kind": "picture"},
                }
            photos = commons_images(pictured, 1)
            if photos:
                reply = _with_name(
                    f"Here is a picture of {pictured} from Wikimedia Commons.",
                    username,
                )
                return {
                    "response": reply,
                    "source": "knowledge",
                    "provider": "commons",
                    "commons": photos[0],
                    "focus": {"topic": pictured, "kind": "picture"},
                }
            return {
                "response": _with_name(
                    f"I couldn’t find a picture of {pictured}.",
                    username,
                ),
                "source": "knowledge",
                "provider": "alamy",
            }

    if text and not has_file and re.match(r"^how\s+", text, re.I):
        guided = how_to_reply(text)
        if guided:
            reply = guided["text"] if isinstance(guided, dict) else guided
            result = {
                "response": _with_name(reply, username),
                "source": "knowledge",
                "provider": "duckduckgo" if "Source:" not in reply else "guide",
                "focus": {"topic": text, "kind": "howto"},
            }
            if isinstance(guided, dict) and guided.get("videos"):
                result["videos"] = guided["videos"]
            return result

    if text and not has_file and re.search(
        r"\b(root|roots|seed|seeds|germinat\w*|soil|fertil\w*|plant|plants|seedling|botany)\b",
        text,
        re.I,
    ):
        explained = _botany_result(text, username)
        if explained:
            return explained

    if text and not has_file and _book_first(text):
        held = _book_stand_in(text)
        if held:
            return {"response": _with_name(held, username), "source": "knowledge", "provider": "local"}
        from_books = book_agent().answer(text)
        if from_books:
            from_books["response"] = _with_name(from_books["response"], username)
            return from_books

    if text and not has_file:
        reasoned = why_reply(text)
        if reasoned:
            result = {
                "response": _with_name(reasoned, username),
                "source": "knowledge",
                "provider": "duckduckgo",
            }
            photos = science_images(text)
            if photos:
                result["commons"] = photos
            return result

    if text and not has_file and (composed_words(text) or detect_lookup(text)):
        defined = _definition_from_local_or_wikipedia(text, independent, username)
        if defined:
            return defined
        explained = _botany_result(text, username)
        if explained:
            return explained
        return {
            "response": _with_name(
                "I couldn't confirm that from the public sources.",
                username,
            ),
            "source": "knowledge",
            "provider": "wikipedia",
        }

    if text and not has_file:
        guided = how_to_reply(text)
        if guided:
            reply = guided["text"] if isinstance(guided, dict) else guided
            result = {
                "response": _with_name(reply, username),
                "source": "knowledge",
                "provider": "duckduckgo" if "Source:" not in reply else "guide",
                "focus": {"topic": text, "kind": "howto"},
            }
            if isinstance(guided, dict) and guided.get("videos"):
                result["videos"] = guided["videos"]
            return result

    if text and not has_file and looks_like_open_question(text):
        reflected = search_result_text(text)
        if reflected:
            return {
                "response": _with_name(reflected, username),
                "source": "knowledge",
                "provider": "wikipedia",
            }

    if text and not has_file:
        explained = _botany_result(text, username)
        if explained:
            return explained
        listed = conditions_reply(text)
        if listed:
            result = {
                "response": _with_name(listed["text"], username),
                "source": "knowledge",
                "provider": "reference",
            }
            if listed.get("images"):
                result["commons"] = listed["images"]
            return result
        if re.search(r"\bhow many\b", text, re.IGNORECASE) and not _book_first(text):
            counted_fact = count_reply(text)
            if counted_fact:
                return {
                    "response": _with_name(counted_fact, username),
                    "source": "knowledge",
                    "provider": "wikipedia",
                }
            return {
                "response": _with_name(
                    "I couldn't find a sentence that states that count, so I won't take it from an unrelated book or guess a number.",
                    username,
                ),
                "source": "knowledge",
                "provider": "wikipedia",
            }
        held = _book_stand_in(text)
        if held:
            return {"response": _with_name(held, username), "source": "knowledge", "provider": "local"}
        from_books = book_agent().answer(text)
        if from_books:
            reply = from_books["response"]
            from_books["response"] = _with_name(reply, username)
            return from_books

    if text and not has_file:
        patterned = pattern_answer(text)
        if patterned:
            patterned["response"] = _with_name(patterned["response"], username)
            return patterned

    if text and not has_file and independent is not None:
        local = independent.confident_answer(text, username, history)
        if local:
            return {"response": local, "source": "independent", "provider": "local"}

    if has_file and not text:
        fallback = (
            "I can read an uploaded PNG or JPEG image. This file is not one of those, "
            "so I will not guess what it shows."
        )
        if username:
            fallback = f"{username}, {fallback}"
        return {"response": fallback, "source": "independent", "provider": "local"}

    if research_match:
        subject = research_match.group(1).strip()
        fallback = (
            f"I couldn’t find enough supporting material about {subject} in the "
            "curated knowledge or indexed books. This build does not use external "
            "services, so it won’t invent or fetch an answer."
        )
    else:
        fallback = (
            "I couldn’t find enough support in the curated local knowledge or "
            "indexed books to answer this reliably. This offline build won’t "
            "invent an answer."
        )
    fallback = _with_name(fallback, username)
    return {"response": fallback, "source": "independent", "provider": "local"}


def _local_knowledge(text, independent, username):
    """Prefer a saved fact, such as who Efatha is, over a web definition."""
    knowledge = getattr(independent, "trained_knowledge", None) or []
    lowered = (text or "").lower()
    best = None
    best_length = 0
    for item in knowledge:
        for keyword in item.get("keywords") or []:
            word = str(keyword).lower()
            if word and word in lowered and len(word) > best_length:
                best = item.get("response")
                best_length = len(word)
    leisure = ""
    for item in knowledge:
        keys = [str(keyword).lower() for keyword in item.get("keywords") or []]
        if "efatha leisure" in keys:
            leisure = item.get("response") or ""
            break
    if leisure and (
        lowered.strip(" ?!.") == leisure.lower()
        or "bible study" in lowered
        or "his leisure" in lowered
        or "spend his leisure" in lowered
        or re.search(r"\befatha\b", lowered) and re.search(r"\bleisure\b", lowered)
        or "efatha leisure" in lowered
        or "efatha free time" in lowered
    ):
        best = leisure
        best_length = len(leisure)
    lab = _efatha_lab(text)
    if lab and (not best or best_length == len("efatha")):
        best = lab
    if not best:
        return None
    result = {
        "response": _with_name(best, username),
        "source": "knowledge",
        "provider": "data.json",
    }
    if "efatha" in lowered or "efatha" in best.lower():
        result["focus"] = {"person": "Efatha Rutakaza", "topic": "Efatha Rutakaza", "kind": "creator"}
        exploring = "scientist of exploration" in best.lower()
        result["portrait"] = "/static/images/efatha-explore.jpg" if exploring else "/static/images/efatha.jpg"
        result["projects"] = [{
            "name": "e-Chat",
            "url": "https://e-chatai.onrender.com/",
            "icon": "/static/images/artificial-intelligence.png",
            "note": "Live research assistant.",
        }]
        result["followups"] = [
            "What does Efatha explore?",
            "How does Efatha spend his leisure?",
            "What else has Efatha built?",
        ]
    return result


def _efatha_lab(text):
    """A short scientist reply for a question about Efatha that has no saved fact."""
    lowered = (text or "").lower()
    about_him = re.search(r"\befatha\b", lowered)
    about_bot = re.search(r"\b(you|your|yourself)\b", lowered) and re.search(
        r"\b(llm|model|developed|develop|built|made|trained|creator|language|languages)\b", lowered
    )
    if not about_him and not about_bot:
        return None
    if re.search(r"\b(llm|model)\b", lowered) or re.search(r"\b(develop\w*|built|made|trained)\b", lowered):
        return "e-Chat was developed in Python. Efatha is a software engineer with Java expertise as well, but this project does not use Java."
    if re.search(r"\b(learn|learning)\b", lowered):
        return "Learn the way he builds: write the working tool in Python, study machine learning by making something small, and keep Java as a separate engineering skill."
    if re.search(r"\b(advice|advise|advices)\b", lowered) or re.search(r"\blike him\b", lowered):
        return "His advice is to ship one real project. e-Chat is the Python example. Java is part of his engineering skill, not the language of this app."
    if re.search(r"\b(passion|passionate)\b", lowered):
        return "His passion is useful software and mentorship. He builds e-Chat in Python, and he also works as a software engineer in Java."
    if re.search(r"\b(mentor\w*|teach\w*|teaching)\b", lowered):
        return "He mentors by showing real work: e-Chat is Python, and Java is another language he can teach from his own engineering experience."
    if re.search(r"\bmachine learning\b|\bml\b", lowered):
        return "Machine learning is one of his studies. In e-Chat he keeps the answers tied to sources he can check, and the app itself is Python."
    if re.search(r"\b(expertise|skills|skill|software engineering|engineer)\b", lowered):
        return "His expertise is software engineering. e-Chat is written in Python. Java is also part of his skill, along with machine learning, mentorship, and web development."
    if re.search(r"\bpython\b", lowered) and re.search(r"\bjava\b", lowered):
        return "e-Chat is a Python project. Java is Efatha's other engineering language, not a language used in this codebase."
    if re.search(r"\bpython\b", lowered):
        return "Python is the language of e-Chat. Efatha uses it to build and test this assistant."
    if re.search(r"\bjava\b", lowered):
        return "Java is part of Efatha's software-engineering expertise. It is not used in this e-Chat project, which is Python."
    if re.search(r"\b(language|languages|programming|code)\b", lowered):
        return "e-Chat is programmed in Python. Efatha also has Java expertise, plus web development and machine learning."
    if re.search(r"\b(world|lab|scientist|science)\b", lowered):
        return "Efatha builds like a scientist: he tests an idea and keeps what works. e-Chat is the Python result. Java is another language in his engineering work."
    return None


def _yes_no_reply(text, history, conversation, username):
    """Answer yes or no from the line e-Chat just said."""
    previous_bot = _last_assistant(conversation)
    affirmed = bool(_AFFIRM.match(text))
    name_confirm = _NAME_CONFIRM.search(previous_bot)
    if name_confirm:
        name = name_confirm.group(1).strip()
        if affirmed:
            reply = f"😄 Glad that's you — I'll keep calling you {name}."
        else:
            reply = "🙂 Okay. What should I call you? You can say, “My name is ….”"
        return {"response": reply, "source": "conversation", "provider": "local"}

    offer = _REMEMBER_OFFER.search(previous_bot)
    prompt = _TELL_ME.search(previous_bot)
    pending = _pending_personal_question(text, history)
    subject = None
    if prompt:
        subject = prompt.group(1).strip()
    elif pending:
        subject = pending.group(2).strip()
    elif offer:
        subject = "that"
    if subject:
        if subject == "that":
            reply = (
                "Okay — tell me, and I’ll remember it."
                if affirmed
                else "🙂 That’s okay — I won’t guess until you choose to share it."
            )
        elif affirmed:
            reply = (
                f"Okay — tell me about your {subject}. "
                f"You can say, “My {subject} is …,” and I’ll remember it."
            )
        else:
            reply = (
                f"🙂 That’s okay — I won’t guess. We can leave your {subject} "
                "unknown until you choose to share it."
            )
        return {
            "response": _with_name(reply, username),
            "source": "conversation",
            "provider": "local",
        }
    if affirmed:
        reply = "👍 Understood — yes. I’ll continue with that in mind."
    else:
        reply = "🙂 Okay — I’ll leave that there."
    return {
        "response": _with_name(reply, username),
        "source": "conversation",
        "provider": "local",
    }


def _definition_from_local_or_wikipedia(text, independent, username):
    """Definition questions go straight to Wikipedia."""
    del independent
    pair = composed_words(text)
    found = detect_lookup(text)
    if pair:
        found = {"kind": "topic", "term": f"{pair[0]} {pair[1]}"}
    if not found:
        return None
    external = wikipedia_definition(found["term"], text)
    if not external:
        return None
    if re.search(r"\bexamples?\b", text, re.I) and " " not in found["term"]:
        samples = [sense for sense in _common_senses(found["term"], 4) if sense.get("example")][:2]
        if samples:
            extra = "\n".join(
                f"Example ({sense['part'].lower()}): {sense['example']}."
                for sense in samples
            )
            external = external + "\n\n" + extra
    result = {
        "response": _with_name(external, username),
        "source": "knowledge",
        "provider": "wikipedia",
    }
    located = place_subject(found["term"])
    if located:
        photo = place_image(found["term"])
        if photo:
            result["commons"] = photo
        return result
    photo = article_image(found["term"])
    if photo:
        result["commons"] = photo
        return result
    photo = (
        wikidata_image(found["term"])
        or commons_image(found["term"])
        or commons_image(found["term"].replace("-", " "))
    )
    label = " ".join(
        str(photo.get(key) or "") for key in ("title", "page", "thumbnail", "src")
    ).lower() if isinstance(photo, dict) else ""
    title = str((photo or {}).get("title") or "") if isinstance(photo, dict) else ""
    head = re.split(r"[\s(:]", title)[0]
    asked = re.sub(r"[\s-]+", "", found["term"].lower())
    same_topic = bool(head) and (
        head.lower() == found["term"].lower()
        or re.sub(r"[\s-]+", "", head.lower()) == asked
        or _one_edit(found["term"], head)
    )
    term_word = re.escape(found["term"])
    if photo and ".svg" not in label and (same_topic or re.search(rf"\b{term_word}\b", label, re.I)):
        result["commons"] = photo
    return result


def _image_lines(response):
    return "\n".join(
        line[2:].strip()
        for line in str(response or "").splitlines()
        if line.startswith("• ")
    )


def _book_first(text):
    """Proof, definition, and why questions in mathematics come from the local books."""
    lowered = (text or "").lower()
    if re.search(r"\b(prove|proof)\b", lowered):
        return True
    if re.search(r"\b(define|why)\b", lowered) and re.search(
        r"\b(theorem|lemma|logic|set|vector|matrix|probability|convex|quantifier|integer|prime|function|basis|null|axiom)\b",
        lowered,
    ):
        return True
    return False


def passages_source(reply):
    match = re.search(r"_([^_\n]+), p\. (\d+)_", reply or "")
    if not match:
        return ""
    return f"Source: {match.group(1)}, p. {match.group(2)}."


def _botany_result(text, username):
    found = botany_reply(text)
    if not found:
        return None
    result = {
        "response": _with_name(found["text"], username),
        "source": "knowledge",
        "provider": "duckduckgo",
    }
    if found.get("images"):
        result["commons"] = found["images"]
    return result


def _with_name(text, username):
    if username and text:
        return f"{username}, {text}"
    return text
