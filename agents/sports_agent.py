"""Sports answers from TheSportsDB and English Wikipedia, or an explicit gap."""

import base64
import hashlib
import os
import random
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests

_API = "https://www.thesportsdb.com/api/v1/json/123"
_HEADERS = {"User-Agent": "Mozilla/5.0"}
_KAMPALA = ZoneInfo("Africa/Kampala")
_CACHE_TTL = 180
_FEED_CACHE = {}
_SPORT_SITE = (
    ("premier league", "Premier League", "https://www.premierleague.com/"),
    ("la liga", "La Liga", "https://www.laliga.com/"),
    ("bundesliga", "Bundesliga", "https://www.bundesliga.com/"),
    ("serie a", "Serie A", "https://www.legaseriea.it/"),
    ("ligue 1", "Ligue 1", "https://www.ligue1.com/"),
    ("champions league", "UEFA", "https://www.uefa.com/"),
    ("afcon", "CAF", "https://www.cafonline.com/"),
    ("africa cup", "CAF", "https://www.cafonline.com/"),
    ("african cup", "CAF", "https://www.cafonline.com/"),
    ("nba", "NBA", "https://www.nba.com/"),
    ("formula 1", "Formula 1", "https://www.formula1.com/"),
    ("ufc", "UFC", "https://www.ufc.com/"),
    ("wimbledon", "Wimbledon", "https://www.wimbledon.com/"),
    ("olympic", "Olympics", "https://olympics.com/"),
)
_ALIASES = {
    "drc": "DR Congo",
    "dr congo": "DR Congo",
    "rdc": "DR Congo",
    "congo kinshasa": "DR Congo",
    "democratic republic of congo": "DR Congo",
    "democratic republic of the congo": "DR Congo",
    "man utd": "Manchester United",
    "man united": "Manchester United",
    "congo brazza": "Congo",
    "congo brazzaville": "Congo",
    "congo brazaville": "Congo",
    "republic of the congo": "Congo",
    "republic of congo": "Congo",
}
_SQUAD_ASK = re.compile(
    r"\b(?:11|eleven)\b.{0,40}\b(?:start\w*|players?)\b"
    r"|\b(?:start\w*|players?)\b.{0,40}\b(?:11|eleven)\b"
    r"|\bline[- ]?up\b"
    r"|\b(?:list of|squad|roster)\b.{0,40}\bplayers?\b"
    r"|\bplayers?\s+(?:of|for)\b"
    r"|\b(?!many\b|best\b|all\b|these\b|those\b|some\b|other\b|good\b|top\b|young\b|key\b|both\b|few\b|most\b|any\b|the\b)[a-z0-9][\w'’.-]*(?:\s+[a-z0-9][\w'’.-]*){0,3}\s+players?\b",
    re.IGNORECASE,
)
_SKIP = {
    "the", "a", "an", "next", "last", "latest", "match", "result", "score",
    "live", "today", "tomorrow", "of", "for", "in", "on", "vs", "versus",
    "when", "does", "do", "is", "are", "which", "play", "playing", "fixture",
    "fixtures", "upcoming", "what", "who", "won", "against", "club", "team",
    "time", "his", "her", "their", "about", "age", "current", "happening",
    "football", "soccer", "matches", "games", "scheduled", "its", "now", "right",
    "show", "tell", "please", "display", "see", "want", "need", "can", "could",
    "would", "should", "let", "kindly", "you", "your", "our", "we", "us", "i",
}
_CONCEPTS = (
    (r"difference between football and rugby",
     "Association football uses a round ball and eleven players a side, and outfield players may not handle the ball. Rugby uses an oval ball, allows carrying the ball, and scores mainly by tries. A league is a season-long table. A tournament is a bracket or a short event that crowns a winner."),
    (r"difference between a league and a tournament",
     "A league ranks teams across a season, usually by points. A tournament is a separate event, often with a group stage or a knockout bracket, and it ends when a champion is decided."),
    (r"how many players are on a standard football|how many players (?:does|do|are on|in) (?:a |an )?(?:standard )?football",
     "A standard association-football team has eleven players on the pitch, including the goalkeeper. Competitions set their own substitute limits."),
    (r"how many .{0,40}netball",
     "A netball team has seven players on court: goal shooter, goal attack, wing attack, centre, wing defence, goal defence, and goal keeper. Substitutes are a competition rule, not an eighth player on court."),
    (r"how many .{0,50}rugby union",
     "A rugby union team has fifteen players on the field. Replacements are set by the competition, not by adding them to those fifteen."),
    (r"how many .{0,50}rugby league",
     "A rugby league team has thirteen players on the field. Interchanges are set by the competition."),
    (r"how many .{0,40}rugby",
     "A rugby union team has fifteen players on the field. A rugby league team has thirteen. The question does not name the code, so both counts are the laws of those games."),
    (r"purpose of the olympic games",
     "The Olympic Games are a multi-sport meeting of national teams and athletes, held every four years in summer and winter editions. The sports on the programme change by edition."),
    (r"which sports use a referee",
     "Football, rugby, basketball, and boxing all use a referee to apply the laws during play. The title and the powers differ by sport."),
    (r"scoring system work in basketball",
     "In basketball a shot inside the arc is worth two points, a shot from beyond the arc is worth three, and a free throw is worth one. The team with more points at the end of the regulation periods wins, unless overtime is needed."),
    (r"grand slam in tennis",
     "A tennis Grand Slam is one of the four major tournaments: the Australian Open, the French Open, Wimbledon, and the US Open. Winning all four in one calendar year is a calendar-year Grand Slam."),
    (r"formula 1 determine its champion",
     "Formula 1 awards points for finishing positions in each Grand Prix. The driver and the constructor with the most points at the end of the season are the champions. The points table is set by the FIA regulations for that season."),
    (r"difference between boxing and mma",
     "Boxing is fought with the fists, under rounds and a weight class. MMA allows strikes and grappling, also in rounds and weight classes. They are different rule sets, not the same sport."),
    (r"offside rule",
     "In association football an attacker is offside when a teammate plays the ball and that attacker is nearer the opponent's goal line than both the ball and the second-last opponent, and is involved in active play. It is judged at the moment the ball is played, not when the attacker receives it."),
    (r"when is a penalty awarded",
     "A penalty kick is awarded when a player commits a direct free-kick offence inside the opponent's penalty area."),
    (r"after a red card",
     "A sent-off player leaves the pitch and cannot be replaced. The team continues with one fewer player. The competition decides any further suspension."),
    (r"how does var work",
     "VAR is a video review. The referee can overturn a decision only for a clear error on a goal, a penalty, a direct red card, or mistaken identity. The referee remains the decision-maker."),
    (r"how many substitutions",
     "The number of substitutes depends on the competition. Many senior football competitions allow five substitutes. I will not treat that number as universal without that competition's regulations."),
    (r"what is extra time",
     "Extra time is an added period played when a knockout match is level after 90 minutes and the competition requires a winner. If it is still level, a penalty shootout may follow."),
    (r"penalty shootout",
     "In a football penalty shootout each team takes kicks from the penalty mark, alternating. Each team takes five kicks unless the result is already decided, then sudden death continues if the scores are level."),
    (r"away-goals rule",
     "The away-goals rule used to break a tie by counting goals scored away from home. UEFA removed it from its club competitions from 2021/22. A competition that still uses it will say so in its own regulations."),
    (r"false nine",
     "A false nine is a centre-forward who drops away from the last defender into midfield, so a teammate can run into the space left behind."),
    (r"4-3-3|4 3 3",
     "A 4-3-3 lines up four defenders, three midfielders, and three forwards. The shape describes the starting positions, not a guarantee of how the team defends."),
    (r"high press",
     "High pressing means the team tries to win the ball back in the opponent's half, close to the opponent's goal, instead of waiting near its own penalty area."),
    (r"man-marking and zonal",
     "Man-marking assigns a defender to follow a specific opponent. Zonal marking assigns each defender to an area of the pitch. Teams often mix the two."),
    (r"what is a release clause",
     "A release clause is a fee written into a contract. If a buying club pays that fee and the other conditions are met, the selling club must allow the player to talk to that club. The exact effect depends on the contract and the league's rules."),
    (r"difference between a loan and a permanent",
     "A loan moves a player to another club for a limited period. The registration usually returns to the owning club. A permanent transfer moves the registration to the new club."),
    (r"difference between atp and wta",
     "The ATP runs the main men's professional tennis tour. The WTA runs the main women's professional tennis tour. They are separate tours with their own rankings."),
    (r"how points are awarded in rugby",
     "In rugby union a try is worth five points, a conversion two, a penalty goal three, and a drop goal three. Rugby league uses its own values, so the code matters."),
)


_SIDE = (
    ("rugby union", "A rugby union team has fifteen players on the field."),
    ("rugby league", "A rugby league team has thirteen players on the field."),
    ("rugby", "A rugby union team has fifteen players on the field. A rugby league team has thirteen. The question does not name the code, so both counts are the laws of those games."),
    ("beach volleyball", "A beach-volleyball team has two players on the court."),
    ("volleyball", "A volleyball team has six players on the court."),
    ("netball", "A netball team has seven players on court."),
    ("basketball", "A basketball team has five players on the court."),
    ("ice hockey", "An ice-hockey team has six players on the ice."),
    ("field hockey", "A field-hockey team has eleven players on the pitch."),
    ("hockey", "Ice hockey has six players on the ice. Field hockey has eleven on the pitch. The question does not name which hockey, so both counts are the laws of those games."),
    ("water polo", "A water-polo team has seven players in the water."),
    ("handball", "A handball team has seven players on the court."),
    ("american football", "An American-football team has eleven players on the field."),
    ("football", "An association-football team has eleven players on the pitch, including the goalkeeper."),
    ("soccer", "An association-football team has eleven players on the pitch, including the goalkeeper."),
    ("cricket", "A cricket team has eleven players in the side."),
    ("baseball", "A baseball team has nine players on the field."),
    ("softball", "A softball team has nine players on the field."),
    ("tennis", "Tennis singles is one player a side. Tennis doubles is two players a side."),
)


def _players_on_side(text):
    """How many players a game puts on the field, not a fixture search."""
    if not re.search(r"\bhow many\b", text or "", re.IGNORECASE):
        return None
    if not re.search(r"\bplayers?\b", text or "", re.IGNORECASE):
        return None
    lowered = (text or "").lower()
    for name, answer in _SIDE:
        if re.search(rf"\b{re.escape(name)}\b", lowered):
            return {"text": answer + "\n\nThis is the number on the field for that game. It is not a fixture."}
    named = re.search(
        r"\bhow many\s+players?\s+(?:are\s+)?(?:there\s+)?(?:in|on|does|do|for)\s+(?:a|an|the)?\s*(.+?)(?:\s+(?:game|team|match|side))?\s*$",
        lowered,
    )
    game = (named.group(1).strip(" ?.") if named else "") or "that game"
    return {
        "text": f"I don't have the number of players on the field for {game}, so I won't invent one or look it up as a fixture.",
    }


def sports_reply(message, focus=None, conversation=None):
    """Answer a sports question, or return None when the message is not about sport."""
    focus = dict(focus or {})
    text = _continue_headline(_bind(re.sub(r"\s+", " ", (message or "")).strip(), focus, conversation), conversation)
    if not text:
        return None
    if re.search(r"\b(induction|theorem|proof|prove|lemma|axiom)\b", text, re.IGNORECASE):
        return None
    on_side = _players_on_side(text)
    if on_side:
        return on_side
    concept = _concept(text)
    if concept:
        return concept
    if _SQUAD_ASK.search(text) and not re.search(r"\bhow many\b", text, re.IGNORECASE):
        return _lineup_answer(text, focus)
    honour = _honour_answer(text)
    if honour:
        return honour
    if re.search(r"\b(injur\w*|suspended|doubtful)\b", text, re.IGNORECASE):
        return {"text": "I don't have a confirmed injury, suspension, or return date for that, so I won't invent one."}
    if re.search(r"\b(likely|predict|prediction|who will win)\b", text, re.IGNORECASE) or (
        re.search(r"\bchances\b", text, re.IGNORECASE) and re.search(r"\b(win|match|beat)\b", text, re.IGNORECASE)
    ):
        return {"text": "That would be a prediction, not a result. I won't name a winner or a probability as a fact."}
    if re.search(r"\bwhat did\b.+\bsay\b", text, re.IGNORECASE) or (
        re.search(r"\b(quote|quoted)\b", text, re.IGNORECASE) and re.search(r"\b(player|manager|coach|team)\b", text, re.IGNORECASE)
    ):
        return {"text": "I don't have a confirmed quote for that, so I won't invent one."}
    if re.search(r"\b(sign next|interested in|negotiat|free agents|transfer developments)\b", text, re.IGNORECASE):
        return _no_rumour(text, focus)
    if re.search(r"\b(scored|scorer|scorers)\b", text, re.IGNORECASE):
        return _scorer_answer(text, focus)
    if re.search(r"\blive\b", text, re.IGNORECASE) and re.search(r"\bscore", text, re.IGNORECASE):
        return _livescore_answer(text)
    if re.search(r"\byesterday\b", text, re.IGNORECASE) and re.search(r"\b(result|score|match|matches|game|games)\b", text, re.IGNORECASE):
        return _yesterday_answer(text)
    board = _competition_board(text)
    if board:
        return board
    playing = _playing_answer(text, focus)
    if playing:
        return playing
    if re.search(r"\b(today|live|tomorrow|this week|this month|top|best|popular)\b", text, re.IGNORECASE) and re.search(
        r"\b(match|matches|game|games|fixture|fixtures|live|afcon|playing)\b", text, re.IGNORECASE
    ):
        return _day_answer(text)
    if re.search(r"\b(who is|born|position|how old|nationality|age)\b", text, re.IGNORECASE):
        profile = _player_profile(text)
        if profile:
            return profile
        return None
    if re.search(r"\b(plays for|play for|which club|which team|represent)\b", text, re.IGNORECASE):
        return _player_club(text)
    if re.search(r"\b(career|clubs has|which clubs|joined|trophies|debut)\b", text, re.IGNORECASE):
        return _career(text)
    if _looks_sports(text) and re.search(r"\bcompare\b|\bbetter between\b|\bwho is better\b", text, re.IGNORECASE):
        return _compare(text)
    history = _history(text)
    if history:
        return history
    if re.search(r"\b(standing|standings|ranking|rankings)\b", text, re.IGNORECASE) or (
        re.search(r"\brank\b", text, re.IGNORECASE) and re.search(r"\bfifa\b", text, re.IGNORECASE)
    ) or (
        re.search(r"\btop\s+\d+\b|\b\d+\s+top\b|\btop teams\b", text, re.IGNORECASE) and _named_league(text)
    ):
        table = _standing_answer(text)
        if table:
            return table
    if re.search(r"\bfifa\b", text, re.IGNORECASE) and re.search(r"\b(rank|ranking|rankings|standings|top\s+\d+)\b", text, re.IGNORECASE):
        return _fifa_rankings(text)
    if re.search(r"\b(news|dismissed|broke records)\b", text, re.IGNORECASE):
        return {"text": "I don't have a dated news report for that, so I won't turn a rumour into a confirmed story."}
    direct = _direct_fixture(text, focus)
    if direct:
        return direct
    if not _looks_sports(text):
        return None
    return _fixture_answer(text)


def _direct_fixture(text, focus):
    if re.search(r"\b(starters|starting 11|starting eleven|lineup|line-up|11 players|11 starts|players of that match)\b", text, re.IGNORECASE):
        return _lineup_answer(text, focus)
    earlier = (focus or {}).get("matchup") or ""
    if re.search(r"\bvs\.?\b|\bversus\b", text, re.IGNORECASE):
        return _versus_answer(text)
    if re.search(r"\b(score|last played|last play|last match)\b", text, re.IGNORECASE) or (
        re.search(r"\b(did|has)\b", text, re.IGNORECASE) and re.search(r"\b(win|won)\b", text, re.IGNORECASE)
    ):
        if earlier and not _subject(text):
            return _versus_answer(earlier)
        if re.search(r"\band\b", text, re.IGNORECASE):
            return _versus_answer(re.sub(r"\band\b", " vs ", text, count=1, flags=re.IGNORECASE))
        dated = _score_on_day(text)
        if dated:
            return dated
        return _last_answer(text, focus)
    if re.search(r"\bwhen\b", text, re.IGNORECASE) and re.search(r"\bplay", text, re.IGNORECASE):
        return _when_answer(text)
    return None


def _when_answer(text):
    league = _named_league(text)
    if league:
        cleaned = text or ""
        for pattern, *_rest in _COMPETITIONS:
            cleaned = re.sub(pattern, " ", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\bin\b", " ", cleaned, flags=re.IGNORECASE)
        name = _subject(cleaned)
        found = _espn_next(name, league[0]) if name else None
    else:
        name = _subject(text)
        found = _next_fixture(name) if name else None
    if not found:
        label = f"{name} in the {league[1]}" if league and name else (name or "that team")
        return {"text": f"I couldn't find a next match for {label}, so I won't invent a date."}
    event, team = found
    return {
        "text": f"{_event_line(event)}\n\n{_fixture_source(event)}",
        "focus": {"team": team["name"], "event": event.get("id") or "", "espn_league": event.get("espn_league") or ""},
    }


def _parse_question(text):
    """Read a sports question once: intent, team, competition, and day."""
    today = datetime.now(_KAMPALA).date()
    if re.search(r"\blast time\b", text or "", re.IGNORECASE):
        day, label = None, "last time"
    elif re.search(r"\byesterday\b", text or "", re.IGNORECASE):
        day, label = today - timedelta(days=1), "yesterday"
    elif re.search(r"\btoday\b", text or "", re.IGNORECASE):
        day, label = today, "today"
    else:
        day, label = None, ""
    competition = _named_league(text)
    standing = bool(re.search(r"\b(standing|standings|ranking|rankings)\b", text or "", re.IGNORECASE) or (
        re.search(r"\brank\b", text or "", re.IGNORECASE) and re.search(r"\bfifa\b", text or "", re.IGNORECASE)
    ) or (
        re.search(r"\btop\s+\d+\b|\b\d+\s+top\b|\btop teams\b", text or "", re.IGNORECASE) and competition
    ))
    score = bool(label) and bool(
        re.search(r"\b(score|result|results)\b", text or "", re.IGNORECASE)
        or (re.search(r"\b(did|has)\b", text or "", re.IGNORECASE) and re.search(r"\b(win|won)\b", text or "", re.IGNORECASE))
    )
    if standing:
        intent = "standing"
        team = _standing_name(text)
    else:
        intent = "score" if score else ""
        team = _subject(text)
    return {
        "intent": intent,
        "team": team,
        "competition": competition,
        "day": day,
        "label": label,
        "limit": _top_count(text) if standing else None,
    }


def _score_on_day(text):
    """Final score for one team on today, yesterday, or the last time they played."""
    parsed = _parse_question(text)
    if parsed["intent"] != "score":
        return None
    name = parsed["team"]
    day, label = parsed["day"], parsed["label"]
    if not name:
        return {"text": "Name the country or team. I won't invent a score."}
    source = "\n\nSource: [LiveScore](https://www.livescore.com/en/), retrieved for this answer."
    if day is None:
        events = _pick_team_fixture(_team_events([name]))
        finished = [event for event in events if (event.get("time") or "").upper() in {"FT", "AET", "PEN"}]
        event = (finished or [None])[0]
        if not event:
            return {"text": f"LiveScore has no completed match listed for {name}, so I won't invent a score.{source}"}
        return {"text": f"{_livescore_line(event)} That was the final score the last time they played.{source}", "focus": {"team": name, "home": event.get("home") or "", "away": event.get("away") or "", "eid": event.get("eid") or ""}}
    stamp = day.strftime("%Y%m%d")
    events = [
        event for event in _livescore_events(
            f"https://prod-public-api.livescore.com/v1/api/app/date/soccer/{stamp}/0?locale=en&MD=1"
        )
        if _names_in([name], event)
    ]
    finished = [event for event in events if (event.get("time") or "").upper() in {"FT", "AET", "PEN"}]
    if not finished:
        if events:
            return {"text": f"{_livescore_line(events[0])} That match is not finished, so there is no final score yet.{source}"}
        return {"text": f"LiveScore has no completed match for {name} {label} ({day.isoformat()}, Africa/Kampala). I won't invent a score.{source}"}
    event = finished[0]
    return {
        "text": f"{_livescore_line(event)} That was the final score {label}.{source}",
        "focus": {"team": name, "home": event.get("home") or "", "away": event.get("away") or "", "eid": event.get("eid") or ""},
    }


def _last_answer(text, focus):
    name = _subject(text) or (focus or {}).get("team") or ""
    found = _last_completed(name) if name else None
    if not found:
        return {"text": f"I couldn't find a completed match for {name or 'that team'}, so I won't invent a score."}
    event, team = found
    return {
        "text": f"{_score_line(event)} That was the last listed match.\n\n{_fixture_source(event)}",
        "focus": {"team": team["name"], "event": event.get("id") or "", "espn_league": event.get("espn_league") or ""},
        "card": _match_card(event.get("title") or team["name"], [event]),
    }


def _versus_answer(text):
    parts = re.split(r"\s+\bvs\.?\b\s+|\s+\bversus\b\s+", text, maxsplit=1, flags=re.IGNORECASE)
    if len(parts) < 2:
        return None
    left = _subject(parts[0]) or parts[0]
    right = _subject(parts[1]) or parts[1]
    item = _espn_pick(left)
    if not item:
        return {"text": f"I couldn't find {left} on the football schedule, so I won't invent a score."}
    other = _plain(right)
    found = []
    seen = set()
    for candidate in _espn_items(left) + [_world_cup_item(_espn_pick(left))]:
        if not candidate or not candidate.get("id") or not candidate.get("league"):
            continue
        key = (str(candidate["id"]), candidate["league"])
        if key in seen:
            continue
        seen.add(key)
        for raw in _espn_schedule(candidate):
            event = _read_event(raw, candidate)
            if event and other in _plain(event["title"]):
                found.append(event)
    finished = [event for event in found if event.get("finished") and event.get("home_score") not in (None, "")]
    if finished:
        event = sorted(finished, key=lambda item: item.get("date") or "", reverse=True)[0]
        return {
            "text": f"{_score_line(event)} That was the last listed meeting.\n\n{_fixture_source(event)}",
            "focus": {"team": item.get("displayName") or left, "event": event.get("id") or "", "espn_league": event.get("espn_league") or "", "matchup": text},
            "card": _match_card(event.get("title") or "", [event]),
        }
    if found:
        event = sorted(found, key=lambda item: item.get("date") or "")[0]
        return {
            "text": f"That match has not been played. {_event_line(event)}\n\n{_fixture_source(event)}",
            "focus": {"team": item.get("displayName") or left, "event": event.get("id") or "", "espn_league": event.get("espn_league") or "", "matchup": text},
        }
    upcoming = _next_fixture(left)
    if upcoming and other in _plain(upcoming[0]["title"]):
        event, team = upcoming
        return {
            "text": f"That match has not been played. {_event_line(event)}\n\n{_fixture_source(event)}",
            "focus": {"team": team["name"], "event": event.get("id") or "", "espn_league": event.get("espn_league") or "", "matchup": text},
        }
    return {
        "text": f"I couldn't find a listed meeting between {left} and {right}, so I won't invent the score.",
        "focus": {"team": item.get("displayName") or left, "matchup": text},
    }


def _lineup_answer(text, focus):
    focus = focus or {}
    team_name = _subject(text) or (focus or {}).get("team") or ""
    squad = _squad_list(text if team_name else f"players of {team_name}") if team_name or _subject(text) else None
    if squad and squad.get("card"):
        return squad
    if re.search(r"\b(list of|squad|roster)\b", text, re.IGNORECASE):
        return squad or {"text": "Name the team. I won't invent a list of players."}
    team_name = _subject(text) or focus.get("team") or ""
    if not team_name and not focus.get("event"):
        return {"text": "Name the team. I won't invent a starting 11."}
    use_saved = bool(re.search(r"\bthat match\b", text, re.IGNORECASE) and focus.get("event") and focus.get("espn_league"))
    if use_saved:
        event = {"id": focus.get("event"), "espn_league": focus.get("espn_league"), "title": "that match", "date": "", "time": "", "venue": "", "league": "", "local": ""}
        team = {"name": focus.get("team") or team_name}
    else:
        found = _next_fixture(team_name) if team_name else None
        if not found:
            return {"text": f"I couldn't find {team_name} on the football schedule, so I won't invent a starting 11."}
        event, team = found
    specific_match = bool(re.search(r"\b(next|tomorrow|that match)\b", text, re.IGNORECASE))
    lines = _starter_lines(event)
    if lines:
        return _with_boards({
            "text": f"Starting 11 for {event.get('title')} on {event.get('date')}:\n" + "\n".join(lines) + "\n\nSource: ESPN match summary, retrieved for this answer.",
            "focus": {"team": team["name"], "event": event.get("id") or "", "espn_league": event.get("espn_league") or ""},
        }, lines, team["name"])
    if specific_match:
        return {
            "text": f"The starting 11 for {event.get('title')} on {event.get('date')} at {event.get('time') or 'an unlisted time'} Africa/Kampala is not published, so I won't invent the names.",
            "focus": {"team": team["name"], "event": event.get("id") or "", "espn_league": event.get("espn_league") or ""},
        }
    previous = _last_completed(team_name)
    if previous:
        last_event, last_team = previous
        previous_lines = _starter_lines(last_event)
        if previous_lines:
            return _with_boards({
                "text": (
                    f"The starting 11 for the next match is not published. "
                    f"The last listed match was {_score_line(last_event)}\n"
                    + "\n".join(previous_lines)
                    + "\n\nSource: ESPN match summary, retrieved for this answer."
                ),
                "focus": {"team": last_team["name"], "event": last_event.get("id") or "", "espn_league": last_event.get("espn_league") or ""},
            }, previous_lines, last_team["name"])
    return {
        "text": f"The starting 11 for {event.get('title')} on {event.get('date')} at {event.get('time') or 'an unlisted time'} Africa/Kampala is not published, so I won't invent the names.",
        "focus": {"team": team["name"], "event": event.get("id") or "", "espn_league": event.get("espn_league") or ""},
    }


def _team_key(name):
    plain = _plain(name)
    plain = plain.replace("munchen", "munich").replace("nurnberg", "nuremberg").replace("koln", "cologne")
    plain = re.sub(r"\b(fc|cf|ac|sc|sv)\b", " ", plain)
    plain = re.sub(r"\s+", " ", plain).strip()
    mapped = _plain(_ALIASES.get(plain, name))
    mapped = mapped.replace("munchen", "munich")
    if plain in {"congo dr", "dr congo", "drc"} or mapped in {"dr congo", "drc"}:
        return "dr congo"
    return plain or mapped


def _same_team(left, right):
    one, other = _team_key(left), _team_key(right)
    return bool(one and other and (one == other or one in other or other in one))


def _with_boards(result, lines, team_name):
    wanted = _team_key(team_name)
    label = ""
    for line in lines:
        side = line.split(":", 1)[0].strip()
        if side and _same_team(side, team_name):
            label = side
            break
    squad = _squad_list(f"players of {label or team_name}") if (label or team_name) else None
    card = (squad or {}).get("card")
    if card and (not wanted or _same_team(card.get("title") or "", team_name)):
        result["card"] = card
    return result


def _starter_lines(event):
    league = event.get("espn_league") or ""
    event_id = event.get("id") or ""
    if not league or not event_id:
        return []
    try:
        page = requests.get(
            f"https://site.api.espn.com/apis/site/v2/sports/soccer/{league}/summary",
            params={"event": event_id},
            headers=_HEADERS,
            timeout=12,
        )
        page.raise_for_status()
        rosters = page.json().get("rosters") or []
    except (requests.RequestException, ValueError):
        return []
    lines = []
    for side in rosters:
        starters = [player for player in (side.get("roster") or []) if player.get("starter")]
        label = ((side.get("team") or {}).get("displayName") or side.get("homeAway") or "Team")
        names = [((player.get("athlete") or {}).get("displayName") or "") for player in starters[:11]]
        names = [name for name in names if name]
        if names:
            lines.append(f"{label}: " + ", ".join(names))
    return lines


def _squad_list(text):
    team_name = _subject(text)
    if not team_name:
        return {"text": "Name the team. I won't invent a list of players."}
    pictured = _espn_xi(team_name)
    if pictured:
        return pictured
    found = _fotmob_team(team_name)
    if not found:
        return {"text": f"I couldn't find {team_name} on the football list, so I won't invent the players."}
    team_id, shown = found
    page = _fotmob_json(f"/api/data/teams?id={team_id}") or {}
    lineup = (page.get("overview") or {}).get("lastLineupStats") or {}
    starters = lineup.get("starters") or []
    players = []
    for player in starters:
        layout = player.get("verticalLayout") or {}
        try:
            across = float(layout.get("x"))
            down = float(layout.get("y"))
        except (TypeError, ValueError):
            continue
        rating = ((player.get("performance") or {}).get("rating"))
        players.append({
            "name": player.get("name") or "",
            "image": f"https://images.fotmob.com/image_resources/playerimages/{player.get('id')}.png",
            "rating": rating if isinstance(rating, (int, float)) else "",
            "shirt": player.get("shirtNumber") or "",
            "x": across,
            "y": down,
        })
    if not players:
        return {"text": f"No published lineup with pictures was found for {shown}, so I won't invent the players."}
    formation = lineup.get("formation") or ""
    return {
        "text": (
            f"Last starting XI for {shown}"
            + (f", {formation}" if formation else "")
            + ".\n\nSource: [FotMob](https://www.fotmob.com/teams/"
            + f"{team_id}/overview/{shown.lower().replace(' ', '-')}), retrieved for this answer."
        ),
        "focus": {"team": shown},
        "card": {"kind": "xi", "title": shown, "formation": formation, "players": players},
    }


_SLOT = {
    "1": (0.50, 0.11),
    "2": (0.84, 0.29),
    "5": (0.62, 0.29),
    "6": (0.38, 0.29),
    "3": (0.16, 0.29),
    "4": (0.64, 0.47),
    "8": (0.36, 0.47),
    "7": (0.84, 0.65),
    "10": (0.50, 0.65),
    "11": (0.16, 0.65),
    "9": (0.50, 0.84),
}


def _roster_facts(league, team_id):
    """Country and flag for each player on the published club roster."""
    if not league or not team_id:
        return {}
    try:
        response = requests.get(
            f"https://site.api.espn.com/apis/site/v2/sports/soccer/{league}/teams/{team_id}/roster",
            headers=_HEADERS,
            timeout=12,
        )
        response.raise_for_status()
        athletes = response.json().get("athletes") or []
    except (requests.RequestException, ValueError):
        return {}
    facts = {}
    for athlete in athletes:
        if not isinstance(athlete, dict):
            continue
        flag = ((athlete.get("flag") or {}).get("href") or "")
        facts[str(athlete.get("id") or "")] = {
            "country": athlete.get("citizenship") or "",
            "flag": flag if str(flag).startswith("https://") else "",
        }
    return facts


def _captain_name(body):
    """The player the match report names as captain, when it names one."""
    found = []

    def walk(node, depth=0):
        if depth > 7:
            return
        if isinstance(node, dict):
            for key, value in node.items():
                if key in {"rosters", "plays", "boxscore", "standings"}:
                    continue
                walk(value, depth + 1)
        elif isinstance(node, list):
            for value in node[:20]:
                walk(value, depth + 1)
        elif isinstance(node, str) and "captain" in node.lower():
            found.append(re.sub(r"<[^>]+>", " ", node))

    walk(body or {})
    match = re.search(
        r"\bcaptain\s+([A-Z][A-Za-zÀ-ÿ'’.-]+(?:\s+[A-Z][A-Za-zÀ-ÿ'’.-]+){0,3})",
        " ".join(found),
    )
    return match.group(1).strip() if match else ""


def _espn_xi(team_name):
    """The asked team's last starting 11, with each published headshot."""
    found = _last_completed(team_name)
    if not found:
        return None
    event, team = found
    league = event.get("espn_league") or ""
    event_id = event.get("id") or ""
    if not league or not event_id:
        return None
    try:
        page = requests.get(
            f"https://site.api.espn.com/apis/site/v2/sports/soccer/{league}/summary",
            params={"event": event_id},
            headers=_HEADERS,
            timeout=12,
        )
        page.raise_for_status()
        body = page.json()
        rosters = body.get("rosters") or []
    except (requests.RequestException, ValueError):
        return None
    players = []
    asked = team.get("name") or team_name
    chosen = []
    for side in rosters:
        label = ((side.get("team") or {}).get("displayName") or "")
        if _team_key(label) == _team_key(asked):
            chosen.append(side)
    if not chosen:
        loose = [side for side in rosters if _same_team(((side.get("team") or {}).get("displayName") or ""), asked)]
        if len(loose) == 1:
            chosen = loose
        elif loose:
            chosen = [max(loose, key=lambda side: len(_team_key(((side.get("team") or {}).get("displayName") or ""))))]
    for side in chosen:
        starters = [player for player in (side.get("roster") or []) if player.get("starter")][:11]
        for index, player in enumerate(starters):
            athlete = player.get("athlete") or {}
            name = athlete.get("displayName") or ""
            if not name:
                continue
            slot = str(player.get("formationPlace") or "")
            across, down = _SLOT.get(slot, (0.15 + (index % 4) * 0.23, 0.2 + (index // 4) * 0.28))
            headshot = ((athlete.get("headshot") or {}).get("href") or "")
            players.append({
                "name": name,
                "image": headshot,
                "shirt": player.get("jersey") or "",
                "x": across,
                "y": down,
                "country": "",
                "flag": "",
                "keeper": ((player.get("position") or {}).get("abbreviation") or "") == "G",
                "captain": False,
                "id": str(athlete.get("id") or ""),
            })
    if not players:
        return None
    _fill_faces(players)
    team_id = ""
    for side in chosen:
        club = side.get("team") or {}
        team_id = str(club.get("id") or "")
        if team_id:
            break
    facts = _roster_facts(league, team_id)
    captain = _plain(_captain_name(body))
    for player in players:
        fact = facts.get(player.pop("id")) or {}
        player["country"] = fact.get("country") or ""
        player["flag"] = fact.get("flag") or ""
        player["captain"] = bool(captain and _plain(player["name"]) == captain)
    shown = team.get("name") or team_name
    logo = ""
    for side in chosen:
        club = side.get("team") or {}
        marks = club.get("logos") or []
        logo = (marks[0].get("href") if marks else "") or ""
        if logo:
            break
    return {
        "text": (
            f"Last starting XI for {shown}. "
            f"The next match's lineup is not published, so these are the players who started "
            f"the last listed match, {_score_line(event)}\n\n"
            "Source: ESPN match summary, retrieved for this answer."
        ),
        "focus": {"team": shown, "event": event_id, "espn_league": league},
        "card": {"kind": "xi", "title": shown, "formation": "", "logo": logo, "players": players},
    }


_FACE_CACHE = {}


def _fill_faces(players):
    """Use the Transfermarkt portrait for each starter."""
    names = [player.get("name") or "" for player in players]
    if not names:
        return
    with ThreadPoolExecutor(max_workers=min(6, len(names))) as pool:
        photos = list(pool.map(_transfermarkt_face, names))
    for player, photo in zip(players, photos):
        player["image"] = photo or ""


def _name_tokens(name):
    text = _plain(name).replace("-", " ").replace("'", " ")
    return {part for part in text.split() if part}


def _transfermarkt_face(name):
    """The clear head portrait Transfermarkt publishes for this player."""
    key = _plain(name)
    if not key:
        return ""
    if key in _FACE_CACHE:
        return _FACE_CACHE[key]
    photo = ""
    for query in (name, name.replace("-", " ")):
        photo = _transfermarkt_search(name, query)
        if photo:
            break
    _FACE_CACHE[key] = photo
    return photo


def _transfermarkt_search(name, query):
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.transfermarkt.com/",
    }
    try:
        response = requests.get(
            "https://www.transfermarkt.com/schnellsuche/ergebnis/schnellsuche",
            params={"query": query},
            headers=headers,
            timeout=12,
        )
        response.raise_for_status()
        page = response.text
    except requests.RequestException:
        return ""
    wanted = _name_tokens(name)
    rows = re.findall(
        r'<img src="(https://img\.a\.transfermarkt\.technology/portrait/[^"]+)"[^>]*(?:title|alt)="([^"]+)"',
        page,
    )
    chosen = ""
    for src, listed in rows:
        if _name_tokens(listed) == wanted:
            chosen = src
            break
    if not chosen:
        return ""
    big = re.sub(r"/portrait/[^/]+/", "/portrait/big/", chosen)
    return big


def _wiki_faces(names):
    """One Wikipedia read for the starters who still need a picture."""
    wanted = []
    faces = {}
    for name in names:
        key = _plain(name)
        if not key:
            continue
        if key in _FACE_CACHE:
            faces[key] = _FACE_CACHE[key]
        elif name not in wanted:
            wanted.append(name)
    if not wanted:
        return faces
    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "titles": "|".join(wanted),
                "prop": "pageimages",
                "piprop": "thumbnail",
                "pithumbsize": 240,
                "format": "json",
                "redirects": 1,
            },
            headers={"User-Agent": "e-Chat/1.0 (local educational chatbot)"},
            timeout=12,
        )
        response.raise_for_status()
        body = response.json().get("query") or {}
    except (requests.RequestException, ValueError):
        return faces
    pages = {}
    for page in (body.get("pages") or {}).values():
        thumb = ((page.get("thumbnail") or {}).get("source") or "")
        if str(thumb).startswith("https://"):
            pages[_plain(page.get("title") or "")] = thumb
    aliases = {}
    for row in (body.get("normalized") or []) + (body.get("redirects") or []):
        aliases[_plain(row.get("from") or "")] = _plain(row.get("to") or "")
    for name in wanted:
        key = _plain(name)
        seen = set()
        while key in aliases and key not in seen:
            seen.add(key)
            key = aliases[key]
        photo = pages.get(key) or pages.get(_plain(name)) or ""
        _FACE_CACHE[_plain(name)] = photo
        faces[_plain(name)] = photo
    return faces


def _sportsdb_face(name):
    """A published cutout, or None when TheSportsDB is refusing the lookup."""
    if not name:
        return ""
    for attempt in (name, _plain(name)):
        try:
            response = requests.get(
                f"{_API}/searchplayers.php",
                params={"p": attempt},
                headers=_HEADERS,
                timeout=8,
            )
        except requests.RequestException:
            return ""
        if response.status_code == 429:
            return None
        if not response.ok:
            return ""
        try:
            players = (response.json() or {}).get("player") or []
        except ValueError:
            return None
        wanted = _plain(name)
        chosen = next((player for player in players if _plain(player.get("strPlayer") or "") == wanted), None)
        if not chosen and players and len(wanted.split()) >= 2:
            chosen = next((player for player in players if wanted in _plain(player.get("strPlayer") or "")), None)
        if not chosen:
            continue
        for key in ("strCutout", "strThumb", "strRender"):
            href = chosen.get(key) or ""
            if str(href).startswith("https://"):
                _FACE_CACHE[wanted] = href
                return href
        return ""
    return ""


def _fotmob_photo(name):
    """The player's picture when FotMob has that exact name."""
    from urllib.parse import quote
    payload = _fotmob_json("/api/data/search/suggest?term=" + quote(name)) or []
    wanted = _plain(name)
    for block in payload if isinstance(payload, list) else []:
        for item in block.get("suggestions") or []:
            if item.get("type") == "player" and _plain(item.get("name") or "") == wanted and item.get("id"):
                return f"https://images.fotmob.com/image_resources/playerimages/{item['id']}.png"
    return ""


def _fotmob_team(name):
    from urllib.parse import quote
    plain = _plain(name)
    if plain in {"congo dr", "dr congo", "drc"}:
        name = "DR Congo"
    else:
        name = _ALIASES.get(plain, name)
    payload = _fotmob_json("/api/data/search/suggest?term=" + quote(name)) or []
    teams = []
    for block in payload if isinstance(payload, list) else []:
        for item in block.get("suggestions") or []:
            if item.get("type") == "team":
                teams.append(item)
    if not teams:
        return None
    wanted = name.casefold()
    senior = [
        item for item in teams
        if not re.search(r"\b(u-?\d+|women|w)\b", item.get("name") or "", re.IGNORECASE)
    ] or teams
    exact = [item for item in senior if (item.get("name") or "").casefold() == wanted]
    chosen = (exact or senior)[0]
    team_id = str(chosen.get("id") or "")
    if not team_id:
        return None
    return team_id, chosen.get("name") or name


def _continue_headline(text, conversation):
    """Keep a best-matches question when the next line only moves the day."""
    if re.search(r"\b(top|best|biggest|popular)\b", text or "", re.IGNORECASE) and re.search(r"\bmatch", text or "", re.IGNORECASE):
        return text
    if re.search(r"\b(match|matches|fixture|fixtures|scheduled)\b", text or "", re.IGNORECASE):
        return text
    if not re.search(r"\b(tomorrow|today|tonight|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", text or "", re.IGNORECASE):
        return text
    if re.search(r"\b(score|result|standing|weather|table)\b", text or "", re.IGNORECASE):
        return text
    current = re.sub(r"\s+", " ", (text or "").lower()).strip(" ?!.")
    for item in reversed(conversation or []):
        content = str(item.get("content") or "")
        norm = re.sub(r"\s+", " ", content.lower()).strip(" ?!.")
        if not norm or norm == current:
            continue
        role = item.get("role") or ""
        if role in {"", "assistant"} and (
            "popular teams playing" in norm or "next popular fixtures" in norm
            or "no popular club is listed" in norm or "nothing is listed on" in norm
            or "matches listed for" in norm or "best matches for" in norm
        ):
            return f"best matches {_day_word(text)}"
        if role in {"", "user"} and re.search(r"\b(top|best|biggest|popular)\b", content, re.IGNORECASE) and re.search(r"\bmatch", content, re.IGNORECASE):
            return f"best matches {_day_word(text)}"
        if content.strip():
            break
    return text


def _bind(text, focus, conversation):
    person = focus.get("person") or _person_from_chat(conversation)
    if person and re.search(r"\b(he|him|his)\b", text, re.IGNORECASE):
        text = re.sub(r"\b(he|him|his)\b", person, text, count=1, flags=re.IGNORECASE)
        focus["person"] = person
    team = focus.get("team")
    if team and re.search(r"\b(they|their)\b", text, re.IGNORECASE):
        text = re.sub(r"\b(they|their)\b", team, text, count=1, flags=re.IGNORECASE)
    return text


def _person_from_chat(conversation):
    for item in reversed(conversation or []):
        content = str(item.get("content") or "")
        match = re.search(r"([A-Z][a-zA-Z'’-]+(?: [A-Z][a-zA-Z'’-]+){1,3}) is listed", content)
        if match:
            return match.group(1)
    return ""


def _concept(text):
    lowered = text.lower()
    for pattern, answer in _CONCEPTS:
        if re.search(pattern, lowered):
            return {"text": answer + "\n\nThis explains the rule or the idea. It is not a live result."}
    if re.search(r"which sports are included in the olympic", lowered):
        page = _wiki("Olympic sports", text)
        return page or {"text": "The Olympic programme changes by edition. I could not load the current list, so I won't invent one."}
    return None


def _looks_sports(text):
    return bool(re.search(
        r"\b(football|soccer|rugby|basketball|tennis|boxing|cricket|olympic|afcon|"
        r"world cup|premier league|champions league|nba|ufc|wimbledon|formula|"
        r"fixture|fixtures|offside|goalkeeper|midfielder|ballon|standings|"
        r"match|matches|injured|transfer|referee|var|formation)\b",
        text,
        re.IGNORECASE,
    )) or bool(re.search(r"\b(who is|which club|plays for|next match|what time)\b", text, re.IGNORECASE))


def _playing_answer(text, focus):
    """Yes or no for a named team today or tomorrow, with the kickoff when one is listed."""
    when = "tomorrow" if re.search(r"\btomorrow\b", text, re.IGNORECASE) else ""
    if not when and re.search(r"\btoday\b", text, re.IGNORECASE):
        when = "today"
    named = re.search(r"\b(?:is|are|does|do|will|did)\s+(.+?)\s+play(?:ing)?\b", text, re.IGNORECASE)
    if named and when:
        team_name = _subject(named.group(1)) or named.group(1).strip(" ?.")
    elif named and re.search(r"\bwill\b", text, re.IGNORECASE):
        return _when_answer(named.group(1))
    elif when and re.search(r"\b(?:the match|the game|match tomorrow|game tomorrow|match today|game today)\b", text, re.IGNORECASE):
        team_name = (focus or {}).get("team") or ""
        if not team_name:
            return {"text": "Which team do you mean? I won't guess tomorrow's match."}
    else:
        return None
    found = _next_fixture(team_name)
    player = None
    if not found:
        player = _espn_player(team_name)
        if player:
            found = _next_fixture(player[1])
    if not found:
        return {"text": f"I couldn't find {team_name} on the free football schedule, so I won't say whether they play {when}."}
    event, team = found
    target = datetime.now(_KAMPALA).date()
    if when == "tomorrow":
        target = target + timedelta(days=1)
    news = _matching_news(event, team)
    if event.get("date") == target.isoformat():
        answer = _event_line(event)
        if player:
            answer = f"Yes. {player[0]} is listed with {team['name']}. {answer} That is the club fixture. I don't have a confirmed lineup, so I won't say that player starts."
        elif named:
            answer = f"Yes. {answer}"
    else:
        clock = f" at {event['time']}" if event.get("time") else ""
        local = f" ({event['local']})" if event.get("local") else ""
        league = f", {event['league']}" if event.get("league") else ""
        venue = f", {event['venue']}" if event.get("venue") else ""
        who = f"{player[0]}'s club, {team['name']}," if player else team["name"]
        answer = (
            f"No. {who} is not listed to play {when} ({target.isoformat()}, Africa/Kampala). "
            f"Their next match is {event['title']} on {event['date']}{clock}{local}{league}{venue}."
        )
    if news:
        answer += f"\n\nLatest related report ({news['published'][:10]}): {news['headline']} [ESPN]({news['url']})"
    return {"text": f"{answer}\n\n{_fixture_source(event)}", "focus": {"team": team["name"]}}


_AFCON_PAGE = "https://dailysports.net/tournaments/international-africa-cup-of-nations/"
_AFCON_FEED = _AFCON_PAGE + "results-by-ajax/?seasonSlug=2026-2027-5"
_MONTHS = {name: number for number, name in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1
)}


def _live_board(text):
    """AFCON fixtures from the free ESPN scoreboard. Sportmonks is not used."""
    today = datetime.now(_KAMPALA).date()
    if re.search(r"\btomorrow\b", text, re.IGNORECASE):
        day = today + timedelta(days=1)
        label = "tomorrow"
    else:
        day = today
        label = "today"
    events = _espn_afcon(day)
    if re.search(r"\blive\b", text, re.IGNORECASE) and not re.search(r"\bmatches\b", text, re.IGNORECASE):
        events = [item for item in events if item.get("live")]
    if not events:
        return {
            "text": (
                f"No Africa Cup of Nations qualifying match is listed for {label} "
                f"({day.isoformat()}, Africa/Kampala).\n\n"
                "Source: [ESPN soccer](https://www.espn.com/soccer/), retrieved for this answer."
            )
        }
    lines = _as_list([_board_line(item) for item in events[:12]])
    return {
        "text": (
            f"Africa Cup of Nations qualifying matches for {label} ({day.isoformat()}):\n"
            + "\n".join(lines)
            + "\n\nSource: [ESPN soccer](https://www.espn.com/soccer/), retrieved for this answer."
        ),
        "card": _match_card(f"AFCON qualifying, {label}", events[:12]),
    }


def _espn_afcon(day):
    return _espn_scoreboard("caf.nations_qual", day)


def _espn_scoreboard(slug, day=None):
    params = {"dates": day.strftime("%Y%m%d")} if day else {}
    try:
        response = requests.get(
            f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard",
            params=params,
            headers=_HEADERS,
            timeout=12,
        )
        response.raise_for_status()
        raw_events = response.json().get("events") or []
    except (requests.RequestException, ValueError):
        return []
    listed = []
    for raw in raw_events:
        competition = (raw.get("competitions") or [{}])[0]
        home = next((side for side in competition.get("competitors") or [] if side.get("homeAway") == "home"), {})
        away = next((side for side in competition.get("competitors") or [] if side.get("homeAway") == "away"), {})
        home_name = (home.get("team") or {}).get("displayName") or ""
        away_name = (away.get("team") or {}).get("displayName") or ""
        stamp = (raw.get("date") or "")[:16]
        try:
            kick = datetime.strptime(stamp, "%Y-%m-%dT%H:%M").replace(tzinfo=ZoneInfo("UTC")).astimezone(_KAMPALA)
            date = kick.strftime("%Y-%m-%d")
            clock = kick.strftime("%H:%M")
        except ValueError:
            date, clock = stamp[:10], ""
        status = ((competition.get("status") or {}).get("type") or {}).get("name") or ""
        home_score = home.get("score") if not isinstance(home.get("score"), dict) else (home.get("score") or {}).get("displayValue")
        away_score = away.get("score") if not isinstance(away.get("score"), dict) else (away.get("score") or {}).get("displayValue")
        listed.append({
            "title": f"{home_name} vs {away_name}".strip(),
            "date": date,
            "time": clock,
            "home_score": home_score,
            "away_score": away_score,
            "score": f"{home_score}–{away_score}" if home_score not in (None, "") and away_score not in (None, "") else "",
            "home_logo": (home.get("team") or {}).get("logo") or "",
            "away_logo": (away.get("team") or {}).get("logo") or "",
            "finished": status == "STATUS_FULL_TIME",
            "live": status not in {"", "STATUS_SCHEDULED", "STATUS_FULL_TIME", "STATUS_POSTPONED", "STATUS_CANCELED"},
            "venue": (competition.get("venue") or {}).get("fullName") or "",
            "id": raw.get("id") or "",
            "espn_league": slug,
        })
    return listed


_COMPETITIONS = (
    (r"premier league|\bepl\b", "eng.1", "English Premier League", "https://www.espn.com/soccer/league/_/name/eng.1"),
    (r"afcon|africa cup|african cup|\bcaf\b|in africa", "caf.nations_qual", "Africa Cup of Nations qualifying", "https://www.espn.com/soccer/league/_/name/caf.nations_qual"),
    (r"champions league", "uefa.champions", "UEFA Champions League", "https://www.espn.com/soccer/league/_/name/uefa.champions"),
    (r"europa league", "uefa.europa", "UEFA Europa League", "https://www.espn.com/soccer/league/_/name/uefa.europa"),
    (r"bundesliga", "ger.1", "Bundesliga", "https://www.espn.com/soccer/league/_/name/ger.1"),
    (r"la liga", "esp.1", "La Liga", "https://www.espn.com/soccer/league/_/name/esp.1"),
    (r"serie a", "ita.1", "Serie A", "https://www.espn.com/soccer/league/_/name/ita.1"),
    (r"ligue 1", "fra.1", "Ligue 1", "https://www.espn.com/soccer/league/_/name/fra.1"),
    (r"nations league", "uefa.nations", "UEFA Nations League", "https://www.espn.com/soccer/league/_/name/uefa.nations"),
)
_NOTABLE = (
    "france", "italy", "belgium", "turkey", "spain", "germany", "england", "portugal",
    "netherlands", "brazil", "argentina", "congo dr", "ivory coast", "senegal",
    "cameroon", "ghana", "nigeria", "morocco", "egypt", "algeria",
)


def _competition_board(text):
    """List a competition's matches, or the headline games when the user asks for the top."""
    if not re.search(r"\b(match|matches|fixture|fixtures|score|scores)\b", text, re.IGNORECASE):
        return None
    found = None
    for pattern, slug, label, source in _COMPETITIONS:
        if re.search(pattern, text, re.IGNORECASE):
            found = (slug, label, source)
            break
    headline = bool(re.search(r"\b(top|best|biggest)\b", text, re.IGNORECASE))
    if found:
        slug, label, source = found
        if re.search(r"\b(afcon|africa cup)\b", text, re.IGNORECASE) and re.search(r"\bnext\b", text, re.IGNORECASE):
            for cup_slug, cup_label in (
                ("caf.nations", "Africa Cup of Nations"),
                ("caf.nations_qual", "Africa Cup of Nations qualifying"),
            ):
                upcoming = _soonest_matchday(cup_slug)
                if not upcoming:
                    continue
                lines = _as_list([_board_line(item) for item in upcoming[:8]])
                extra = f"\n{len(upcoming) - 8} more matches are on that day." if len(upcoming) > 8 else ""
                heading = f"Next {cup_label} matches"
                return {
                    "text": heading + ":\n" + "\n".join(lines) + extra + "\n\nSource: [ESPN soccer](https://www.espn.com/soccer/), retrieved for this answer.",
                    "card": _match_card(heading, upcoming[:8]),
                }
            return {
                "text": (
                    "No upcoming Africa Cup of Nations match is on the scoreboard I can read. "
                    "I won't present an older result as the next match."
                )
            }
        return _league_board(text, slug, label, source, headline=headline)
    if not headline:
        return None
    today = datetime.now(_KAMPALA).date()
    day = _calendar_day(text, today)
    chosen, popular = _popular_fixtures(day)
    if not chosen:
        return {
            "text": (
                f"Nothing is listed on {day.isoformat()} (Africa/Kampala) in the leagues and cups I check: "
                "the Premier League, La Liga, the Bundesliga, Serie A, Ligue 1, the European cups, and the EFL Cup."
            )
        }
    lines = _as_list([_board_line(item) for item in chosen])
    if popular:
        heading = f"Best matches for {day.isoformat()} (Africa/Kampala)"
    else:
        heading = f"Matches listed for {day.isoformat()} (Africa/Kampala)"
    return {
        "text": (
            f"{heading}:\n"
            + "\n".join(lines)
            + "\n\nSource: [ESPN soccer](https://www.espn.com/soccer/), retrieved for this answer."
        ),
        "card": _match_card(heading, chosen),
    }


_POPULAR_LEAGUES = (
    ("uefa.champions", "UEFA Champions League", 300),
    ("eng.1", "English Premier League", 220),
    ("esp.1", "La Liga", 220),
    ("ger.1", "Bundesliga", 220),
    ("ita.1", "Serie A", 210),
    ("fra.1", "Ligue 1", 200),
    ("uefa.europa", "UEFA Europa League", 160),
    ("uefa.nations", "UEFA Nations League", 150),
    ("caf.nations_qual", "Africa Cup of Nations qualifying", 140),
    ("eng.league_cup", "EFL Cup", 180),
    ("uefa.europa.conf", "UEFA Conference League", 120),
    ("eng.2", "EFL Championship", 90),
    ("sco.1", "Scottish Premiership", 70),
    ("ned.1", "Eredivisie", 70),
    ("por.1", "Primeira Liga", 70),
    ("bel.1", "Belgian Pro League", 60),
    ("tur.1", "Süper Lig", 60),
    ("usa.1", "MLS", 60),
)


def _scheduled_matches(day):
    """More than the headline tie: the leagues above, then the rest of that day's list."""
    found, _popular = _popular_fixtures(day, limit=None)
    seen = {_plain(item.get("title") or "") for item in found}
    extra = []
    for raw in (_get("eventsday.php", {"d": day.isoformat(), "s": "Soccer"}).get("events") or []):
        event = _event(raw)
        key = _plain(event.get("title") or "")
        if not key or key in seen:
            continue
        seen.add(key)
        extra.append({
            "title": event["title"],
            "date": event["date"],
            "time": (event.get("local") or "")[:5],
            "league": event.get("league") or "",
            "venue": event.get("venue") or "",
            "home_score": event.get("home"),
            "away_score": event.get("away"),
            "finished": (event.get("status") or "").upper() in {"FT", "AET", "PEN"},
            "weight": 1,
            "popular": False,
        })
    return (found + extra)[:24]


def _popular_fixtures(day, limit=8):
    """Major-league and highly ranked fixtures on one date, strongest first."""
    ranks = _country_ranks()
    found = []
    for slug, label, base in _POPULAR_LEAGUES:
        for item in _espn_scoreboard(slug, day):
            item = dict(item)
            item["league"] = label
            if item.get("date") != day.isoformat():
                continue
            item["weight"] = base + _side_weight(item.get("title") or "", ranks)
            item["popular"] = _side_weight(item.get("title") or "", {}) >= 80
            found.append(item)
    found.sort(key=lambda item: (item["popular"], item["weight"]), reverse=True)
    popular = [item for item in found if item["popular"]]
    if limit is None:
        return found, bool(popular)
    if popular:
        return popular[:limit], True
    return found[:limit], False


_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_FOTMOB_LEAGUES = {
    ("ENG", "Premier League"),
    ("ESP", "LaLiga"),
    ("GER", "Bundesliga"),
    ("FRA", "Ligue 1"),
    ("ITA", "Serie A"),
    ("INT", "Champions League"),
    ("INT", "Europa League"),
}
_FOTMOB_SALT = "78857cb2c2a2f49ae6a2fdb7e4046c4099caa8e06da4950a30da923a85ac247e"
_FOTMOB_FOOT = "nnarbfotmob"
_FOTMOB_FOO = "production:209cc7cf6914ff1861d761c688b4e41373288c51"
_FOTMOB_BUILD = "1796135052330"


def _day_word(text):
    for name in _WEEKDAYS:
        if re.search(rf"\b{name}\b", text or "", re.IGNORECASE):
            return name
    if re.search(r"\btomorrow\b", text or "", re.IGNORECASE):
        return "tomorrow"
    return "today"


def _calendar_day(text, today):
    for index, name in enumerate(_WEEKDAYS):
        if re.search(rf"\b{name}\b", text or "", re.IGNORECASE):
            return today + timedelta(days=(index - today.weekday()) % 7)
    if _asked_day(text, today)[1] == "tomorrow":
        return today + timedelta(days=1)
    return today


def _fotmob_sign(url):
    body = {"url": url, "code": int(time.time() * 1000), "foo": _FOTMOB_FOO, "buildTime": _FOTMOB_BUILD}
    raw = json_dumps(body)
    signature = hashlib.md5((raw + _FOTMOB_SALT).encode()).hexdigest().upper()
    packed = json_dumps({"body": body, "signature": signature})
    return base64.b64encode(packed.encode()).decode()


def json_dumps(value):
    import json
    return json.dumps(value, separators=(",", ":"))


def _fotmob_json(path):
    try:
        response = requests.get(
            "https://www.fotmob.com" + path,
            headers={
                **_HEADERS,
                "Referer": "https://www.fotmob.com/",
                "fotmob-client": hashlib.md5((datetime.now(ZoneInfo("UTC")).strftime("%Y%m%d") + _FOTMOB_FOOT).encode()).hexdigest().upper(),
                "x-mas": _fotmob_sign(path),
            },
            timeout=12,
        )
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError):
        return None


def _fotmob_popular(day):
    """Popular clubs from FotMob for one calendar date, and nothing from another date."""
    path = f"/api/data/matches?date={day.strftime('%Y%m%d')}"
    try:
        response = requests.get(
            "https://www.fotmob.com" + path,
            headers={
                **_HEADERS,
                "Referer": "https://www.fotmob.com/",
                "fotmob-client": hashlib.md5((datetime.now(ZoneInfo("UTC")).strftime("%Y%m%d") + _FOTMOB_FOOT).encode()).hexdigest().upper(),
                "x-mas": _fotmob_sign(path),
            },
            timeout=12,
        )
        response.raise_for_status()
        leagues = response.json().get("leagues") or []
    except (requests.RequestException, ValueError):
        return None
    found = []
    for league in leagues:
        if ((league.get("ccode") or ""), (league.get("name") or "")) not in _FOTMOB_LEAGUES:
            continue
        for match in league.get("matches") or []:
            status = match.get("status") or {}
            if status.get("cancelled"):
                continue
            stamp = status.get("utcTime") or ""
            try:
                kick = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=ZoneInfo("UTC")).astimezone(_KAMPALA)
            except ValueError:
                try:
                    kick = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=ZoneInfo("UTC")).astimezone(_KAMPALA)
                except ValueError:
                    continue
            if kick.date() != day:
                continue
            home = (match.get("home") or {}).get("name") or ""
            away = (match.get("away") or {}).get("name") or ""
            title = f"{home} vs {away}".strip()
            found.append({
                "title": title,
                "date": kick.strftime("%Y-%m-%d"),
                "time": kick.strftime("%H:%M"),
                "league": league.get("name") or "",
                "venue": "",
                "home_score": (match.get("home") or {}).get("score"),
                "away_score": (match.get("away") or {}).get("score"),
                "score": "",
                "finished": bool(status.get("finished")),
                "live": bool(status.get("started")) and not status.get("finished"),
                "popular": _side_weight(title, {}) >= 80,
            })
    popular = [item for item in found if item["popular"]]
    return (popular or found[:8]), bool(popular)


def _side_weight(title, ranks):
    lowered = "".join(ch for ch in unicodedata.normalize("NFKD", title) if not unicodedata.combining(ch)).lower()
    weight = 0
    if any(re.search(rf"\b{re.escape(club)}\b", lowered) for club in _MAJOR_CLUBS):
        weight += 80
    best = None
    for country, rank in ranks.items():
        if re.search(rf"\b{re.escape(country)}\b", lowered) and (best is None or rank < best):
            best = rank
    if best is not None and best <= 30:
        weight += 120 - best
    return weight


def _headline_events(events):
    ranked = sorted(events, key=_notable_score, reverse=True)
    chosen = [item for item in ranked if _notable_score(item)]
    return (chosen or ranked)[:6]


def _notable_score(event):
    title = (event.get("title") or "").lower()
    return sum(1 for name in _NOTABLE if name in title)


def _asked_day(text, today):
    """Now and today stay on today's date. Tomorrow and 'will be' stay on the next day."""
    later = re.search(r"\btomorrow\b|\bwill be\b|\bgoing to\b", text or "", re.IGNORECASE)
    current = re.search(r"\b(?:now|today|tonight|currently)\b", text or "", re.IGNORECASE)
    if later and not current:
        return today + timedelta(days=1), "tomorrow"
    if current:
        return today, "today"
    return None, "the latest matchweek"


def _league_board(text, slug, label, source, headline=False):
    today = datetime.now(_KAMPALA).date()
    asked, when = _asked_day(text, today)
    events = _espn_scoreboard(slug, asked) if asked else []
    if re.search(r"\bnext\b", text or "", re.IGNORECASE) and not asked:
        future = [
            item for item in _espn_scoreboard(slug)
            if (item.get("date") or "") >= today.isoformat() and not item.get("finished")
        ]
        asked_day = None
        for offset in (1, 2, 3, 7, 14, 21, 30, 45):
            if future:
                break
            day = today + timedelta(days=offset)
            future = [item for item in _espn_scoreboard(slug, day) if not item.get("finished")]
            if future:
                asked_day = day
        if not future:
            return {
                "text": (
                    f"No upcoming {label} match is on the scoreboard I can read. "
                    "I won't present an older result as the next match."
                )
            }
        events = future[:6]
        when = asked_day.isoformat() if asked_day else (events[0].get("date") or "the next listed day")
        lines = _as_list([_board_line(item) for item in events])
        heading = f"Next {label} match"
        return {
            "text": heading + ":\n" + "\n".join(lines) + "\n\nSource: [ESPN soccer](https://www.espn.com/soccer/), retrieved for this answer.",
            "card": _match_card(heading, events),
        }
    if not asked:
        upcoming = _espn_scoreboard(slug, today + timedelta(days=1))
        if upcoming:
            events = upcoming
            asked = today + timedelta(days=1)
            when = "tomorrow"
        else:
            events = _espn_scoreboard(slug)
    if headline:
        events = _headline_events(events)
    else:
        events = events[:12]
    if asked and not events:
        latest = _espn_scoreboard(slug)
        note = f"No {label} match is listed for {when} ({asked.isoformat()}, Africa/Kampala)."
        if not latest:
            return {"text": note + "\n\nSource: [ESPN soccer](https://www.espn.com/soccer/), retrieved for this answer."}
        lines = [_board_line(item) for item in latest[:8]]
        return {
            "text": (
                note
                + " The latest matchweek on the scoreboard was:\n"
                + "\n".join(lines)
                + "\n\nSource: [ESPN soccer](https://www.espn.com/soccer/), retrieved for this answer."
            )
        }
    if not events:
        return {"text": f"The {label} scoreboard returned no matches.\n\nSource: [ESPN soccer](https://www.espn.com/soccer/), retrieved for this answer."}
    lines = _as_list([_board_line(item) for item in events[:10]])
    heading = f"{label} matches for {when}" if asked else f"{label}, latest scoreboard"
    return {
        "text": heading + ":\n" + "\n".join(lines) + "\n\nSource: [ESPN soccer](https://www.espn.com/soccer/), retrieved for this answer.",
        "card": _match_card(heading, events[:10]),
    }


def _portrait(src, alt, caption):
    src = str(src or "").strip()
    if not src.startswith("http"):
        return None
    return {"src": src, "alt": alt or "", "caption": caption or ""}


def _team_logo(item):
    if not item or not item.get("league") or not item.get("id"):
        return ""
    try:
        page = requests.get(
            f"https://site.api.espn.com/apis/site/v2/sports/soccer/{item['league']}/teams/{item['id']}",
            headers=_HEADERS,
            timeout=12,
        )
        page.raise_for_status()
        logos = ((page.json().get("team") or {}).get("logos") or [])
        return logos[0].get("href") if logos else ""
    except (requests.RequestException, ValueError, IndexError):
        return ""


def _match_card(title, events):
    rows = []
    for item in events:
        home, away = _sides(item.get("title") or "")
        rows.append({
            "home": home,
            "away": away,
            "homeLogo": item.get("home_logo") or "",
            "awayLogo": item.get("away_logo") or "",
            "score": item.get("time") or "vs" if not item.get("finished") and not item.get("live") else (item.get("score") or item.get("time") or "vs"),
            "detail": " · ".join(part for part in (item.get("date"), item.get("venue")) if part),
        })
    return {"title": title, "matches": rows}


def _board_line(item):
    home, away = _sides(item.get("title") or "")
    names = f"{_hi(home)}{_crest(home, item.get('home_logo'))} vs{_crest(away, item.get('away_logo'))} {_hi(away)}" if away and away != "the opponent" else _hi(home)
    if item.get("finished") and item.get("home_score") not in (None, ""):
        return _result_phrase(item)[:-1] + (f" at {_hi(item['time'])} Africa/Kampala." if item.get("time") else ".")
    if item.get("live") and item.get("score"):
        return f"{names} is live at {_hi(item['score'])}."
    clock = f" at {_hi(item['time'])} Africa/Kampala" if item.get("time") else ""
    league = f", {_hi(item['league'])}" if item.get("league") else ""
    venue = f", {_hi(item['venue'])}" if item.get("venue") else ""
    return f"{names} is scheduled for {item.get('date')}{clock}{league}{venue}."


def _sportmonks_live():
    token = os.environ.get("SPORTMONKS_TOKEN") or os.environ.get("SPORTMONKS_API_TOKEN")
    if not token:
        return []
    try:
        response = requests.get(
            "https://api.sportmonks.com/v3/football/livescores/inplay",
            params={"api_token": token, "include": "participants;scores;state"},
            headers=_HEADERS,
            timeout=12,
        )
        if response.status_code in {401, 403, 429}:
            return []
        response.raise_for_status()
        payload = response.json().get("data") or []
    except (requests.RequestException, ValueError):
        return []
    matches = []
    for item in payload:
        participants = item.get("participants") or []
        home = next((side.get("name") for side in participants if (side.get("meta") or {}).get("location") == "home"), "")
        away = next((side.get("name") for side in participants if (side.get("meta") or {}).get("location") == "away"), "")
        title = f"{home} vs {away}".strip(" vs") or item.get("name") or "Match"
        goals = []
        for score in item.get("scores") or []:
            if score.get("description") in {"CURRENT", "2ND_HALF", None}:
                value = (score.get("score") or {}).get("goals")
                if value is not None:
                    goals.append(str(value))
        state = ((item.get("state") or {}).get("state") or (item.get("state") or {}).get("name") or "in play")
        matches.append({"title": title, "score": "–".join(goals[:2]) or "no score published", "state": state})
    return matches


def _afcon_matches():
    try:
        response = requests.get(
            _AFCON_FEED,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
                "X-Requested-With": "XMLHttpRequest",
            },
            timeout=12,
        )
        response.raise_for_status()
        html = (response.json() or {}).get("content") or ""
    except (requests.RequestException, ValueError):
        return []
    matches = []
    for block in html.split("match-item__wrapper")[1:]:
        clock = re.search(r"match-item__time[\s\S]*?>([^<]+)", block)
        teams = re.findall(r'team-name__item text-overflow">([^<]+)', block)
        numbers = re.findall(r">\s*(\d+)\s*<", re.search(r"match-item__scores[\s\S]{0,500}", block).group(0) if re.search(r"match-item__scores", block) else "")
        when = _afcon_when(clock.group(1) if clock else "")
        if len(teams) < 2:
            continue
        matches.append({
            "title": f"{teams[0]} vs {teams[1]}",
            "score": f"{numbers[0]}–{numbers[1]}" if len(numbers) >= 2 else "",
            "when": when[0],
            "day": when[1],
        })
    return matches


def _afcon_when(text):
    found = re.search(r"(\d{1,2})\s+([A-Za-z]{3})\s+(\d{4}),\s*(\d{2}:\d{2})", text or "")
    if not found:
        return text.strip(), None
    day, month, year, clock = found.groups()
    month_number = _MONTHS.get(month.lower())
    if not month_number:
        return text.strip(), None
    try:
        date = datetime(int(year), month_number, int(day)).date()
    except ValueError:
        return text.strip(), None
    return f"{date.isoformat()} at {clock}", date


def _asked_afcon(text):
    return bool(re.search(r"\b(afcon|africa cup|african cup|\bcaf\b)\b", text or "", re.IGNORECASE))


def _afcon_comp(name):
    """True for the Africa Cup of Nations, never for a friendly."""
    text = _plain(name)
    if "friendly" in text or "friendlies" in text:
        return False
    return bool(re.search(r"\b(afcon|africa cup|african cup|caf)\b", text))


def _livescore_answer(text):
    """Quote the score and clock printed on LiveScore. Do not fill in a missing one."""
    names = _live_names(text)
    afcon = _asked_afcon(text)
    events = _livescore_events("https://prod-public-api.livescore.com/v1/api/app/live/soccer/0?locale=en")
    if afcon:
        events = [event for event in events if _afcon_comp(event.get("comp"))]
    if names:
        named = [event for event in events if _names_in(names, event)]
        events = named
        if not events and not afcon:
            events = _pick_team_fixture(_team_events(names))
        elif not events and afcon:
            events = [
                event for event in _pick_team_fixture(_team_events(names))
                if _afcon_comp(event.get("comp"))
            ]
    if not events:
        if names:
            found = _team_on_day(names[0], datetime.now(_KAMPALA).date())
            if found:
                event, team = found
                report = _match_report(event) or {}
                story = _score_story(event, report, report.get("goals") or [])
                source = "\n\nSource: [ESPN soccer](https://www.espn.com/soccer/), retrieved for this answer."
                if story:
                    return {
                        "text": story + source,
                        "focus": {"team": team.get("name") or names[0], "event": event.get("id") or "", "espn_league": event.get("espn_league") or ""},
                    }
                return {
                    "text": f"{_event_line(event)} It has not kicked off, so there is no live score yet.{source}",
                    "focus": {"team": team.get("name") or names[0]},
                }
        if re.search(r"\b(afcon|africa cup|african cup|\bcaf\b)\b", text, re.IGNORECASE):
            who = "AFCON"
        else:
            who = " and ".join(names) if names else "right now"
        return {
            "text": (
                f"LiveScore has no football score printed for {who}. I won't invent one.\n\n"
                "Source: [LiveScore](https://www.livescore.com/en/), retrieved for this answer."
            )
        }
    lines = [_livescore_line(event) for event in events[:12]]
    if len(events) == 1 and (events[0].get("time") or "").upper() in {"FT", "AET", "PEN"}:
        lines = [lines[0] + " The match is over, so that is the final score."]
    if len(lines) > 1:
        lines = [f"- {line}" for line in lines]
    result = {
        "text": "\n".join(lines) + "\n\nSource: [LiveScore](https://www.livescore.com/en/), retrieved for this answer."
    }
    if len(events) == 1:
        event = events[0]
        result["focus"] = {
            "kind": "sport",
            "team": names[0] if len(names) == 1 else event["home"],
            "home": event["home"],
            "away": event["away"],
            "eid": event.get("eid") or "",
        }
    return result


def _team_events(names):
    """Recent and upcoming LiveScore rows for these sides, including yesterday's final."""
    today = datetime.now(_KAMPALA).date()
    found = []
    seen = set()
    for offset in range(-2, 4):
        day = (today + timedelta(days=offset)).strftime("%Y%m%d")
        for event in _livescore_events(
            f"https://prod-public-api.livescore.com/v1/api/app/date/soccer/{day}/0?locale=en&MD=1"
        ):
            if not _names_in(names, event) or not event.get("eid") or event["eid"] in seen:
                continue
            seen.add(event["eid"])
            found.append(event)
    return found


def _pick_team_fixture(events):
    """Prefer a match in progress, then the latest final, then the next kickoff."""
    if not events:
        return []
    def clock(event):
        return (event.get("time") or "").upper()
    playing = [event for event in events if clock(event) not in {"", "NS", "FT", "AET", "PEN", "ABD", "POST", "CANC"}]
    if playing:
        return playing[:1]
    finished = [event for event in events if clock(event) in {"FT", "AET", "PEN"}]
    if finished:
        return [max(finished, key=lambda event: event.get("kickoff") or "")]
    waiting = [event for event in events if clock(event) == "NS"]
    return waiting[:1] or events[:1]
    if re.search(r"\bvs\.?\b|\bversus\b|\band\b", text, re.IGNORECASE):
        parts = re.split(r"\s+\bvs\.?\b\s+|\s+\bversus\b\s+|\s+\band\b\s+", text, maxsplit=1, flags=re.IGNORECASE)
        names = [_subject(part) for part in parts]
        return [name for name in names if name and _plain(name) not in {"now", "current"}]
    name = re.sub(r"\b(now|current|currently|afcon|caf)\b", " ", _subject(text), flags=re.IGNORECASE)
    name = re.sub(r"\s+", " ", name).strip()
    if not name or _plain(name) in {"now", "current"}:
        return []
    return [name]


def _live_names(text):
    if re.search(r"\bvs\.?\b|\bversus\b|\band\b", text, re.IGNORECASE):
        parts = re.split(r"\s+\bvs\.?\b\s+|\s+\bversus\b\s+|\s+\band\b\s+", text, maxsplit=1, flags=re.IGNORECASE)
        names = [_subject(part) for part in parts]
        return [name for name in names if name and _plain(name) not in {"now", "current"}]
    name = re.sub(r"\b(now|current|currently|afcon|caf|today|yesterday)\b", " ", _subject(text), flags=re.IGNORECASE)
    name = re.sub(r"\s+", " ", name).strip()
    if not name or _plain(name) in {"now", "current"}:
        return []
    return [name]


def _names_in(names, event):
    title = _plain(f"{event.get('home')} {event.get('away')}")
    words = set(title.split())
    for name in names:
        asked = _plain(_ALIASES.get(_plain(name), name))
        forms = {asked}
        if asked == "dr congo":
            forms.add("congo dr")
        if asked == "congo" and ("dr" in words or "democratic" in words):
            return False
        if not any(form and set(form.split()) <= words for form in forms):
            return False
    return True


def _livescore_kickoff(stamp):
    try:
        kick = datetime.strptime(str(stamp)[:14], "%Y%m%d%H%M%S").replace(tzinfo=ZoneInfo("UTC")).astimezone(_KAMPALA)
    except (TypeError, ValueError):
        return ""
    return kick.strftime("%Y-%m-%d at %H:%M Africa/Kampala")


def _livescore_events(url):
    try:
        response = requests.get(
            url,
            headers={**_HEADERS, "Origin": "https://www.livescore.com", "Referer": "https://www.livescore.com/en/"},
            timeout=15,
        )
        response.raise_for_status()
        stages = response.json().get("Stages") or []
    except (requests.RequestException, ValueError):
        return []
    listed = []
    for stage in stages:
        for event in stage.get("Events") or []:
            home = ((event.get("T1") or [{}])[0].get("Nm") or "").strip()
            away = ((event.get("T2") or [{}])[0].get("Nm") or "").strip()
            if not home or not away:
                continue
            listed.append({
                "home": home,
                "away": away,
                "home_score": event.get("Tr1"),
                "away_score": event.get("Tr2"),
                "time": str(event.get("Eps") or "").strip(),
                "kickoff": _livescore_kickoff(event.get("Esd")),
                "eid": str(event.get("Eid") or ""),
                "comp": stage.get("CompN") or stage.get("Cnm") or "",
            })
    return listed


def _scorer_answer(text, focus):
    """Name the players a published match report lists as scoring."""
    cleaned = re.sub(r"\b(scored|scorer|scorers|has|have|had)\b", " ", text, flags=re.IGNORECASE)
    names = _live_names(cleaned)
    focus = focus or {}
    if names and re.search(r"\b(last|today|tonight)\b", text, re.IGNORECASE):
        reported = _espn_scorers(names[0], text)
        if reported:
            return reported
    saved = None
    if focus.get("eid") and focus.get("home") and focus.get("away"):
        saved = {
            "eid": str(focus["eid"]),
            "home": focus["home"],
            "away": focus["away"],
            "time": "LIVE",
        }
    if not names and focus.get("team"):
        names = [focus["team"]]
    events = []
    if not saved:
        events = _livescore_events("https://prod-public-api.livescore.com/v1/api/app/live/soccer/0?locale=en")
        if names:
            events = [event for event in events if _names_in(names, event)]
    if not events and names:
        events = _pick_team_fixture(_team_events(names))
    if _asked_afcon(text):
        events = [event for event in events if _afcon_comp(event.get("comp"))]
    event = saved or ((events or [None])[0])
    source = "\n\nSource: [LiveScore](https://www.livescore.com/en/), retrieved for this answer."
    if not event or not event.get("eid"):
        who = " and ".join(names) if names else "that match"
        return {"text": f"LiveScore has no match listed for {who}, so I won't invent a scorer.{source}"}
    if (event.get("time") or "").upper() == "NS":
        return {"text": _livescore_line(event) + source, "focus": {"team": names[0] if names else event["home"]}}
    goals = _livescore_goals(event["eid"])
    wanted = ""
    if len(names) == 1 and re.search(r"\bfor\b", text, re.IGNORECASE):
        wanted = names[0]
    if wanted:
        side = 1 if _names_in([wanted], {"home": event["home"], "away": ""}) else 2
        goals = [goal for goal in goals if goal["side"] == side]
    if not goals:
        who = wanted or f"{event['home']} or {event['away']}"
        return {
            "text": f"LiveScore has not listed a goal for {who} in {event['home']} vs {event['away']} yet.{source}",
            "focus": {"team": wanted or event["home"]},
        }
    lines = [
        f"{_hi(goal['name'])} scored for {_hi(event['home'] if goal['side'] == 1 else event['away'])} at {_hi(goal['minute'])}"
        + (" (own goal)" if goal.get("own") else "")
        for goal in goals
    ]
    if len(lines) > 1:
        lines = [f"- {line}" for line in lines]
    return {
        "text": "\n".join(lines) + source,
        "focus": {"team": wanted or event["home"], "event": event["eid"]},
    }


def _espn_scorers(name, text):
    """Scorers from the ESPN match summary for the last match, or for today."""
    source = "\n\nSource: [ESPN soccer](https://www.espn.com/soccer/), retrieved for this answer."
    if re.search(r"\btoday\b|\btonight\b", text, re.IGNORECASE):
        found = _team_on_day(name, datetime.now(_KAMPALA).date())
    else:
        found = _last_completed(name)
    if not found:
        return None
    event, team = found
    side = team.get("name") or name
    report = _match_report(event) or {}
    if re.search(r"\btoday\b|\btonight\b", text, re.IGNORECASE) and not report.get("finished") and not report.get("live") and not event.get("finished") and not event.get("live"):
        return {
            "text": f"{_event_line(event)} It has not kicked off, so there is no scorer yet.{source}",
            "focus": {"team": side, "event": event.get("id") or "", "espn_league": event.get("espn_league") or ""},
        }
    goals = report.get("goals") or []
    if re.search(r"\bfor\b", text, re.IGNORECASE):
        goals = [goal for goal in goals if _national_side(side, goal.get("team") or "") or _same_team(side, goal.get("team") or "")]
    story = _score_story(event, report, goals)
    if not story:
        who = side if re.search(r"\bfor\b", text, re.IGNORECASE) else (event.get("title") or side)
        return {
            "text": f"The match report has not listed a goal for {who}.{source}",
            "focus": {"team": side, "event": event.get("id") or "", "espn_league": event.get("espn_league") or ""},
        }
    return {
        "text": story + source,
        "focus": {"team": side, "event": event.get("id") or "", "espn_league": event.get("espn_league") or ""},
    }


def _team_on_day(name, day):
    item = _espn_pick(name)
    if not item:
        return None
    shown = item.get("displayName") or name
    slugs = [item.get("league") or ""]
    slugs.extend(slug for slug, _label, _base in _POPULAR_LEAGUES if slug not in slugs)
    for slug in slugs:
        if not slug:
            continue
        for event in _espn_scoreboard(slug, day):
            if _same_team(shown, event.get("title") or "") or _plain(shown) in _plain(event.get("title") or ""):
                return event, {"name": shown}
    for raw in _espn_schedule(item):
        event = _read_event(raw, item)
        if event.get("date") == day.isoformat():
            return event, {"name": shown}
    return None


def _score_story(event, report, goals):
    """A short score line, then each scorer with a ball."""
    home, away = _sides(event.get("title") or "")
    if not report or report.get("home_score") in (None, "") or report.get("away_score") in (None, ""):
        return ""
    score = f"{report['home_score']}–{report['away_score']}"
    if report.get("finished"):
        lead = f"Full time: {_hi(home)} {_hi(score)} {_hi(away)}."
    elif report.get("live"):
        minute = report.get("clock") or report.get("detail") or "in play"
        lead = f"Live {_hi(minute)}: {_hi(home)} {_hi(score)} {_hi(away)}."
    else:
        return ""
    lines = [lead]
    for goal in goals:
        if goal.get("own"):
            lines.append(
                f"Own goal by {_hi(goal['name'])}, counted for {_hi(goal['team'])} at {_hi(goal['minute'])} ⚽"
            )
        else:
            lines.append(
                f"{_hi(goal['name'])} scored for {_hi(goal['team'])} at {_hi(goal['minute'])} ⚽"
            )
    return "\n".join(lines)


def _match_report(event):
    """Score, clock, and scorers from one ESPN match summary."""
    league = event.get("espn_league") or ""
    event_id = event.get("id") or ""
    if not league or not event_id:
        return None
    try:
        response = requests.get(
            f"https://site.api.espn.com/apis/site/v2/sports/soccer/{league}/summary",
            params={"event": event_id},
            headers=_HEADERS,
            timeout=12,
        )
        response.raise_for_status()
        body = response.json()
    except (requests.RequestException, ValueError):
        return None
    header = ((body.get("header") or {}).get("competitions") or [{}])[0]
    status = header.get("status") or {}
    kind = ((status.get("type") or {}).get("name") or "")
    home_score = away_score = ""
    for side in header.get("competitors") or []:
        score = side.get("score")
        if isinstance(score, dict):
            score = score.get("displayValue")
        if side.get("homeAway") == "home":
            home_score = score
        elif side.get("homeAway") == "away":
            away_score = score
    goals = []
    for play in body.get("keyEvents") or []:
        if not play.get("scoringPlay"):
            continue
        play_kind = ((play.get("type") or {}).get("text") or "").lower()
        athlete = (((play.get("participants") or [{}])[0].get("athlete") or {}).get("displayName") or "")
        if not athlete:
            continue
        goals.append({
            "name": athlete,
            "team": (play.get("team") or {}).get("displayName") or "",
            "minute": ((play.get("clock") or {}).get("displayValue") or ""),
            "own": "own" in play_kind,
        })
    return {
        "finished": kind == "STATUS_FULL_TIME",
        "live": kind not in {"", "STATUS_SCHEDULED", "STATUS_FULL_TIME", "STATUS_POSTPONED", "STATUS_CANCELED"},
        "clock": status.get("displayClock") or "",
        "detail": (status.get("type") or {}).get("shortDetail") or "",
        "home_score": home_score,
        "away_score": away_score,
        "goals": goals,
    }


def _livescore_goals(event_id):
    try:
        response = requests.get(
            f"https://prod-public-api.livescore.com/v1/api/app/incidents/soccer/{event_id}?locale=en",
            headers={**_HEADERS, "Origin": "https://www.livescore.com", "Referer": "https://www.livescore.com/en/"},
            timeout=15,
        )
        response.raise_for_status()
        groups = (response.json().get("Incs") or {}).values()
    except (requests.RequestException, ValueError):
        return []
    items = [item for group in groups if isinstance(group, list) for item in group]
    items.sort(key=lambda item: ((item.get("Min") or 0), (item.get("MinEx") or 0)))
    last = [0, 0]
    goals = []
    for item in items:
        score = item.get("Sc")
        if not isinstance(score, list) or len(score) < 2:
            continue
        try:
            current = [int(score[0]), int(score[1])]
        except (TypeError, ValueError):
            continue
        if sum(current) <= sum(last):
            last = current
            continue
        side = 1 if current[0] > last[0] else 2
        minute = str(item.get("Min") or "").strip()
        extra = item.get("MinEx")
        clock = f"{minute}+{extra}" if extra else minute
        if clock.isdigit():
            clock += "'"
        player_side = item.get("Nm")
        goals.append({
            "name": item.get("Pn") or "Unnamed player",
            "minute": clock,
            "side": side,
            "own": player_side not in (None, side),
        })
        last = current
    return goals


def _livescore_line(event):
    home = _hi(event["home"])
    away = _hi(event["away"])
    if (event.get("time") or "").upper() == "NS":
        when = event.get("kickoff") or "a later time"
        return (
            f"{home} vs {away} has not kicked off yet. "
            f"LiveScore lists it for {when}, so there is no live score yet."
        )
    clock = f" {_hi(event['time'])}" if event.get("time") else ""
    if event.get("home_score") not in (None, "") and event.get("away_score") not in (None, ""):
        score = _hi(f"{event['home_score']}-{event['away_score']}")
        return f"{home} {score} {away}{clock}"
    return f"{home} vs {away}{clock}"


def _afcon_line(item):
    score = f" finished {item['score']}" if item.get("score") else " has no score on the page"
    return f"{item['title']}{score} on {item.get('when') or 'an unpublished date'}."


def _yesterday_answer(text):
    """Finished scores from yesterday in Africa/Kampala, for one team or the day's list."""
    day = datetime.now(_KAMPALA).date() - timedelta(days=1)
    stamp = day.strftime("%Y%m%d")
    events = _livescore_events(
        f"https://prod-public-api.livescore.com/v1/api/app/date/soccer/{stamp}/0?locale=en&MD=1"
    )
    names = _live_names(text)
    afcon = _asked_afcon(text)
    source = "\n\nSource: [LiveScore](https://www.livescore.com/en/), retrieved for this answer."
    if afcon:
        events = [event for event in events if _afcon_comp(event.get("comp"))]
    if names:
        matched = [event for event in events if _names_in(names, event)]
        finished = [event for event in matched if (event.get("time") or "").upper() in {"FT", "AET", "PEN"}]
        chosen = finished or matched
        who = " and ".join(names)
        if not chosen:
            return {"text": f"LiveScore has no football match listed for {who} on {day.isoformat()} (Africa/Kampala). I won't invent a score.{source}"}
        event = chosen[0]
        focus = {"kind": "sport", "team": names[0], "home": event.get("home") or "", "away": event.get("away") or "", "eid": event.get("eid") or ""}
        return {"text": f"{_livescore_line(event)} That was yesterday, {day.isoformat()} (Africa/Kampala).{source}", "focus": focus}
    finished = [event for event in events if (event.get("time") or "").upper() in {"FT", "AET", "PEN"}]
    if afcon:
        pool = finished or events
    else:
        africa = [event for event in finished if re.search(r"africa|caf", event.get("comp") or "", re.IGNORECASE)]
        pool = africa or finished or events
    shown = pool[:8]
    if not shown:
        return {"text": f"LiveScore has no football result listed for {day.isoformat()} (Africa/Kampala). I won't invent one.{source}"}
    lines = _as_list([_livescore_line(event) for event in shown])
    extra = f"\n{len(pool) - len(shown)} more finished matches are in the same list." if len(pool) > len(shown) else ""
    return {"text": f"Football results for {day.isoformat()} (Africa/Kampala):\n" + "\n".join(lines) + extra + source}


_MAJOR_CLUBS = (
    "bayern", "real madrid", "barcelona", "manchester city", "manchester united",
    "liverpool", "arsenal", "chelsea", "tottenham", "juventus", "inter", "milan",
    "napoli", "paris saint-germain", "dortmund", "leverkusen", "leipzig", "atletico", "ajax", "benfica", "porto",
    "marseille", "monaco", "lyon",
    "man city", "man utd", "spurs", "psg",
)


def _country_ranks():
    """Official FIFA rank by country name, used to prefer popular national teams."""
    try:
        response = requests.get(
            "https://api.fifa.com/api/v3/fifarankings/rankings/live",
            params={"language": "en", "count": 50, "gender": 1, "sportType": 0},
            headers={**_HEADERS, "Accept": "application/json"},
            timeout=12,
        )
        response.raise_for_status()
        rows = response.json().get("Results") or []
    except (requests.RequestException, ValueError):
        return {}
    ranks = {}
    for row in rows:
        name, _points = _ranking_name(row)
        try:
            ranks[name.lower()] = int(row.get("Rank"))
        except (TypeError, ValueError):
            continue
    return ranks


def _day_answer(text):
    if re.search(r"\blive\b", text, re.IGNORECASE) and re.search(r"\bscore\b", text, re.IGNORECASE):
        live = _livescore_answer(text)
        if live:
            return live
    team = _subject(text)
    if re.search(r"\blive\b", text, re.IGNORECASE) and not team and not _asked_afcon(text):
        return _livescore_answer(text)
    if re.search(r"\b(afcon|africa cup)\b", text, re.IGNORECASE):
        board = _live_board(text)
        if board:
            return board
    today = datetime.now(_KAMPALA).date()
    if re.search(r"\btomorrow\b", text, re.IGNORECASE):
        day = today + timedelta(days=1)
        label = "tomorrow"
    elif re.search(r"\bthis week\b", text, re.IGNORECASE):
        return {"text": "I can check a single date in the sports database. Name the day, and I will look up the fixtures. I won't invent a week-long list."}
    elif re.search(r"\bthis month\b", text, re.IGNORECASE):
        return {"text": "I don't have a verified month-long international list, so I won't invent the friendlies."}
    else:
        day = today
        label = "today"
    events = _get("eventsday.php", {"d": day.isoformat(), "s": "Soccer"}).get("events") or []
    if team and re.search(r"\b(live|score)\b", text, re.IGNORECASE):
        named = [item for item in events if team.lower() in (item.get("strEvent") or "").lower()]
        if not named:
            return {
                "text": (
                    f"{team.title()} is not on the football list for {day.isoformat()} (Africa/Kampala), "
                    "so there is no live score to give. I won't invent one."
                )
            }
        event = _event(named[0])
        status = (named[0].get("strStatus") or "").upper()
        if status in {"", "NS"}:
            return {
                "text": (
                    f"{_event_line(event)} It has not kicked off, so there is no live score yet.\n\n"
                    "Source: TheSportsDB events for that date."
                ),
                "focus": {"team": team.title()},
            }
        if event["home"] not in (None, "") and event["away"] not in (None, ""):
            state = "live" if status not in {"FT", "AET", "PEN"} else "finished"
            return {
                "text": (
                    f"{event['title']} is {state}: {event['home']}–{event['away']} "
                    f"({status or 'score published'}).\n\n"
                    "Source: TheSportsDB events for that date."
                ),
                "focus": {"team": team.title()},
            }
        return {
            "text": f"{_event_line(event)} The status is {status or 'unpublished'}, and no score is listed. I won't invent one.",
            "focus": {"team": team.title()},
        }
    if re.search(r"\bafcon\b", text, re.IGNORECASE):
        events = [item for item in events if _afcon_comp(item.get("strLeague"))]
    if re.search(r"\blive\b", text, re.IGNORECASE):
        events = [item for item in events if (item.get("strStatus") or "") not in {"", "NS", "FT", "AET", "PEN", "POST", "CANC"}]
        if not events:
            return {"text": f"No football match is listed as live for {day.isoformat()} in the sports database."}
    if not events:
        return {"text": f"The sports database has no matching football fixture for {label} ({day.isoformat()}, Africa/Kampala). I won't invent one."}
    if not team:
        chosen = _scheduled_matches(day)
        if chosen:
            lines = _as_list([_board_line(item) for item in chosen])
            return {
                "text": (
                    f"Football matches listed for {day.isoformat()} (Africa/Kampala):\n"
                    + "\n".join(lines)
                    + "\n\nSource: [ESPN soccer](https://www.espn.com/soccer/), retrieved for this answer."
                ),
                "card": _match_card(f"Matches for {day.isoformat()}", chosen),
            }
        return {
            "text": (
                f"Nothing is listed on {day.isoformat()} (Africa/Kampala) in the leagues and cups I check: "
                "the Premier League, La Liga, the Bundesliga, Serie A, Ligue 1, the European cups, and the EFL Cup."
            )
        }
    lines = _as_list([_event_line(_event(item)) for item in events[:8]])
    extra = f" {len(events) - 8} more are in the same list." if len(events) > 8 else ""
    return {"text": f"Football fixtures listed for {day.isoformat()}:\n" + "\n".join(lines) + extra + "\n\nSource: [ESPN soccer](https://www.espn.com/soccer/), retrieved for this answer."}


def _espn_dated(name, latest):
    """The latest finished match, or the next one, from the ESPN schedule."""
    item = _espn_pick(name)
    if not item:
        return None
    today = datetime.now(_KAMPALA).date().isoformat()
    events = [_read_event(raw, item) for raw in _espn_schedule(item)]
    if latest:
        done = [
            event for event in events
            if event.get("finished") or (event.get("date") and event["date"] < today and event.get("score"))
        ]
        done.sort(key=lambda event: event.get("date") or "")
        chosen = done[-1] if done else None
    else:
        upcoming = [
            event for event in events
            if event.get("date") and event["date"] >= today and not event.get("finished")
        ]
        upcoming.sort(key=lambda event: event.get("date") or "")
        chosen = upcoming[0] if upcoming else None
    if not chosen:
        return None
    chosen["home"] = chosen.get("home_score")
    chosen["away"] = chosen.get("away_score")
    chosen["league"] = {
        "eng.1": "Premier League",
        "caf.nations": "Africa Cup of Nations",
        "caf.nations_qual": "Africa Cup of Nations qualifying",
        "fifa.world": "FIFA",
    }.get(chosen.get("league") or "", chosen.get("league") or "")
    team = {"name": item.get("displayName") or name, "league": chosen.get("league") or ""}
    return chosen, team


def _fixture_answer(text):
    name = _subject(text)
    if not name:
        return {"text": "Name the team, and I will look up the fixture. I will not guess a score."}
    latest = bool(re.search(r"\b(last|latest|who won|result|final score|yesterday|completed)\b", text, re.IGNORECASE)) and not re.search(
        r"\bnext\b", text, re.IGNORECASE
    )
    dated = _espn_dated(name, latest)
    if dated:
        event, team = dated
        line = _event_line(event, result=latest)
        return {"text": f"{line}\n\n{_fixture_source(event)}", "focus": {"team": team["name"]}}
    team = _team(name)
    if not team:
        return {"text": f"I couldn't find {name} in the sports database, so I won't invent a fixture. " + _directory(text)}
    event = _last_event(team["id"]) if latest else _next_event(team["id"])
    if not event:
        return {"text": f"The sports database has no {'result' if latest else 'upcoming fixture'} for {team['name']}. I won't invent one. " + _directory(team.get("league") or text)}
    if re.search(r"\btoday\b", text, re.IGNORECASE) and not _is_today(event.get("date")):
        upcoming = event if not latest else _next_event(team["id"])
        extra = f" The next listed match is {upcoming['title']} on {upcoming['date']}." if upcoming else ""
        return {"text": f"{team['name']} has no fixture dated today in Africa/Kampala.{extra}\n\n" + _source_line(upcoming or event, team), "focus": {"team": team["name"]}}
    line = _event_line(event, result=latest)
    return {"text": f"{line}\n\n{_source_line(event, team)}", "focus": {"team": team["name"]}}


def _player_profile(text):
    name = _person_name(text) or _subject(text)
    if not name:
        return None
    from agents.knowledge_agent import _wiki_who
    wiki = _wiki_who(name) or {}
    wiki_title = wiki.get("person") or ""
    wiki_sentence = (wiki.get("text") or "").strip()
    player = _player(name)
    if wiki_title and (not player or _plain(player.get("strPlayer") or "") != _plain(wiki_title)):
        named = _player(wiki_title)
        if named:
            player = named
    if player:
        sport = _plain(player.get("strSport") or "")
        if sport and sport not in {"soccer", "football"}:
            player = None
    if not player:
        return None
    born = player.get("dateBorn") or ""
    age = _age(born)
    bits = [f"{player.get('strPlayer') or name} is listed as {player.get('strPosition') or 'a player'}."]
    if player.get("strTeam"):
        bits.append(f"Team listed: {player['strTeam']}.")
    if player.get("strTeam2"):
        bits.append(f"National side listed: {player['strTeam2']}.")
    if player.get("strNationality"):
        bits.append(f"Nationality listed: {player['strNationality']}.")
    if player.get("strBirthLocation"):
        bits.append(f"Birthplace listed: {player['strBirthLocation']}.")
    if age is not None:
        bits.append(f"Age on today's date in Africa/Kampala: {age}, from a birth date of {born}.")
    shown = player.get("strPlayer") or wiki_title or name
    opening = wiki_sentence if wiki_sentence else ""
    body = " ".join(bits)
    result = {
        "text": (opening + "\n\n" if opening else "") + body + "\n\nSource: English Wikipedia and TheSportsDB player record, retrieved for this answer.",
        "focus": {"person": shown, "kind": "person", "team": player.get("strTeam") or ""},
    }
    portrait = _portrait(player.get("strCutout") or player.get("strThumb"), shown, player.get("strTeam") or player.get("strTeam2") or "")
    if portrait:
        result["portrait"] = portrait
    return result


def _player_club(text):
    name = _person_name(text) or _subject(text)
    player = _player(name) if name else None
    if not player:
        return {"text": f"I couldn't find {name or 'that player'} in the sports database, so I won't invent a club."}
    club = player.get("strTeam") or ""
    shown = player.get("strPlayer") or name
    if not club:
        return {"text": f"The sports database has {shown}, but no current club. I won't invent one.", "focus": {"person": shown}}
    result = {
        "text": f"{shown} is listed with {club}. This record does not separate a club from a national team.\n\nSource: TheSportsDB player record, retrieved for this answer.",
        "focus": {"person": shown, "team": club},
    }
    portrait = _portrait(player.get("strCutout") or player.get("strThumb"), shown, club)
    if portrait:
        result["portrait"] = portrait
    return result


def _career(text):
    profile = _player_profile(text)
    if not profile:
        return {"text": "I couldn't find that career in the sports database, so I won't invent clubs or caps."}
    reply = {"text": profile["text"] + " Former clubs, caps, and trophies are included only when that biography states them.", "focus": profile.get("focus")}
    if profile.get("portrait"):
        reply["portrait"] = profile["portrait"]
    return reply


def _compare(text):
    parts = re.split(r"\s+\band\b\s+|\s+between\s+", text, flags=re.IGNORECASE)
    names = [_person_name(part) or _subject(part) for part in parts]
    names = [name for name in names if name]
    if len(names) < 2:
        return {"text": "Name the two players. I won't decide who is better without the same statistics for both."}
    left, right = _player(names[0]), _player(names[1])
    if not left or not right:
        return {"text": "I couldn't find both players in the sports database, so I won't compare them from memory."}
    return {"text": (
        f"{left.get('strPlayer')}: {left.get('strPosition') or 'position not listed'}, club {left.get('strTeam') or 'not listed'}, nationality {left.get('strNationality') or 'not listed'}. "
        f"{right.get('strPlayer')}: {right.get('strPosition') or 'position not listed'}, club {right.get('strTeam') or 'not listed'}, nationality {right.get('strNationality') or 'not listed'}. "
        "These are the same database fields. They are not a ranking, and they do not say who is better."
        "\n\nSource: TheSportsDB player records, retrieved for this answer."
    )}


def _honour_answer(text):
    """AFCON hosts and champions, and the Ballon d'Or, read from Wikipedia tables."""
    raw = re.sub(r"\bwho\s+who\b", "who", text or "", flags=re.IGNORECASE)
    lowered = raw.lower()
    award = bool(re.search(r"ballon|african footballer of the year|player of the year in africa", lowered))
    cup = bool(re.search(r"\b(afcon|africa cup|african cup)\b", lowered) or (
        re.search(r"\bcaf\b", lowered) and not re.search(r"champions league", lowered)
    ))
    if award:
        return _award_answer(raw)
    if not cup:
        return None
    if re.search(r"\bwhat is\b|\bwhat's\b", lowered) and not re.search(r"\b(won|host|winner|champion)\b", lowered):
        intro = _wiki_intro("Africa Cup of Nations")
        if not intro:
            return {"text": "I couldn't read the Africa Cup of Nations page, so I won't invent a description."}
        return {"text": intro + "\n\n" + _SEARCH, "focus": {"kind": "afcon-honour", "honour": "afcon"}}
    rows = _afcon_rows()
    if not rows:
        return {"text": "I couldn't read the Africa Cup of Nations results table, so I won't invent a host or a winner."}
    if re.search(r"\b(host|hosted|hosting)\b", lowered):
        return _afcon_hosts(raw, rows)
    if re.search(r"\b(won|win|winner|champions?|titles?|how many)\b", lowered) or (
        re.search(r"\bwho\b", lowered) and re.search(r"\b(19|20)\d{2}\b", lowered)
    ):
        return _afcon_titles(raw, rows)
    return None


def _wiki_intro(title):
    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={"action": "query", "prop": "extracts", "explaintext": 1, "exintro": 1, "redirects": 1, "titles": title, "format": "json"},
            headers=_HEADERS,
            timeout=12,
        )
        response.raise_for_status()
        pages = (response.json().get("query") or {}).get("pages") or {}
        text = next(iter(pages.values())).get("extract") or ""
    except (requests.RequestException, ValueError, StopIteration):
        return ""
    sentences = re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", text).strip())
    return " ".join(sentences[:2]).strip()


def _afcon_rows():
    def load():
        try:
            response = requests.get(
                "https://en.wikipedia.org/w/api.php",
                params={"action": "parse", "page": "Template:Africa Cup of Nations Champions", "prop": "wikitext", "format": "json"},
                headers=_HEADERS,
                timeout=15,
            )
            response.raise_for_status()
            text = response.json()["parse"]["wikitext"]["*"]
        except (requests.RequestException, ValueError, KeyError):
            return []
        rows = []
        for chunk in text.split("|-"):
            year_match = re.search(r"\[\[(?:[^|\]]+\|)?((?:19|20)\d{2})\]\]", chunk)
            if not year_match:
                continue
            winner_match = re.search(r"'''\{\{Fb-big\|([^|}]+)", chunk)
            winner = (winner_match.group(1) if winner_match else "").replace("_", " ").strip()
            if winner.lower() in {"", "tbd"}:
                continue
            hosts = []
            for host in re.findall(r"\{\{[Ff]lag\|([^|}]+)", chunk.split("Fb-big")[0]):
                host = host.replace("_", " ").strip()
                if host and host not in hosts:
                    hosts.append(host)
            rows.append({"year": int(year_match.group(1)), "hosts": hosts, "winner": winner})
        return rows
    return _cached(("afcon-honours",), load) or []


def _afcon_year(text, rows):
    numbered = re.search(r"\b((?:19|20)\d{2})\b", text or "")
    if numbered:
        return int(numbered.group(1))
    if re.search(r"\b(this year|current)\b", text or "", re.IGNORECASE):
        return datetime.now(_KAMPALA).year
    if re.search(r"\blast year\b", text or "", re.IGNORECASE):
        return datetime.now(_KAMPALA).year - 1
    return None


def _country_side(name):
    key = _team_key(name)
    plain = _plain(name)
    if plain in {"zaire", "congo kinshasa", "congo-kinshasa", "belgian congo"}:
        return "dr congo"
    return key


def _afcon_hosts(text, rows):
    since = re.search(r"\bsince\s+((?:19|20)\d{2})\b", text, re.IGNORECASE)
    if since or re.search(r"\b(list|all)\b", text, re.IGNORECASE):
        start = int(since.group(1)) if since else 1957
        chosen = [row for row in rows if row["year"] >= start and row["year"] <= datetime.now(_KAMPALA).year]
        if not chosen:
            return {"text": f"The results table has no Africa Cup of Nations host from {start}, so I won't invent one."}
        lines = [f"{row['year']}: {', '.join(row['hosts']) or 'host not listed'}" for row in chosen]
        return {
            "text": "Countries that hosted the Africa Cup of Nations:\n" + "\n".join(lines) + "\n\n" + _SEARCH,
            "focus": {"kind": "afcon-honour", "honour": "host"},
        }
    year = _afcon_year(text, rows)
    if year is None:
        year = datetime.now(_KAMPALA).year
    found = [row for row in rows if row["year"] == year]
    if not found:
        latest = max(rows, key=lambda row: row["year"])
        return {
            "text": (
                f"No Africa Cup of Nations is listed for {year}. "
                f"The latest completed edition in the table is {latest['year']}, "
                f"hosted by {', '.join(latest['hosts']) or 'an unlisted country'}."
                "\n\n" + _SEARCH
            ),
            "focus": {"kind": "afcon-honour", "honour": "host"},
        }
    row = found[-1]
    return {
        "text": f"The {row['year']} Africa Cup of Nations was hosted by {', '.join(row['hosts'])}.\n\n" + _SEARCH,
        "focus": {"kind": "afcon-honour", "honour": "host"},
    }


_SEARCH = "e-chat search"


def _winner_card(name, label, tone):
    return {
        "kind": "trophy",
        "title": name,
        "creator": name,
        "license": "e-chat",
        "award": label,
        "tone": tone,
        "thumbnail": "",
        "page": "",
    }


def _noted(text, focus, portrait=None, card=None):
    result = {"text": text.rstrip() + "\n\n" + _SEARCH, "focus": focus}
    if portrait:
        result["gallery"] = [{
            "thumbnail": portrait["src"],
            "page": portrait["src"],
            "title": portrait.get("alt") or "",
            "creator": portrait.get("caption") or "",
            "license": "e-chat",
        }]
    elif card:
        result["gallery"] = [card]
    return result


_CUP_WORDS = ("trophy", "cup", "ballon", "celebrat", "lifting", "champion", "podium")
_SKIP_PHOTO = ("stadium", "arena", "kit ", "kit_", "flag of", "map", "logo", "mascot", " v ", "_v_")


def _award_photo(name, year, award):
    """A trophy or ceremony photo for that award, never a match action shot."""
    return _scene_photo([f"{year} {award}", name], name)


def _scene_photo(titles, caption):
    """The first celebration or trophy file on these pages. Stadiums and match kits are skipped."""
    for title in titles:
        photo = _matching_photo(title, caption)
        if photo:
            return photo
    return None


def _matching_photo(title, caption):
    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "titles": title,
                "prop": "images",
                "imlimit": 40,
                "redirects": 1,
                "format": "json",
            },
            headers=_HEADERS,
            timeout=12,
        )
        response.raise_for_status()
        pages = (response.json().get("query") or {}).get("pages") or {}
        body = next(iter(pages.values()))
    except (requests.RequestException, ValueError, StopIteration):
        return None
    names = []
    for image in body.get("images") or []:
        name = image.get("title") or ""
        low = name.lower()
        if not low.endswith((".jpg", ".jpeg", ".webp")):
            continue
        if any(word in low for word in _SKIP_PHOTO):
            continue
        if any(word in low for word in _CUP_WORDS):
            names.append(name)
    for name in names:
        photo = _page_photo(name, caption)
        if photo:
            return photo
    return None


def _commons_photo(query, caption, needed=()):
    try:
        response = requests.get(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "generator": "search",
                "gsrsearch": query,
                "gsrnamespace": 6,
                "gsrlimit": 6,
                "prop": "imageinfo",
                "iiprop": "url",
                "iiurlwidth": 640,
                "format": "json",
            },
            headers=_HEADERS,
            timeout=12,
        )
        response.raise_for_status()
        pages = (response.json().get("query") or {}).get("pages") or {}
    except (requests.RequestException, ValueError):
        return None
    for page in pages.values():
        title = (page.get("title") or "").lower()
        if any(word in title for word in _SKIP_PHOTO):
            continue
        if "ballon" not in title and "trophy" not in title and "cup" not in title and "award" not in title:
            continue
        if needed and not any(word in title for word in needed):
            continue
        info = (page.get("imageinfo") or [{}])[0]
        src = info.get("thumburl") or info.get("url") or ""
        if src and not src.lower().split("?")[0].endswith(".png"):
            return _portrait(src, caption, caption)
    return None


def _page_photo(title, caption, required=()):
    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={"action": "query", "prop": "pageimages", "piprop": "thumbnail", "pithumbsize": 480, "redirects": 1, "titles": title, "format": "json"},
            headers=_HEADERS,
            timeout=12,
        )
        response.raise_for_status()
        pages = (response.json().get("query") or {}).get("pages") or {}
        thumb = ((next(iter(pages.values())).get("thumbnail") or {}).get("source") or "")
    except (requests.RequestException, ValueError, StopIteration):
        return None
    if required and not any(word in thumb.lower() for word in required):
        return None
    return _portrait(thumb, caption, caption)


def _cup_photo(name, year=None):
    query = f"{name} {year or ''} Africa Cup of Nations trophy".strip()
    needed = tuple(part.lower() for part in (name or "").split() if len(part) > 2)
    found = _commons_photo(query, name, needed)
    if found:
        return found
    titles = []
    if year:
        titles.extend([f"{year} Africa Cup of Nations final", f"{year} Africa Cup of Nations"])
    return _scene_photo(titles, name or "Africa Cup of Nations")


def _afcon_titles(text, rows):
    year = _afcon_year(text, rows)
    subject = _subject(re.sub(
        r"\b(how many times|how many|times|afcon|caf|africa cup of nations|african cup)\b",
        " ",
        text,
        flags=re.IGNORECASE,
    ))
    side = _country_side(subject) if subject else ""
    if side and side not in {"", "who", "which", "country"}:
        won = [row for row in rows if _country_side(row["winner"]) == side]
        if re.search(r"\bhow many\b", text, re.IGNORECASE):
            times = len(won)
            shown = subject
            if times == 0:
                line = f"{shown} has no Africa Cup of Nations title in the results table."
            else:
                years = ", ".join(str(row["year"]) for row in won)
                line = f"{shown} has {times} Africa Cup of Nations title{'s' if times != 1 else ''} in the table: {years}."
            return _noted(line, {"kind": "afcon-honour", "honour": "winner", "team": subject}, _cup_photo(subject, won[-1]["year"] if won else None))
        if won and year is None:
            years = ", ".join(str(row["year"]) for row in won)
            return _noted(
                f"{subject} won the Africa Cup of Nations in {years}.",
                {"kind": "afcon-honour", "honour": "winner", "team": subject},
                _cup_photo(subject, won[-1]["year"]),
            )
        if year is not None:
            found = [row for row in won if row["year"] == year]
            if found:
                return _noted(f"{subject} won the {year} Africa Cup of Nations.", {"kind": "afcon-honour", "honour": "winner", "team": subject}, _cup_photo(subject, year))
            held = [row for row in rows if row["year"] == year]
            if not held:
                return _noted(f"No Africa Cup of Nations is listed for {year}, so I won't invent a winner.", {"kind": "afcon-honour", "honour": "winner"})
            return _noted(f"{subject} is not the champion of the {year} Africa Cup of Nations. The table lists {held[-1]['winner']}.", {"kind": "afcon-honour", "honour": "winner", "team": subject}, _cup_photo(held[-1]["winner"], year))
        return _noted(f"{subject} has no Africa Cup of Nations title in the results table.", {"kind": "afcon-honour", "honour": "winner", "team": subject})
    if year is None:
        latest = max(rows, key=lambda row: row["year"])
        return _noted(
            f"The latest completed Africa Cup of Nations in the table is {latest['year']}. Champion: {latest['winner']}. Host: {', '.join(latest['hosts'])}.",
            {"kind": "afcon-honour", "honour": "winner"},
            _cup_photo(latest["winner"], latest["year"]),
        )
    found = [row for row in rows if row["year"] == year]
    if not found:
        return _noted(f"No Africa Cup of Nations is listed for {year}, so I won't invent a winner.", {"kind": "afcon-honour", "honour": "winner"})
    row = found[-1]
    return _noted(
        f"The {row['year']} Africa Cup of Nations was won by {row['winner']} 🏆. It was hosted by {', '.join(row['hosts'])}.",
        {"kind": "afcon-honour", "honour": "winner"},
        _cup_photo(row["winner"], row["year"]),
        _winner_card(row["winner"], f"Africa Cup of Nations {row['year']}", "green"),
    )


def _award_answer(text):
    lowered = (text or "").lower()
    africa = bool(re.search(r"\b(africa|african|caf)\b", lowered)) and not re.search(r"\bworld\b", lowered)
    year_match = re.search(r"\b((?:19|20)\d{2})\b", text or "")
    year = int(year_match.group(1)) if year_match else None
    if re.search(r"\bthis year\b", lowered):
        year = datetime.now(_KAMPALA).year
    elif re.search(r"\blast year\b", lowered):
        year = datetime.now(_KAMPALA).year - 1
    listing = bool(re.search(r"\b(list|since|all)\b", lowered))
    if africa:
        rows = _caf_players()
        focus = {"kind": "afcon-honour", "honour": "africa-award"}
        if listing:
            start = year or 1992
            chosen = [row for row in rows if row["year"] >= start]
            if not chosen:
                return _noted(f"The CAF table has no African Footballer of the Year listed from {start}.", focus)
            lines = "\n".join(f"{row['year']}: {row['name']}" for row in chosen)
            return _noted("African Footballer of the Year:\n" + lines, focus, _award_photo(chosen[-1]["name"], chosen[-1]["year"], "African Footballer of the Year"))
        winner = next((row for row in rows if row["year"] == year), None) if year else (rows[-1] if rows else None)
        if not winner:
            when = str(year) if year else "that year"
            return _noted(f"The CAF African Footballer of the Year table has no winner listed for {when}, so I won't invent one.", focus)
        return _noted(
            f"{winner['name']} 🏆 is the African Footballer of the Year for {winner['year']}.",
            focus,
            _award_photo(winner["name"], winner["year"], "African Footballer of the Year"),
            _winner_card(winner["name"], f"African Footballer of the Year {winner['year']}", "green"),
        )
    rows = _ballon_rows()
    focus = {"kind": "afcon-honour", "honour": "world-award"}
    if listing:
        start = year or 1956
        chosen = [row for row in rows if row["year"] >= start]
        if not chosen:
            return _noted(f"The Ballon d'Or table has no winner listed from {start}.", focus)
        lines = "\n".join(f"{row['year']}: {row['name']}" for row in chosen)
        return _noted("Ballon d'Or winners:\n" + lines, focus, _award_photo(chosen[-1]["name"], chosen[-1]["year"], "Ballon d'Or"))
    winner = next((row for row in rows if row["year"] == year), None) if year else (rows[-1] if rows else None)
    if not winner:
        when = str(year) if year else "the latest year"
        return _noted(f"The Ballon d'Or table has no winner listed for {when}, so I won't invent one.", focus)
    return _noted(
        f"{winner['name']} 🏆 is the Ballon d'Or winner for {winner['year']}.",
        focus,
        _award_photo(winner["name"], winner["year"], "Ballon d'Or"),
        _winner_card(winner["name"], f"Ballon d'Or {winner['year']}", "gold"),
    )


def _caf_players():
    def load():
        try:
            response = requests.get(
                "https://en.wikipedia.org/w/api.php",
                params={"action": "parse", "page": "African Footballer of the Year", "prop": "wikitext", "section": 5, "format": "json"},
                headers=_HEADERS,
                timeout=15,
            )
            response.raise_for_status()
            text = response.json()["parse"]["wikitext"]["*"]
        except (requests.RequestException, ValueError, KeyError):
            return []
        found = []
        for chunk in re.split(r"\|align=\"center\" rowspan=\"3\"\|", text):
            year_match = re.search(r"'''((?:19|20)\d{2})'''", chunk)
            name_match = re.search(r"\[\[([^\]|#]+)", chunk)
            if year_match and name_match:
                found.append({"year": int(year_match.group(1)), "name": name_match.group(1).split("|")[-1].strip()})
        return found
    return _cached(("caf-player",), load) or []


def _ballon_rows():
    def load():
        try:
            response = requests.get(
                "https://en.wikipedia.org/w/api.php",
                params={"action": "parse", "page": "Ballon d'Or", "prop": "wikitext", "section": 3, "format": "json"},
                headers=_HEADERS,
                timeout=15,
            )
            response.raise_for_status()
            text = response.json()["parse"]["wikitext"]["*"]
        except (requests.RequestException, ValueError, KeyError):
            return []
        found = []
        for chunk in text.split("|-"):
            if "background-color:gold" not in chunk.replace(" ", ""):
                continue
            year_match = re.search(r"\[\[(\d{4}) Ballon d'Or\|", chunk)
            names = re.findall(r"'''\[\[([^\]|#]+)", chunk)
            player = next((name.split("|")[-1].strip() for name in names if "ballon" not in name.lower()), "")
            if year_match and player:
                found.append({"year": int(year_match.group(1)), "name": player})
        return found
    return _cached(("ballon-gold-2",), load) or []


def _history(text):
    if not re.search(r"\b(won|hosted|final|history|champion|titles|20\d\d|19\d\d)\b", text, re.IGNORECASE):
        return None
    year = re.search(r"\b(19|20)\d{2}\b", text)
    if re.search(r"\bafcon\b|africa cup", text, re.IGNORECASE) and year:
        term = f"{year.group(0)} Africa Cup of Nations"
    elif re.search(r"world cup", text, re.IGNORECASE) and year:
        term = f"{year.group(0)} FIFA World Cup"
    elif re.search(r"premier league", text, re.IGNORECASE) and year:
        term = f"{year.group(0)}–{int(year.group(0)) + 1} Premier League"
    elif re.search(r"last nba|nba championship", text, re.IGNORECASE):
        term = "NBA Finals"
    elif re.search(r"cricket world cup", text, re.IGNORECASE):
        term = "Cricket World Cup"
    else:
        return None
    fact = _wiki_fact(term)
    if not fact:
        return {"text": f"I couldn't retrieve a page for {term}, so I won't invent the winner or the score."}
    return {"text": fact}


def _named_league(text):
    for pattern, slug, label, _source in _COMPETITIONS:
        if re.search(pattern, text or "", re.IGNORECASE):
            return slug, label
    return None


def _standing_answer(text):
    """A competition table for a standing, or the FIFA place when the question is a ranking."""
    parsed = _parse_question(text)
    afcon = re.search(r"\b(afcon|caf|africa cup)\b", text, re.IGNORECASE)
    country = parsed["team"]
    ranking = re.search(r"\bfifa\b|\branking\b", text, re.IGNORECASE)
    if ranking and not afcon:
        return _fifa_rankings(f"ranking of {country}" if country else text)
    league = parsed["competition"]
    if league and not (afcon and league[0] != "caf.nations_qual"):
        slug, label = league
        if slug != "caf.nations_qual" or afcon:
            limit = parsed["limit"]
            return _slug_standing(slug, label, country, limit)
    if country or afcon:
        return _competition_standing(country, afcon=bool(afcon))
    return None


def _top_count(text):
    found = re.search(r"\btop\s+(\d+)\b|\b(\d+)\s+top\b", text or "", re.IGNORECASE)
    if found:
        return min(int(found.group(1) or found.group(2)), 50)
    if re.search(r"\btop teams\b", text or "", re.IGNORECASE):
        return 10
    return None


def _standings_groups(slug):
    """One competition table, reused for a few minutes by every team in it."""
    def load():
        try:
            payload = _get_json(f"https://site.api.espn.com/apis/v2/sports/soccer/{slug}/standings")
        except (requests.RequestException, ValueError):
            return None
        return payload.get("children") or []

    return _cached(("standings", slug), load)


def _slug_standing(slug, label, country, limit):
    """The named league's table, on the same board as a country group."""
    groups = _standings_groups(slug)
    if groups is None:
        return {"text": f"I couldn't read the {label} table just now, so I won't invent a place."}
    source = "\n\nSource: [ESPN soccer](https://www.espn.com/soccer/), retrieved for this answer."
    item = _espn_pick(country) if country else None
    group = _find_group(groups, country, (item or {}).get("id")) if country else None
    if country and not group:
        return {"text": f"I couldn't find {country} in the {label} table, so I won't invent a place.{source}"}
    if not group:
        group = groups[0] if groups else None
    if not group:
        return {"text": f"The {label} table came back empty, so I won't invent the places.{source}"}
    table = group.get("standings") or {}
    season = table.get("seasonDisplayName") or label
    entries = list(table.get("entries") or [])
    group_name = group.get("name") or label
    if group_name.lower() in {"overall", season.lower(), "league phase"}:
        group_name = label
    return _standing_reply(
        entries,
        group_name,
        season,
        slug,
        country,
        (item or {}).get("id"),
        require_team=bool(country),
        limit=limit,
    )


def _standing_name(text):
    cleaned = re.sub(
        r"\b(standing|standings|ranking|rankings|rank|fifa|afcon|caf|africa|cup|nations|qualifying|group|table|in|at|men|women|mens|womens|champions|league|bundesliga|premier|liga|serie|ligue|europa|top|teams|now|today|tonight|currently|current|moment)\b",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    return _subject(cleaned)


def _competition_standing(country, afcon=False):
    """The group or league table that contains this country or club."""
    if not country:
        return {"text": "Name the country or team, and I will read its table. I won't invent the places."}
    if afcon or _in_afcon(country):
        table = _afcon_standing(country)
        if table:
            return table
        if afcon:
            return {"text": f"I couldn't find {country} in the AFCON qualifying table, so I won't invent a place.\n\nSource: [ESPN soccer](https://www.espn.com/soccer/), retrieved for this answer."}
    item = _espn_pick(country)
    if not item or not item.get("league"):
        return {"text": f"I couldn't find a league table for {country}, so I won't invent one."}
    return _league_standing(item) or {
        "text": f"I couldn't find {item.get('displayName') or country} in its league table, so I won't invent a place.\n\nSource: [ESPN soccer](https://www.espn.com/soccer/), retrieved for this answer."
    }


def _in_afcon(country):
    return _find_group(_afcon_groups(), country) is not None


def _afcon_groups():
    groups = _standings_groups("caf.nations_qual")
    return groups or []


def _find_group(groups, country, team_id=None):
    wanted = str(team_id or "")
    for group in groups:
        table = group.get("standings") or {}
        for entry in table.get("entries") or []:
            team = entry.get("team") or {}
            if wanted and str(team.get("id") or "") == wanted:
                return group
            label = team.get("displayName") or ""
            if _names_in([country], {"home": label, "away": "", "comp": label}):
                return group
    return None


def _afcon_standing(country):
    groups = _afcon_groups()
    if not groups:
        return {"text": "I couldn't read the AFCON qualifying table just now, so I won't invent a place."}
    group = _find_group(groups, country)
    if not group:
        return None
    table = group.get("standings") or {}
    return _standing_reply(
        table.get("entries") or [],
        group.get("name") or "Group",
        table.get("seasonDisplayName") or "Africa Cup of Nations qualifying",
        "caf.nations_qual",
        country,
        afcon=True,
    )


def _league_standing(item):
    league = item.get("league") or ""
    groups = _standings_groups(league)
    if not groups:
        return None
    name = item.get("displayName") or ""
    group = _find_group(groups, name, item.get("id"))
    if not group:
        return None
    table = group.get("standings") or {}
    title = table.get("seasonDisplayName") or group.get("name") or "League table"
    label = group.get("name") or "Table"
    if label.lower() in {"", "overall", title.lower()}:
        label = title
    return _standing_reply(table.get("entries") or [], label, title, league, name, item.get("id"))


def _side_score(side):
    score = side.get("score")
    if isinstance(score, dict):
        score = score.get("displayValue")
        if score in (None, ""):
            score = side.get("score", {}).get("value")
    try:
        return int(float(score))
    except (TypeError, ValueError):
        return None


def _cached(key, loader):
    """Keep one fetched table or match list for a few minutes."""
    now = time.monotonic()
    hit = _FEED_CACHE.get(key)
    if hit and now - hit[0] < _CACHE_TTL:
        return hit[1]
    value = loader()
    if value is not None:
        _FEED_CACHE[key] = (now, value)
    return value


def _get_json(url):
    response = requests.get(url, headers=_HEADERS, timeout=12)
    response.raise_for_status()
    return response.json()


def _read_table_event(event, team_ids):
    competition = ((event.get("competitions") or [None])[0]) or {}
    if not _full_time(competition):
        return None
    parsed = []
    for side in competition.get("competitors") or []:
        side_id = str((side.get("team") or {}).get("id") or "")
        goals = _side_score(side)
        if side_id and goals is not None:
            parsed.append((side_id, goals))
    if len(parsed) < 2 or not {parsed[0][0], parsed[1][0]} <= team_ids:
        return None
    return (event.get("date") or "", parsed[0], parsed[1])


def _schedule_events(league, team_id):
    try:
        payload = _get_json(
            f"https://site.api.espn.com/apis/site/v2/sports/soccer/{league}/teams/{team_id}/schedule"
        )
    except (requests.RequestException, ValueError):
        return []
    return payload.get("events") or []


def _finished_table_matches(league, team_ids, fetch_ids):
    """Finished matches between teams in this table, keyed by match id."""
    key = ("schedules", league, tuple(sorted(team_ids)), tuple(sorted(fetch_ids)))

    def load():
        found = {}
        ids = [team_id for team_id in fetch_ids if team_id]
        with ThreadPoolExecutor(max_workers=min(8, max(len(ids), 1))) as pool:
            schedules = pool.map(lambda team_id: _schedule_events(league, team_id), ids)
        for events in schedules:
            for event in sorted(events, key=lambda item: item.get("date") or ""):
                read = _read_table_event(event, team_ids)
                if read:
                    found[str(event.get("id") or len(found))] = read
        return [found[item] for item in sorted(found, key=lambda item: found[item][0])]

    return _cached(key, load)


def _competition_table_matches(league, team_ids):
    """Finished matches for a large table, from that competition's scoreboards."""
    key = ("competition", league, tuple(sorted(team_ids)))

    def load():
        anchors = list(team_ids)[:4]
        dates = set()
        today = datetime.now(_KAMPALA).date()
        for offset in range(10):
            dates.add((today - timedelta(days=offset)).strftime("%Y%m%d"))
        with ThreadPoolExecutor(max_workers=min(4, max(len(anchors), 1))) as pool:
            schedules = pool.map(lambda team_id: _schedule_events(league, team_id), anchors)
        for events in schedules:
            for event in events:
                competition = ((event.get("competitions") or [None])[0]) or {}
                state = (((competition.get("status") or {}).get("type") or {}).get("state")) or ""
                if state == "post" and len(str(event.get("date") or "")) >= 10:
                    dates.add(str(event.get("date"))[:10].replace("-", ""))
        found = {}
        urls = [
            f"https://site.api.espn.com/apis/site/v2/sports/soccer/{league}/scoreboard?dates={stamp}"
            for stamp in sorted(dates)
        ]
        with ThreadPoolExecutor(max_workers=min(8, max(len(urls), 1))) as pool:
            boards = pool.map(_safe_json, urls)
        for payload in boards:
            for event in (payload or {}).get("events") or []:
                read = _read_table_event(event, team_ids)
                if read:
                    found[str(event.get("id") or len(found))] = read
        return [found[item] for item in sorted(found, key=lambda item: found[item][0])]

    return _cached(key, load)


def _safe_json(url):
    try:
        return _get_json(url)
    except (requests.RequestException, ValueError):
        return {}


def _add_result(record, scored, conceded):
    record["mp"] += 1
    record["gf"] += scored
    record["ga"] += conceded
    if scored > conceded:
        record["w"] += 1
        record["form"].append("W")
    elif scored == conceded:
        record["d"] += 1
        record["form"].append("D")
    else:
        record["l"] += 1
        record["form"].append("L")


def _catch_up_records(entries, league):
    """Use finished matches the standings table has not counted yet."""
    ids = {str((entry.get("team") or {}).get("id") or "") for entry in entries}
    ids.discard("")
    if not ids:
        return {}
    if len(ids) > 8:
        matches = _competition_table_matches(league, ids)
    else:
        matches = _finished_table_matches(league, ids, ids)
    if not matches:
        return {}
    listed = sum(int(_stat(entry, "gamesPlayed") or 0) for entry in entries) / 2
    if len(matches) <= listed:
        return {}
    records = {team_id: {"mp": 0, "w": 0, "d": 0, "l": 0, "gf": 0, "ga": 0, "form": []} for team_id in ids}
    for _date, left, right in matches:
        _add_result(records[left[0]], left[1], right[1])
        _add_result(records[right[0]], right[1], left[1])
    return records


def _standing_reply(entries, group_name, season, league, country, team_key=None, afcon=False, require_team=True, limit=None):
    group_ids = {str((entry.get("team") or {}).get("id") or "") for entry in entries}
    group_ids.discard("")
    if len(group_ids) > 8:
        fresh = {}
    else:
        fresh = _catch_up_records(entries, league)
    forms = _table_forms(league, group_ids, afcon)
    rows = []
    asked = None
    for entry in entries:
        team = entry.get("team") or {}
        label = team.get("displayName") or "Unknown"
        if _plain(label) == "congo dr":
            label = "DR Congo"
        team_id = str(team.get("id") or "")
        record = fresh.get(team_id)
        if record:
            goal_diff = record["gf"] - record["ga"]
            cells = [
                str(record["mp"]),
                str(record["w"]),
                str(record["d"]),
                str(record["l"]),
                str(record["gf"]),
                str(record["ga"]),
                _signed(str(goal_diff)),
                str(record["w"] * 3 + record["d"]),
            ]
            order = 0
        else:
            rank = _stat(entry, "rank")
            try:
                order = int(rank)
            except ValueError:
                order = 0
            cells = [
                _stat(entry, "gamesPlayed"),
                _stat(entry, "wins"),
                _stat(entry, "ties"),
                _stat(entry, "losses"),
                _stat(entry, "pointsFor"),
                _stat(entry, "pointsAgainst"),
                _signed(_stat(entry, "pointDifferential")),
                _stat(entry, "points"),
            ]
        row = {
            "rank": _stat(entry, "rank"),
            "team": label,
            "logo": ((team.get("logos") or [{}])[0].get("href")) or "",
            "cells": cells,
            "form": (forms.get(team_id) or [])[-5:],
            "_id": team_id,
            "_fresh": bool(record),
        }
        rows.append((order, int(cells[7] or 0), int(str(cells[6]).replace("+", "") or 0), int(cells[4] or 0), row))
        if country and ((team_key and team_id == str(team_key)) or _names_in([country], {"home": label, "away": "", "comp": label})):
            row["asked"] = True
            asked = row
    if fresh:
        rows.sort(key=lambda item: (item[1], item[2], item[3]), reverse=True)
        for index, item in enumerate(rows, start=1):
            item[4]["rank"] = str(index)
    else:
        rows.sort(key=lambda item: item[0])
    for item in rows:
        item[4].pop("_id", None)
        item[4].pop("_fresh", None)
    if not asked and require_team:
        return None
    place = _ordinal(asked["rank"]) if asked else ""
    where = season if group_name.strip().lower() in season.strip().lower() else f"{group_name} of {season}"
    lines = [item[4] for item in rows]
    if limit:
        shown = lines[:limit]
        if asked and asked not in shown:
            shown.append(asked)
        lines = shown
    source = "\n\nSource: [ESPN soccer](https://www.espn.com/soccer/), retrieved for this answer."
    if asked:
        sentence = f"{_hi(asked['team'])} is {_hi(place)} in {where}."
    else:
        sentence = f"Top {len(lines)} in {where}."
    return {
        "text": f"{sentence}{source}",
        "focus": {"kind": "afcon-standing" if league == "caf.nations_qual" else "standing", "team": asked["team"] if asked else ""},
        "card": {
            "kind": "standing",
            "title": "STANDINGS",
            "group": group_name,
            "rows": lines,
        },
    }


def _ordinal(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return str(value or "")
    if 10 <= number % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{suffix}"


def _signed(value):
    text = str(value or "").strip()
    if not text or text.startswith(("+", "-")):
        return text
    try:
        number = int(text)
    except ValueError:
        return text
    if number > 0:
        return f"+{number}"
    return str(number)


def _full_time(competition):
    kind = (competition.get("status") or {}).get("type") or {}
    detail = str(kind.get("shortDetail") or kind.get("detail") or "").upper()
    return (
        kind.get("state") == "post"
        or kind.get("completed") is True
        or detail in {"FT", "AET", "PEN"}
        or kind.get("name") in {"STATUS_FULL_TIME", "STATUS_FINAL_AET", "STATUS_FINAL_PEN"}
    )


def _result_mark(side, sides):
    if side.get("winner") is True:
        return "W"
    if any(item.get("winner") is True for item in sides):
        return "L"
    return "D"


def _scoreboard_marks(league, team_ids):
    """Full-time results from the last two match days, newest first in the value."""
    marks = {}
    today = datetime.now(_KAMPALA).date()
    for offset in (1, 0):
        day = today - timedelta(days=offset)
        payload = _safe_json(
            f"https://site.api.espn.com/apis/site/v2/sports/soccer/{league}/scoreboard?dates={day.strftime('%Y%m%d')}"
        )
        for event in (payload or {}).get("events") or []:
            competition = ((event.get("competitions") or [None])[0]) or {}
            if not _full_time(competition):
                continue
            sides = competition.get("competitors") or []
            ids = {str((side.get("team") or {}).get("id") or "") for side in sides}
            if team_ids and not ids <= set(team_ids):
                continue
            for side in sides:
                team_id = str((side.get("team") or {}).get("id") or "")
                if team_id in team_ids:
                    marks[team_id] = (event.get("date") or "", _result_mark(side, sides))
    return marks


def _table_forms(league, team_ids, afcon=False):
    """Each club's own last five full-time results in this competition."""
    ids = [team_id for team_id in team_ids if team_id]
    if not league or not ids:
        return {}
    today = _scoreboard_marks(league, set(ids))

    def one(team_id):
        dated = _dated_form(league, team_id, set(ids), afcon)
        if team_id in today:
            date, mark = today[team_id]
            dated = [item for item in dated if item[0][:10] != date[:10]]
            dated.append((date, mark))
        dated.sort(key=lambda item: item[0])
        return team_id, [mark for _date, mark in dated[-5:]]

    forms = {}
    with ThreadPoolExecutor(max_workers=min(10, max(len(ids), 1))) as pool:
        for team_id, marks in pool.map(one, ids):
            forms[team_id] = marks
    return forms


def _dated_form(league, team_id, group_ids=None, afcon=False):
    if not league or not team_id:
        return []
    allowed = {str(item) for item in (group_ids or set()) if item}
    try:
        response = requests.get(
            f"https://site.api.espn.com/apis/site/v2/sports/soccer/{league}/teams/{team_id}/schedule",
            headers=_HEADERS,
            timeout=6,
        )
        response.raise_for_status()
        events = response.json().get("events") or []
    except (requests.RequestException, ValueError):
        return []
    played = []
    for event in events:
        competition = ((event.get("competitions") or [None])[0]) or {}
        if not _full_time(competition):
            continue
        label = f"{event.get('name') or ''} {((event.get('season') or {}).get('displayName')) or ''}"
        if afcon and (not _afcon_comp(label) or re.search(r"friendly", label, re.IGNORECASE)):
            continue
        sides = competition.get("competitors") or []
        side_ids = {str((side.get("team") or {}).get("id") or "") for side in sides}
        if allowed and not side_ids <= allowed:
            continue
        mine = next((side for side in sides if str((side.get("team") or {}).get("id")) == str(team_id)), None)
        if mine:
            played.append((event.get("date") or "", _result_mark(mine, sides)))
    return played


def _recent_form(league, team_id, group_ids=None, afcon=False):
    """Results in this table only. An AFCON table ignores friendlies."""
    dated = _dated_form(league, team_id, group_ids, afcon)
    dated.sort(key=lambda item: item[0])
    return [mark for _date, mark in dated[-5:]]


def _stat(entry, key):
    for stat in entry.get("stats") or []:
        if stat.get("name") == key or stat.get("abbreviation") == key:
            return stat.get("displayValue") or ""
    return ""


def _fifa_rankings(text):
    count_match = re.search(r"\btop\s+(\d+)\b", text, re.IGNORECASE)
    named = re.search(r"\branking of\s+(.+)$", text, re.IGNORECASE)
    country = named.group(1).strip() if named else ""
    if country and re.search(r"\btop\s+\d+\b", country, re.IGNORECASE):
        country = ""
    count = min(int(count_match.group(1)), 50) if count_match else (200 if country else 10)
    gender = 2 if re.search(r"\bwomen\b", text, re.IGNORECASE) else 1
    try:
        response = requests.get(
            "https://api.fifa.com/api/v3/fifarankings/rankings/live",
            params={"language": "en", "count": 200, "gender": gender, "sportType": 0},
            headers={**_HEADERS, "Accept": "application/json"},
            timeout=12,
        )
        response.raise_for_status()
        rows = response.json().get("Results") or []
    except (requests.RequestException, ValueError):
        return {"text": "I couldn't read the FIFA rankings just now, so I won't invent the top countries."}
    if not rows:
        return {"text": "The FIFA rankings API returned no teams, so I won't invent the list."}
    published = _fifa_published(gender)
    side = "women's" if gender == 2 else "men's"
    page = (
        "https://inside.fifa.com/fifa-rankings/world-ranking/women"
        if gender == 2
        else "https://inside.fifa.com/fifa-rankings/world-ranking/men"
    )
    source = f"\n\nSource: [FIFA world ranking]({page}), retrieved for this answer."
    if country:
        row = _ranking_row(rows, country)
        if not row:
            return {"text": f"DR Congo is not in the latest FIFA list I could read." if _plain(country) in {"drc", "dr congo"} else f"I couldn't find {country} in the latest FIFA ranking, so I won't invent a place."}
        name, points = _ranking_name(row)
        return {
            "text": (
                f"{name} is {row.get('Rank')} in the current {side} world ranking"
                + (f" dated {published}" if published else "")
                + f", with {points} points.{source}"
            ),
            "focus": {"kind": "ranking", "team": name},
        }
    lines = []
    for row in rows[:count]:
        name, points = _ranking_name(row)
        lines.append(f"{row.get('Rank')}. {name} — {points} points")
    return {
        "text": (
            f"Current {side} world ranking"
            + (f" dated {published}" if published else "")
            + ". This is the list on the official FIFA ranking page.\n"
            + "\n".join(lines)
            + source
        ),
        "focus": {"kind": "ranking"},
    }


def _ranking_name(row):
    names = row.get("TeamName") or []
    name = next((item.get("Description") for item in names if item.get("Description")), "Unknown")
    points = row.get("TotalPoints") or row.get("DecimalTotalPoints") or ""
    try:
        points = f"{float(points):.2f}"
    except (TypeError, ValueError):
        points = str(points)
    return name, points


def _fifa_published(gender):
    """The date of the current list on the official FIFA ranking page."""
    page = (
        "https://inside.fifa.com/fifa-rankings/world-ranking/women"
        if gender == 2
        else "https://inside.fifa.com/fifa-rankings/world-ranking/men"
    )

    def load():
        try:
            response = requests.get(page, headers=_HEADERS, timeout=12)
            response.raise_for_status()
            match = re.search(
                r'"year":"20\d\d","dates":\[\{"id":"[^"]+","iso":"[^"]+","dateText":"[^"]+","matchWindowEndDate":"(\d{4}-\d{2}-\d{2})"',
                response.text,
            )
            return match.group(1) if match else ""
        except (requests.RequestException, ValueError):
            return ""

    return _cached(("fifa-page-date", gender), load) or ""


def _ranking_row(rows, country):
    wanted = _plain(_ALIASES.get(_plain(country), country))
    names = {wanted, _plain(country)}
    if wanted in {"dr congo", "drc"} or _plain(country) == "drc":
        names.update({"congo dr", "dr congo", "congo democratic republic"})
    for row in rows:
        label = _plain(_ranking_name(row)[0])
        if label in names:
            return row
    return None


def _no_rumour(text, focus):
    person = focus.get("person") or _person_name(text)
    player = _player(person) if person else None
    current = f" The current club on record is {player.get('strTeam')}." if player and player.get("strTeam") else ""
    return {"text": "I don't have an official transfer announcement for a next club." + current + " Interest and negotiations would be speculation, and I won't present them as a completed move."}


def _wiki_fact(term):
    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={"action": "query", "prop": "extracts", "explaintext": 1, "titles": term, "format": "json"},
            headers=_HEADERS,
            timeout=12,
        )
        response.raise_for_status()
        pages = (response.json().get("query") or {}).get("pages") or {}
        text = next(iter(pages.values())).get("extract") or ""
    except (requests.RequestException, ValueError, StopIteration):
        return ""
    lowered = text.lower()
    marks = ("won the tournament", "won the final", "in the final", "were the champions", "defeated", "beat ")
    chosen = []
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        sentence_l = sentence.lower()
        if any(mark in sentence_l for mark in marks) and "initially planned" not in sentence_l:
            chosen.append(re.sub(r"\s+", " ", sentence).strip())
        if len(chosen) == 2:
            break
    if not chosen:
        point = -1
        for word in marks:
            found = lowered.find(word)
            if found >= 0 and (point < 0 or found < point):
                point = found
        if point < 0 or not text:
            return ""
        start = text.rfind("\n", 0, point)
        chosen = [re.sub(r"\s+", " ", text[start + 1:point + 220]).strip()]
    window = " ".join(chosen)
    return f"Wikipedia — {term}\n{window}\n\nSource: English Wikipedia, retrieved for this answer."


def _wiki(term, question):
    try:
        from agents.knowledge_agent import wikipedia_summary
    except ImportError:
        return None
    summary = wikipedia_summary(term, question)
    if not summary:
        return None
    return {"text": summary + f"\n\nSource: English Wikipedia, page retrieved for “{term}”."}


def _subject(text):
    text = re.sub(r"['’]s\b", "", text or "")
    cleaned = re.sub(
        r"\b(what|when|who|which|is|are|was|were|will|did|the|next|last|latest|final|match|result|score|of|for|does|do|play|playing|played|win|won|against|vs|versus|today|tomorrow|yesterday|live|fixture|fixtures|upcoming|club|team|time|his|her|happening|football|soccer|matches|they|starters|starting|start|starts|eleven|lineup|player|players|list|squad|roster|give|me|their|most|recently|completed|finished|just|scheduled|show|tell|please|display|see|want|need|can|could|would|should|let|kindly|you|your|our|we|us|i)\b",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    words = [word for word in re.findall(r"[A-Za-z0-9&.']+", cleaned) if word.lower() not in _SKIP and not word.isdigit()]
    return " ".join(words[:4]).strip()


def _person_name(text):
    match = re.search(r"\b([A-Z][a-zA-Z'’-]+(?:\s+[A-Z][a-zA-Z'’-]+){1,3})\b", text)
    if match:
        return match.group(1)
    return _subject(text)


def _get(path, params):
    try:
        response = requests.get(f"{_API}/{path}", params=params, headers=_HEADERS, timeout=12)
        response.raise_for_status()
        return response.json() or {}
    except (requests.RequestException, ValueError):
        return {}


def _national_side(asked, shown):
    """DR Congo and the Republic of the Congo are different teams."""
    left, right = _plain(asked), _plain(shown)
    dr = {"dr congo", "drc", "congo dr"}
    if left in dr or right in dr:
        return left in dr and right in dr
    return left == right


def _espn_pick(name):
    query = _ALIASES.get(_plain(name), name)
    picked = _espn_pick_query(query)
    if picked or _plain(query) == "congo":
        return picked
    near = _near_team(query)
    if near and _plain(near) != _plain(query):
        return _espn_pick_query(near)
    return None


def _espn_pick_query(query):
    try:
        found = requests.get(
            "https://site.web.api.espn.com/apis/common/v3/search",
            params={"query": query, "limit": 5, "type": "team"},
            headers=_HEADERS,
            timeout=12,
        )
        found.raise_for_status()
        items = [
            item for item in (found.json().get("items") or [])
            if item.get("sport") == "soccer" and item.get("id") and item.get("league") and ".w." not in item.get("league")
        ]
    except (requests.RequestException, ValueError):
        return None
    for item in items:
        if _national_side(query, item.get("displayName") or ""):
            return item
    if _plain(query) == "congo":
        return None
    if items:
        return items[0]
    return _espn_pick_from_lists(query)


_NATIONAL_LISTS = ("fifa.world", "caf.nations", "caf.nations_qual", "uefa.nations")
_TEAM_LISTS = {}


def _espn_pick_from_lists(name):
    """National sides often miss the search API. Match the name on the competition lists."""
    wanted = _plain(name)
    if not wanted:
        return None
    for slug in _NATIONAL_LISTS:
        teams = _TEAM_LISTS.get(slug)
        if teams is None:
            try:
                page = requests.get(
                    f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/teams",
                    params={"limit": 300},
                    headers=_HEADERS,
                    timeout=12,
                )
                page.raise_for_status()
                body = page.json()
                teams = ((body.get("sports") or [{}])[0].get("leagues") or [{}])[0].get("teams") or []
            except (requests.RequestException, ValueError, IndexError):
                teams = []
            _TEAM_LISTS[slug] = teams
        for row in teams:
            team = row.get("team") or row
            shown = team.get("displayName") or ""
            if _plain(shown) == wanted or wanted in _plain(shown):
                return {"id": team.get("id"), "league": slug, "displayName": shown}
    return None


def _espn_search(query):
    try:
        found = requests.get(
            "https://site.web.api.espn.com/apis/common/v3/search",
            params={"query": query, "limit": 5, "type": "team"},
            headers=_HEADERS,
            timeout=12,
        )
        found.raise_for_status()
        return [
            item for item in (found.json().get("items") or [])
            if item.get("sport") == "soccer" and item.get("id") and item.get("league") and ".w." not in item.get("league")
        ]
    except (requests.RequestException, ValueError):
        return []


def _espn_items(name):
    query = _ALIASES.get(_plain(name), name)
    items = _espn_search(query)
    if items:
        return items
    near = _near_team(query)
    if near and _plain(near) != _plain(query):
        return _espn_search(near)
    return []


_CLUB_NAMES = []


def _club_names():
    """Club names from the main European leagues, used only to correct a close misspelling."""
    if _CLUB_NAMES:
        return _CLUB_NAMES
    names = []
    for slug in ("eng.1", "eng.2", "esp.1", "ita.1", "ger.1", "fra.1"):
        try:
            page = requests.get(
                f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/teams",
                params={"limit": 50},
                headers=_HEADERS,
                timeout=12,
            )
            page.raise_for_status()
            body = page.json()
            teams = ((body.get("sports") or [{}])[0].get("leagues") or [{}])[0].get("teams") or []
        except (requests.RequestException, ValueError, IndexError):
            teams = []
        for row in teams:
            team = row.get("team") or row
            shown = team.get("displayName") or ""
            if shown:
                names.append(shown)
    for slug in _NATIONAL_LISTS:
        listed = _TEAM_LISTS.get(slug)
        if listed is None:
            _espn_pick_from_lists("uganda")
            listed = _TEAM_LISTS.get(slug) or []
        for row in listed:
            team = row.get("team") or row
            shown = team.get("displayName") or ""
            if shown:
                names.append(shown)
    _CLUB_NAMES.extend(names)
    return _CLUB_NAMES


def _near_team(name):
    """The listed team when the asked name is one close misspelling away."""
    import difflib
    wanted = _plain(name)
    if len(wanted) < 6:
        return ""
    best = ""
    score = 0.0
    for shown in _club_names():
        ratio = difflib.SequenceMatcher(None, wanted, _plain(shown)).ratio()
        if ratio > score:
            best, score = shown, ratio
    if score >= 0.86 and _plain(best) != wanted:
        return best
    return ""


def _world_cup_item(item):
    if not item:
        return None
    return {"id": item.get("id"), "league": "fifa.world", "displayName": item.get("displayName") or ""}


_AFCON_DAY = {}


def _soonest_matchday(slug):
    """The next AFCON date, including matchdays months past the scoreboard window."""
    today = datetime.now(_KAMPALA).date().isoformat()
    soonest = _AFCON_DAY.get("date")
    if not soonest:
        for name in ("Uganda", "Senegal", "Egypt", "Nigeria"):
            team = _team(name)
            event = _next_event(team["id"]) if team else None
            league = _plain((event or {}).get("league") or "")
            when = (event or {}).get("date") or ""
            if when >= today and ("africa" in league or "afcon" in league):
                soonest = when
                break
        if soonest:
            _AFCON_DAY["date"] = soonest
    if not soonest:
        return []
    return _espn_scoreboard(slug, datetime.fromisoformat(soonest).date())


def _espn_schedule(item):
    try:
        page = requests.get(
            f"https://site.api.espn.com/apis/site/v2/sports/soccer/{item['league']}/teams/{item['id']}/schedule",
            headers=_HEADERS,
            timeout=12,
        )
        page.raise_for_status()
        return page.json().get("events") or []
    except (requests.RequestException, ValueError):
        return []


def _read_event(raw, item):
    competition = (raw.get("competitions") or [{}])[0]
    home = next((side for side in competition.get("competitors") or [] if side.get("homeAway") == "home"), {})
    away = next((side for side in competition.get("competitors") or [] if side.get("homeAway") == "away"), {})
    home_name = (home.get("team") or {}).get("displayName") or ""
    away_name = (away.get("team") or {}).get("displayName") or ""
    stamp = (raw.get("date") or "")[:16]
    try:
        kick = datetime.strptime(stamp, "%Y-%m-%dT%H:%M").replace(tzinfo=ZoneInfo("UTC")).astimezone(_KAMPALA)
        date = kick.strftime("%Y-%m-%d")
        clock = kick.strftime("%H:%M")
    except ValueError:
        date, clock = stamp[:10], ""
    status = ((competition.get("status") or {}).get("type") or {}).get("name") or ""
    home_score = _score_value(home.get("score"))
    away_score = _score_value(away.get("score"))
    return {
        "title": f"{home_name} vs {away_name}".strip(),
        "date": date,
        "time": clock,
        "league": item.get("league") or "",
        "venue": (competition.get("venue") or {}).get("fullName") or "",
        "local": "Africa/Kampala" if clock else "",
        "home_score": home_score,
        "away_score": away_score,
        "finished": status == "STATUS_FULL_TIME",
        "score": f"{home_score}–{away_score}" if home_score not in (None, "") and away_score not in (None, "") else "",
        "home_logo": _logo_href(home.get("team") or {}),
        "away_logo": _logo_href(away.get("team") or {}),
        "id": raw.get("id") or "",
        "espn_league": item.get("league") or "",
        "link": f"https://www.espn.com/soccer/team/_/id/{item['id']}",
    }


def _score_value(score):
    if isinstance(score, dict):
        return score.get("displayValue")
    if isinstance(score, list):
        for part in score:
            if isinstance(part, dict) and part.get("displayValue") not in (None, ""):
                return part.get("displayValue")
    if score not in (None, ""):
        return score
    return None


def _last_completed(name):
    finished = []
    seen = set()
    for item in _espn_items(name) + [_world_cup_item(_espn_pick(name))]:
        if not item or not item.get("id") or not item.get("league"):
            continue
        key = (str(item["id"]), item["league"])
        if key in seen:
            continue
        seen.add(key)
        for raw in _espn_schedule(item):
            event = _read_event(raw, item)
            if event.get("finished") and event.get("home_score") not in (None, ""):
                finished.append((event, {"name": item.get("displayName") or name, "league": item.get("league") or ""}))
    if not finished:
        return None
    event, team = max(finished, key=lambda pair: pair[0].get("date") or "")
    return event, team


def _hi(value):
    text = str(value or "").strip()
    return f"⟦{text}⟧" if text else ""


def _as_list(lines):
    if len(lines) > 1:
        return [f"- {line}" for line in lines]
    return lines


def _score_line(event):
    phrase = _result_phrase(event)
    clock = f" at {event['time']} Africa/Kampala" if event.get("time") else ""
    place = f", {event['venue']}" if event.get("venue") else ""
    return f"{phrase[:-1]}{clock}{place}."


def _result_phrase(event):
    home, away = _sides(event.get("title") or "")
    try:
        home_score = int(str(event.get("home_score")).split(".")[0])
        away_score = int(str(event.get("away_score")).split(".")[0])
    except (TypeError, ValueError):
        return f"{event.get('title')} ended on {event.get('date')}."
    when = event.get("date") or "that date"
    if home_score == away_score:
        return f"{_hi(home)} and {_hi(away)} drew {_hi(f'{home_score}–{away_score}')} on {when}."
    if home_score > away_score:
        winner, loser, winner_score, loser_score = home, away, home_score, away_score
    else:
        winner, loser, winner_score, loser_score = away, home, away_score, home_score
    score = _hi(f"{winner_score}–{loser_score}")
    reverse = _hi(f"{loser_score}–{winner_score}")
    patterns = [
        f"{_hi(winner)} defeated {_hi(loser)} {score} on {when}.",
        f"{_hi(loser)} was defeated by {_hi(winner)} {reverse} on {when}.",
        f"{_hi(winner)} won {score} against {_hi(loser)} on {when}.",
        f"{_hi(loser)} lost {reverse} to {_hi(winner)} on {when}.",
    ]
    return random.choice(patterns)


def _club_key(name):
    text = re.sub(r"[^a-z0-9 ]+", " ", _plain(name))
    text = re.sub(r"\b(fc|sc|ac|cf|sv)\b", " ", text)
    text = re.sub(r"\b\d+\b", " ", text)
    return re.sub(r"\s+", " ", text).strip()


_BADGE_QUERY = {
    "congo dr": "DR Congo",
    "dr congo": "DR Congo",
    "drc": "DR Congo",
}


def _team_badge(name):
    """The club crest published for this team name."""
    query = _BADGE_QUERY.get(_club_key(name), name)
    key = _club_key(query)
    if not key:
        return ""
    if key in _BADGES:
        return _BADGES[key]
    badge = ""
    queries = [query]
    if key != _plain(query):
        queries.append(key)
    exact = ""
    loose = ""
    for attempt in queries:
        for team in _get("searchteams.php", {"t": attempt}).get("teams") or []:
            if (team.get("strSport") or "Soccer") not in {"Soccer", "Football", ""}:
                continue
            listed = _club_key(team.get("strTeam") or "")
            picture = team.get("strBadge") or team.get("strTeamBadge") or ""
            if not picture.startswith("https://"):
                continue
            if listed == key:
                exact = picture
                break
            if not loose and (key in listed or (listed in key and " dr" not in f" {key} ")):
                loose = picture
        if exact:
            break
    _BADGES[key] = exact or loose
    return _BADGES[key]


def _logo_href(team):
    if not isinstance(team, dict):
        return ""
    logo = team.get("logo") or ""
    if isinstance(logo, str) and logo.startswith("https://"):
        return logo
    for mark in team.get("logos") or []:
        href = (mark or {}).get("href") or ""
        if str(href).startswith("https://"):
            return href
    return ""


def _crest(name, src=""):
    picture = src if str(src).startswith("https://") else _team_badge(name)
    if not picture:
        return ""
    return f" ![{name}]({picture.replace(')', '%29')})"


def _sides(title):
    parts = re.split(r"\s+vs\s+", title, maxsplit=1, flags=re.IGNORECASE)
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip()
    return title, "the opponent"


def _espn_player(name):
    """(display name, club) for a footballer, from the free ESPN player search."""
    try:
        found = requests.get(
            "https://site.web.api.espn.com/apis/common/v3/search",
            params={"query": name, "limit": 5, "type": "player"},
            headers=_HEADERS,
            timeout=12,
        )
        found.raise_for_status()
        items = [item for item in (found.json().get("items") or []) if item.get("sport") == "soccer"]
    except (requests.RequestException, ValueError):
        return None
    wanted = _plain(name)
    items.sort(key=lambda item: 0 if wanted in _plain(item.get("displayName") or "") else 1)
    for item in items:
        for link in item.get("teamRelationships") or []:
            club = ((link.get("core") or {}).get("displayName") or "").strip()
            if club:
                return item.get("displayName") or name, club
    return None


def _next_fixture(name):
    """Prefer the free ESPN schedule, then TheSportsDB if ESPN has no team."""
    espn = _espn_next(name)
    if espn:
        return espn
    team = _team(_subject(name) or name)
    if not team:
        return None
    event = _next_event(team["id"])
    if not event:
        return None
    return event, team


def _espn_next(name, league_slug=""):
    item = _espn_pick(name)
    if not item:
        return None
    query = _ALIASES.get(_plain(name), name)
    slug = league_slug or item["league"]
    try:
        page = requests.get(
            f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/teams/{item['id']}",
            headers=_HEADERS,
            timeout=12,
        )
        page.raise_for_status()
        team_body = (page.json().get("team") or {})
        raw = (team_body.get("nextEvent") or [None])[0]
    except (requests.RequestException, ValueError):
        return None
    if not raw:
        return _espn_dated(query, latest=False)
    competition = (raw.get("competitions") or [{}])[0]
    names = [((side.get("team") or {}).get("displayName") or "") for side in competition.get("competitors") or []]
    home = next((side for side in competition.get("competitors") or [] if side.get("homeAway") == "home"), {})
    away = next((side for side in competition.get("competitors") or [] if side.get("homeAway") == "away"), {})
    home_name = (home.get("team") or {}).get("displayName") or ""
    away_name = (away.get("team") or {}).get("displayName") or ""
    title = f"{home_name} vs {away_name}".strip()
    stamp = (raw.get("date") or "")[:16]
    try:
        kick = datetime.strptime(stamp, "%Y-%m-%dT%H:%M").replace(tzinfo=ZoneInfo("UTC")).astimezone(_KAMPALA)
        date = kick.strftime("%Y-%m-%d")
        clock = kick.strftime("%H:%M")
        local = kick.strftime("%H:%M Africa/Kampala")
    except ValueError:
        date, clock, local = stamp[:10], "", ""
    league_body = raw.get("league") if isinstance(raw.get("league"), dict) else {}
    league = league_body.get("name") or item.get("league") or ""
    event = {
        "title": title,
        "date": date,
        "time": clock,
        "league": league,
        "home": None,
        "away": None,
        "status": ((competition.get("status") or {}).get("type") or {}).get("state") or "",
        "venue": (competition.get("venue") or {}).get("fullName") or "",
        "local": "Africa/Kampala" if local else "",
        "link": f"https://www.espn.com/soccer/team/_/id/{item['id']}",
        "id": raw.get("id") or "",
        "espn_league": item.get("league") or "",
        "home_logo": _logo_href(home.get("team") or {}),
        "away_logo": _logo_href(away.get("team") or {}),
        "names": [part for part in names if part],
    }
    team = {"name": item.get("displayName") or query, "league": league}
    return event, team


def _matching_news(event, team):
    del event
    names = {_plain(team["name"]), _plain(_ALIASES.get(_plain(team["name"]), ""))}
    names.add("dr congo" if "congo" in _plain(team["name"]) else "")
    names.discard("")
    try:
        page = requests.get(
            "https://site.web.api.espn.com/apis/search/v2",
            params={"query": team["name"], "limit": 3, "type": "article"},
            headers=_HEADERS,
            timeout=12,
        )
        page.raise_for_status()
        results = page.json().get("results") or []
        articles = results[0].get("contents") if results else []
    except (requests.RequestException, ValueError, IndexError):
        return None
    for article in articles or []:
        headline = article.get("displayName") or ""
        if any(name in _plain(headline) for name in names):
            url = ((article.get("link") or {}).get("web") or "")
            if url:
                return {"headline": headline, "published": article.get("date") or "", "url": url}
    return None


def _fixture_source(event):
    return "Source: [ESPN soccer](https://www.espn.com/soccer/), retrieved for this answer."


def _team(name):
    asked = _plain(name)
    name = _ALIASES.get(asked, name)
    for attempt in (name, " ".join(name.split()[:2])):
        teams = _get("searchteams.php", {"t": attempt}).get("teams") or []
        if teams and teams[0].get("idTeam"):
            team = teams[0]
            listed = team.get("strTeam") or attempt
            if asked in _ALIASES or _plain(listed) == asked or asked in _plain(listed):
                return {"id": team["idTeam"], "name": listed, "league": team.get("strLeague") or ""}
    return None


_BADGES = {}


def _plain(value):
    text = unicodedata.normalize("NFKD", value or "")
    return "".join(char for char in text if not unicodedata.combining(char)).lower()


def _player(name):
    players = _get("searchplayers.php", {"p": name}).get("player") or []
    if not players:
        return None
    wanted = _plain(name)
    exact = [player for player in players if _plain(player.get("strPlayer") or "") == wanted]
    if exact:
        return exact[0]
    if len(wanted.split()) < 2:
        return None
    for player in players:
        if wanted and wanted in _plain(player.get("strPlayer") or ""):
            return player
    return None


def _next_event(team_id):
    events = _get("eventsnext.php", {"id": team_id}).get("events") or []
    return _event(events[0]) if events else None


def _last_event(team_id):
    events = _get("eventslast.php", {"id": team_id}).get("results") or []
    return _event(events[0]) if events else None


def _event(raw):
    timestamp = raw.get("strTimestamp") or ""
    return {
        "title": raw.get("strEvent") or "",
        "date": raw.get("dateEvent") or "",
        "time": (raw.get("strTime") or "")[:5],
        "league": raw.get("strLeague") or "",
        "home": raw.get("intHomeScore"),
        "away": raw.get("intAwayScore"),
        "status": raw.get("strStatus") or "",
        "venue": raw.get("strVenue") or "",
        "local": _kampala_clock(timestamp),
    }


def _event_line(event, result=False):
    when = event["date"] or "an unpublished date"
    home, away = _sides(event.get("title") or "")
    if away and away != "the opponent":
        names = f"{_hi(home)}{_crest(home, event.get('home_logo'))} vs{_crest(away, event.get('away_logo'))} {_hi(away)}"
    else:
        names = _hi(event.get("title"))
    clock = f" at {_hi(event['time'])}" if event.get("time") else ""
    local = f" ({_hi(event['local'])})" if event.get("local") else ""
    league = f", {event['league']}" if event.get("league") else ""
    venue = f", {event['venue']}" if event.get("venue") else ""
    if result and event.get("home") not in (None, "") and event.get("away") not in (None, ""):
        return f"{names} finished {_hi(str(event['home']) + '–' + str(event['away']))} on {when}{league}."
    if result:
        return f"The sports database lists {names} on {when}, but it has no score. I won't invent one."
    return f"{names} is listed for {when}{clock}{local}{league}{venue}."


def _kampala_clock(timestamp):
    try:
        raw = datetime.strptime(timestamp[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=ZoneInfo("UTC"))
    except ValueError:
        return ""
    return raw.astimezone(_KAMPALA).strftime("%H:%M Africa/Kampala")


def _age(date_text):
    try:
        born = datetime.strptime(date_text[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
    today = datetime.now(_KAMPALA).date()
    years = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    return years if years >= 0 else None


def _is_today(date_text):
    try:
        day = datetime.strptime(date_text, "%Y-%m-%d").date()
    except ValueError:
        return False
    return day == datetime.now(_KAMPALA).date()


def _directory(text):
    lowered = (text or "").lower()
    for mark, label, url in _SPORT_SITE:
        if mark in lowered:
            return f"The official record is kept by [{label}]({url})."
    return "The official record is kept by [FIFA](https://www.fifa.com/) for football and the federation for other sports."


def _source_line(event, team):
    return "Source: TheSportsDB team schedule, retrieved for this answer. " + _directory((event.get("league") or "") + " " + (team.get("league") or ""))
