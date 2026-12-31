"""Keeps the name of the person a hearing is about out of everything that goes to an outside provider.

The rule of the owner is firm: the text goes out, the name never does. Each form of the name becomes a stand-in such as [EMPLOYEE_1], and
the key stays here. This errs on the side of replacing too much, and looks again until nothing that resembles the name is left."""

from __future__ import annotations

import html
import re
import unicodedata
from typing import Any

from . import redaction

TITLES = {"mr", "mrs", "ms", "miss", "mx", "dr", "prof", "sir", "dame"}
PARTICLES = {"de", "da", "di", "du", "van", "von", "der", "den", "la", "le", "al", "el", "bin", "ibn", "of", "the"}
# Written without dots these are ordinary abbreviations. With dots, or beside the surname, they are replaced all the same.
ABBREVIATIONS = {"HR", "IT", "PM", "AM", "UK", "EU", "PC", "CV", "TV", "ID", "OK", "GP", "PA", "MD", "NI", "RE", "PS", "NB", "VS", "ET", "MS", "DR", "MR", "OH"}
NICKNAMES = [set(x.split()) for x in (
    "alexander alexandra alex al sandy lex sasha", "andrew andy drew", "anthony antony tony ant", "benjamin ben benny", "catherine katherine kathryn catharine cath cathy kate katie kathy kat kit", "charles charlotte charlie chas chuck lottie",
    "christopher christine christina christian chris kris tina chrissie", "daniel danielle dan danny dani", "david dave davey davy", "deborah debra deb debbie", "donald don donny", "edward ed eddie ted teddy ned", "elizabeth elisabeth liz lizzie beth betty eliza libby lisa",
    "emily emma em", "frances francis fran frank frankie", "frederick fred freddie", "gabriel gabrielle gabe gabby", "geoffrey jeffrey geoff jeff", "george georgina georgia georgie", "gerald gerard gerry jerry", "gillian jill gill", "gregory greg gregg", "harold henry harry hal hank",
    "isabel isabella isobel bella izzy issy", "jacob jake", "jacqueline jackie jacqui", "james jim jimmy jamie", "janet jan", "jennifer jen jenny jenni", "jessica jess jessie", "john jonathan jonathon jon johnny jack", "joseph josephine joe joey jo josie", "joshua josh", "judith judy",
    "kenneth ken kenny", "kimberley kimberly kim", "lawrence laurence larry laurie", "leonard leo len lenny", "lewis louis louise lou lew", "margaret maggie meg peggy marge margie", "matthew matt matty", "michael michelle mike mick mickey micky mikey shell", "mohammed muhammad mohamed mohammad mo", "nathan nathaniel nate nat",
    "nicholas nicola nicole nick nicky nikki", "oliver olivia ollie olly liv", "pamela pam", "patricia patrick pat paddy patsy tricia trish", "peter pete", "philip phillip phil", "rebecca becky becca bex", "raymond ray", "richard rick ricky dick rich richie", "robert roberta rob robbie bob bobby bert", "ronald ron ronnie",
    "samuel samantha sam sammy", "stephen steven stephanie steve steph stevie", "stuart stewart stu", "susan suzanne susanna sue suzie susie", "terence terrence theresa teresa terry tess", "thomas tom tommy", "timothy tim timmy", "valerie val", "victoria victor vicky vikki vic tori", "vincent vince vinny", "william will bill billy willy liam", "zachary zack zak zac",
)]  # fmt: skip
MONTHS = {"january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}
BEFORE_DATE = {"in", "of", "on", "during", "since", "until", "till", "by", "from", "last", "next", "early", "late", "mid", "end", "before", "after", "and", "to", "every", "each"}
INVISIBLE = {0x00AD, 0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF}
LOOKS = str.maketrans({"0": "o", "1": "l", "|": "l", "5": "s", "8": "b", "3": "e", "4": "a", "@": "a", "$": "s", "!": "i"})
WORD = re.compile(r"[^\W_](?:[^\W_]|['’|!$@](?=[^\W_]))*")
FILE = re.compile(r"[_@/\\]|\.\w{2,4}\b|[a-z][A-Z]|\d")
TOKEN = re.compile(r"\[[A-Z_]+_\d+\]")


def fold(text: str) -> tuple[str, list[int]]:
    """Without accents, joined letters and invisible signs, and where each letter stood."""
    out, at = [], []
    for i, ch in enumerate(text):
        if ord(ch) in INVISIBLE:
            continue
        for c in unicodedata.normalize("NFKD", ch):
            if not unicodedata.combining(c):
                out.append(c if len(c.lower()) == 1 else " ")
                at.append(i)
    return "".join(out), at


def _far(a: str, b: str, most: int) -> bool:
    """Whether more than ``most`` letters were changed, added, lost or swapped."""
    if abs(len(a) - len(b)) > most:
        return True
    before: list[int] = []
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        new = [i]
        for j, y in enumerate(b, 1):
            n = min(row[j] + 1, new[j - 1] + 1, row[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                n = min(n, before[j - 2] + 1)
            new.append(n)
        before, row = row, new
    return row[-1] > most


class Guard:
    """Finds one or more people by every form of their name that can be foreseen."""

    def __init__(self, names: list[str]):
        self.first: set[str] = set()
        self.last: set[str] = set()
        letters: set[str] = set()
        short: set[str] = set()
        for name in names:
            words = [w.replace("'", "") for w in re.findall(r"[^\W\d_]+(?:'[^\W\d_]+)*", fold(name.replace("’", "'"))[0].lower())]
            words = [w for w in words if w not in TITLES]
            if not words:
                continue
            single = len(words) == 1
            given, family = (words, []) if single else (words[:-1], words[-1:])
            if "-" in name and len(words) > 2:  # Both halves of a double name count as a surname.
                family = words[-2:]
                given = words[:-2]
            self.last |= {w for w in family if len(w) > 1}
            for w in given:
                if len(w) > 1 and w not in PARTICLES:
                    self.first |= {w}.union(*(g for g in NICKNAMES if w in g))
            if not single:
                letters |= {w[0] for w in given}
                a = [w[0].upper() for w in given if w not in PARTICLES] or [given[0][0].upper()]
                z = family[-1][0].upper()
                short |= {"".join([*a, z]), a[0] + z}
        self.words = self.first | self.last
        self.display = next((n.strip() for n in names if n.strip()), "")
        self.initials = [re.compile(r"(?<![^\W_])" + r"\.?\s?".join(x) + r"\.?(?![^\W_])") for x in short]
        self.plain = short & ABBREVIATIONS
        if not self.words:
            self.full = None
            return
        any_ = "|".join(self._letters(w) for w in sorted(self.words, key=len, reverse=True))
        one = f"[{''.join(sorted(letters))}]" if letters else r"(?!)"
        self.full = re.compile(rf"(?<![a-z])(?:{one}[\s._\-]{{0,3}}){{0,3}}(?:{any_})(?:[\s,._\-]{{0,3}}(?:{any_}|{one}(?![a-z])\.?))*s?(?![a-z])")
        ends = "".join(sorted({w[0] for w in self.last})) or None
        self.titled = re.compile(rf"(?<![a-z])(?:mr|mrs|ms|miss|mx|dr)\.?\s+[{ends}](?![a-z'’])\.?") if ends else None

    @staticmethod
    def _letters(w: str) -> str:
        """The letters of a word, also when it is broken over a line, spaced out or has an apostrophe."""
        gap = r"[^a-z0-9\[\]]{0,3}" if len(w) >= 5 else r"(?:-\s*|['’])?"
        spaced = r"[\s._*\-]{1,3}".join(w)
        return gap.join(w) + (f"|{spaced}" if 3 <= len(w) < 5 else "")

    def spans(self, text: str) -> list[tuple[int, int, bool]]:
        """Where the name stands, and whether it is surely the name or only resembles it, such as a misspelling from a scan."""
        if self.full is None:
            return []
        cased, at = fold(text)
        low = cased.lower()
        hits: list[tuple[int, int, bool]] = [(x.start(), x.end(), True) for x in self.full.finditer(low)]
        for p in [self.titled] if self.titled else []:
            hits += [(x.start(), x.end(), True) for x in p.finditer(low)]
        for p in self.initials:
            hits += [(x.start(), x.end(), True) for x in p.finditer(cased) if x.group(0) not in self.plain]
        for x in re.finditer(r"\S+", cased):  # File names, user names and links.
            if not TOKEN.search(x.group(0)) and FILE.search(x.group(0)) and any(len(w) >= 4 and w in x.group(0).lower() for w in self.words):
                hits.append((x.start(), x.end(), False))
        exact = [(a, b) for a, b, _ in hits]
        words = list(WORD.finditer(cased))
        for n, x in enumerate(words):
            if any(a < x.end() and x.start() < b for a, b in exact) or (x.start() and cased[x.start() - 1] in "[_") or cased[x.end() : x.end() + 1] == "_":
                continue
            word = re.sub(r"['’]s?$", "", x.group(0)).replace("'", "").replace("’", "")
            plain = word.lower().translate(LOOKS)
            if len(plain) < 3 or self._date(cased, words, n):
                continue
            if self._near(plain) or self._near(plain.replace("rn", "m")) or self._near(plain.replace("vv", "w")):
                hits.append((x.start(), x.end(), False))
        out: list[tuple[int, int, bool]] = []
        for a, b, sure in sorted(hits):
            if out and a < out[-1][1]:
                out[-1] = (out[-1][0], max(b, out[-1][1]), out[-1][2] or sure)
            else:
                out.append((a, b, sure))
        return [(at[a], at[b - 1] + 1, sure) for a, b, sure in out]

    def _near(self, word: str) -> bool:
        for w in self.words:
            if word == w or (len(w) >= (4 if w in self.last else 5) and not _far(word, w, 2 if len(w) >= 8 else 1)):
                return True
            if len(w) >= 5 and w in self.last and word != w and (word.startswith(w) or word.endswith(w)):
                return True
        return False

    @staticmethod
    def _date(text: str, words: list[re.Match[str]], n: int) -> bool:
        """A month or a day in a date, and not somebody called March."""
        if words[n].group(0).lower() not in MONTHS:
            return False
        near = [words[i].group(0).lower() for i in (n - 1, n + 1) if 0 <= i < len(words)]
        return any(c.isdigit() for w in near for c in w) or (n > 0 and words[n - 1].group(0).lower() in BEFORE_DATE)

    def found(self, text: str) -> bool:
        """The last look, at text in which every name was replaced already. In doubt, yes."""
        return self.full is None or bool(self.spans(TOKEN.sub(" ~ ", html.unescape(text))))


class Hider(redaction.Redactor):
    """Everything that ``Redactor`` replaces, and before that every form of the person's own name."""

    def __init__(self, subject: list[str], names: list[tuple[str, str]]):
        super().__init__(names, strict=True)
        self.guard = Guard(subject)

    def __call__(self, text: str) -> str:
        return self.again(super().__call__(self.again(text)))

    def again(self, text: str) -> str:
        """Replace until nothing is left. Every round takes letters away, so this ends."""
        while found := self.guard.spans(text):
            out, end = [], 0
            for a, b, sure in found:
                token = self.token("EMPLOYEE", self.guard.display) if sure else self.token("NAME", text[a:b])
                self.forms[token].add(text[a:b])
                out += [text[end:a], token]
                end = b
            text = "".join([*out, text[end:]])
        return text

    def original(self, quote: str, text: str) -> str:
        """The words of the document that a quotation with replaced names stands for."""
        parts = re.split(r"(\[[A-Z_]+_\d+\])", html.unescape(quote).strip())
        find = ""
        for p in parts:
            if p in self.forms:
                find += "(?:" + "|".join(re.escape(f) for f in sorted(self.forms[p], key=len, reverse=True)) + ")"
            else:
                words = [re.sub(r"['’‘]", "['’‘]", re.sub(r"[\"“”]", '["“”]', re.escape(w))) for w in p.split()]
                find += (r"\s+" if p[:1].isspace() else "") + r"\s+".join(words) + (r"\s+" if p[-1:].isspace() and words else "")
        hit = re.search(find, text, re.I) if find else None
        return hit.group(0) if hit else redaction.restore(quote, self.map)


def restore(value: Any, hider: Hider, texts: dict[str, str]) -> Any:
    """Put the names back: exactly as they stood in a quotation, and in full everywhere else."""
    if isinstance(value, list):
        return [restore(v, hider, texts) for v in value]
    if not isinstance(value, dict):
        return redaction.restore_all(value, hider.map)
    out = {}
    for k, v in value.items():
        ref = value.get("ref" + k[5:]) if k.startswith("quote") else None
        source = texts.get(str(ref).strip("[] ")) if ref else None
        out[k] = hider.original(v, source) if source is not None and isinstance(v, str) else restore(v, hider, texts)
    return out
