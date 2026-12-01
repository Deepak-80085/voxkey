"""Turn a spoken sentence into a command. Pure rules: no Windows calls, no I/O."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher, get_close_matches

THRESHOLD = 0.65  # name similarity needed ("slab" -> Slack is 0.67, "slate" is 0.6)
PERSON_THRESHOLD = 0.8
AMBIGUOUS = "ambiguous"  # Command.account markers: the caller shows an error note
UNKNOWN = "unknown"

BUILTIN_SITES = {
    "YouTube": "https://www.youtube.com",
    "YouTube Music": "https://music.youtube.com",
    "GitHub": "https://github.com",
    "Gmail": "https://mail.google.com",
    "Google Meet": "https://meet.google.com",
}
APPS = ("Slack", "T3 Code", "Claude", "ChatGPT", "WhatsApp", "Chrome", "Terminal")
_SEARCHABLE = {"slack", "whatsapp", "t3 code"}
_KEYWORDS = {"channel", "chat", "thread"}
_FILLER = {"the", "a", "an", "app", "application", "desktop"}
_ACCOUNT_FILLER = {"in", "on", "at", "of", "and", "again", "account", "profile", "chrome", "open"}
_FOLDER_BREAK = {"in", "on", "at", "to", "and", "folder", "directory"}
_PHRASE_EDGE = {"in", "on", "at", "and"}
_FOLDER_FILLER = _FOLDER_BREAK | {"open", "the", "a", "my", "terminal", "claude", "code"}


@dataclass(frozen=True)
class Known:
    """What the user has set up. Lowercase keys in orgs; accounts are emails."""
    apps: tuple[str, ...] = APPS
    sites: dict[str, str] = field(default_factory=lambda: dict(BUILTIN_SITES))
    accounts: tuple[str, ...] = ()
    self_name: str = ""
    default_account: str = ""  # used for "my account" / "<self> account" with no org word
    orgs: dict[str, str] = field(default_factory=dict)  # spoken word -> email domain
    workspaces: tuple[str, ...] = ()  # Slack workspace names


@dataclass(frozen=True)
class Command:
    kind: str  # "app" | "search" | "site" | "terminal" | "close" | "sleep"
    name: str = ""
    target: str = ""
    workspace: str = ""
    url: str = ""
    account: str | None = None  # email, AMBIGUOUS, UNKNOWN, or None (no account spoken)
    drive: str = ""
    words: tuple[str, ...] = ()
    phrase: str = field(default="", compare=False)  # all folder words joined, to try as one name ("to do" -> todo)
    run_claude: bool = False
    heard: str = field(default="", compare=False)  # the account words, for the "Account not clear" note


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.casefold())


def _who(email: str) -> str:
    return re.split(r"[^a-z]", email.casefold(), maxsplit=1)[0]


def _account(words: list[str], known: Known) -> str | None:
    me = org = person = extra = None
    self_name = known.self_name.casefold()
    persons = sorted({_who(a) for a in known.accounts} | {self_name})
    for word in words:
        if word in _ACCOUNT_FILLER:
            continue
        if word == "my":
            me = True
        elif close := get_close_matches(word, list(known.orgs), 1, THRESHOLD):
            org = known.orgs[close[0]]
        elif close := get_close_matches(word, persons, 1, PERSON_THRESHOLD):
            person = close[0]
        else:
            extra = True
    if not (me or org or person):
        return UNKNOWN if extra else None
    person = person or self_name
    if org is None and person == self_name and known.default_account:
        return known.default_account
    found = [a for a in known.accounts
             if _who(a) == person and (org is None or a.casefold().endswith("@" + org))]
    return found[0] if len(found) == 1 else UNKNOWN if not found else AMBIGUOUS


def _terminal(text: str, run: bool) -> Command:
    drive, words, phrases = "", [], []
    for part in re.split(r"[,;.]", text):
        tokens = _tokens(re.sub(r"\b(which|that) is\b", " ", part, flags=re.I))  # "voxkey which is in the E drive"
        if "run" in tokens:
            run = run or "claude" in tokens
            tokens = tokens[:tokens.index("run")]
        for i, token in enumerate(tokens):
            if token == "drive" and i and len(tokens[i - 1]) == 1:
                drive = tokens[i - 1]
                tokens[i - 1:i + 1] = ["", ""]
            elif re.fullmatch(r"[a-z]drive", token):
                drive, tokens[i] = token[0], ""
        spoken = [t for t in tokens if t and t not in ("folder", "directory")]
        while spoken and (spoken[0] in _PHRASE_EDGE or spoken[0] in _FOLDER_FILLER - _FOLDER_BREAK):
            spoken.pop(0)
        while spoken and (spoken[-1] in _PHRASE_EDGE or spoken[-1] == "the"):
            spoken.pop()
        phrases += spoken
        phrase = [[]]  # "clients folder in AI interview" (no commas heard) is two folder words
        for token in tokens:
            if token in _FOLDER_BREAK:
                phrase.append([])
            elif token and token not in _FOLDER_FILLER:
                phrase[-1].append(token)
        words += [" ".join(p) for p in phrase if p]
    return Command("terminal", "Terminal", drive=drive, words=tuple(words), phrase=" ".join(phrases), run_claude=run)


_CONNECT = {"in", "on", "at", ","}
_STRONG = 0.85  # below this a name must share its first letter and stand alone ("open slab")


def _skip(tokens: list[str]) -> list[str]:
    n = 0
    while n < len(tokens) and tokens[n] in _FILLER | {"my"}:
        n += 1
    return tokens[n:]


def _head(tokens: list[str], names) -> tuple[float, str, int] | None:
    """Best name at the very start of tokens: (score, name, token count)."""
    best = None
    for name in names:
        words = _skip(_tokens(name))  # the sentence is matched after _skip, so "My Drive" is matched as "drive"
        if not words:  # no a-z/0-9 at all ("ÉÉ"): an empty name would match anything
            continue
        score = SequenceMatcher(None, " ".join(tokens[:len(words)]), " ".join(words)).ratio()
        if score >= THRESHOLD and (best is None or (score, len(words)) > best[:1] + best[2:]):
            best = (score, name, len(words))
    return best


def _known_word(word: str, known: Known) -> bool:
    persons = [_who(a) for a in known.accounts] + [known.self_name.casefold()]
    return (word in ("my", "account", "profile") or bool(get_close_matches(word, list(known.orgs), 1, THRESHOLD))
            or bool(get_close_matches(word, persons, 1, PERSON_THRESHOLD))
            or bool(get_close_matches(word, list(known.workspaces), 1, THRESHOLD)))


def parse(text: str, known: Known) -> Command | None:
    """A Command only when the whole sentence is "open NAME [in/on/at ...]"; None means type it as today."""
    # Whisper hears "Claude Code" as "cloud code" / "plot code" (measured on a real clip)
    text = re.sub(r"^(\W*open\W+(?:(?:the|a|an|my)\W+)*)(?:cloud|plot)\s+code\b", r"\1Claude Code", text, flags=re.I)
    toks = re.findall(r"[a-z0-9]+|,", text.casefold())
    raw = [t for t in toks if t != ","]
    if re.fullmatch(r"(?:(?:put|make) (?:(?:my|the) )?(?:pc|p c|computer|laptop) (?:to )?sleep|(?:turn on )?sleep mode)", " ".join(raw)):
        return Command("sleep")
    if raw[:1] == ["close"]:  # whole sentence "close [the] NAME [app]"; never a browser or terminal window
        rest = _skip(toks[1:])
        head = _head(rest, [a for a in known.apps if a.casefold() not in ("chrome", "terminal")])
        if head and not _skip(rest[head[2]:]) and (head[0] >= _STRONG or rest[0][0] == _skip(_tokens(head[1]))[0][0]):
            return Command("close", head[1])
        return None
    if not raw or raw[0] != "open":
        return None
    rest = _skip(toks[1:])
    names = [*known.apps, "Claude Code", *known.sites]
    target, pre = "", []
    head = _head(rest, names)
    if head:
        after = _skip(rest[head[2]:])
        if after[:1] and after[0] in _KEYWORDS and after[1:2] == ["in"]:
            head = None  # "open the github channel in Slack": GitHub is the channel, not the app
    if head is None:  # "open [the] <1-4 words> channel in [workspace] NAME"
        k = next((i for i, t in enumerate(rest[:5]) if t in _KEYWORDS), 0)
        if not k or "open" in rest[:k] or rest[k + 1:k + 2] != ["in"]:
            return None
        target, after = " ".join(rest[:k]), _skip(rest[k + 2:])
        for j in range(3):
            if j and not get_close_matches(after[j - 1], list(known.workspaces), 1, THRESHOLD):
                return None
            if head := _head(_skip(after[j:]), names):
                pre, rest = after[:j], _skip(after[j:])
                break
        if head is None:
            return None
    score, name, length = head
    lower = name.casefold()
    tail = _skip(rest[length:])
    if score < _STRONG and (tail or target or rest[0][0] != _skip(_tokens(name))[0][0]):
        return None
    if lower in ("claude code", "terminal"):
        if tail and tail[0] not in _CONNECT:
            return None
        return _terminal(text, lower == "claude code" or ("run" in raw and "claude" in raw))
    if tail[:2] == ["and", "open"]:  # "open WhatsApp and open the X chat"
        more = _skip(tail[2:])
        k = next((i for i, t in enumerate(more[:5]) if t in _KEYWORDS), 0)
        if target or lower not in _SEARCHABLE or not k or k != len(more) - 1:
            return None
        return Command("search", name, target=" ".join(w for w in more[:k] if w != "s"))  # "Puneet's" -> puneet s -> puneet
    if tail and (tail[0] not in _CONNECT or not any(_known_word(t, known) for t in tail)):
        return None
    words = [t for t in pre + tail if t != ","]
    if name in known.sites and lower not in {a.casefold() for a in (*known.apps, "Claude Code")}:  # apps win
        return Command("site", name, url=known.sites[name], account=_account(words, known), heard=" ".join(words))
    if target and lower in _SEARCHABLE:
        close = [w for r in words for w in get_close_matches(r, known.workspaces, 1, THRESHOLD)]
        return Command("search", name, target=target, workspace=close[0] if lower == "slack" and close else "")
    return Command("app", name)
