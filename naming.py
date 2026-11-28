"""Which name reads like the original: dictionary words, family words, copy marks."""

import os
import re

DICT_PATHS = ("/usr/share/dict/words", "/usr/dict/words")
_words = None


def dictionary():
    """Lowercased English words of 3+ letters, loaded once."""
    global _words
    if _words is None:
        _words = set()
        for p in DICT_PATHS:
            try:
                with open(p, encoding="utf-8", errors="ignore") as f:
                    _words = {w.strip().lower() for w in f if len(w.strip()) >= 3}
                break
            except OSError:
                continue
        # words the system dictionary lacks but filenames are full of, plus the
        # short function words that make a name read like a phrase
        _words |= {"mom", "dad", "son", "sis", "bro", "pic", "pics", "vid", "vids",
                   "clip", "clips", "part", "final", "draft", "scan", "new",
                   "old", "backup", "photo", "video", "screenshot", "invoice", "resume",
                   "my", "me", "we", "he", "it", "is", "in", "on", "at", "to", "of",
                   "by", "up", "an", "as", "be", "do", "go", "no", "so", "or", "if"}
    return _words


def wordbreak(token):
    """Fraction of `token` that can be covered by dictionary words.
    'momson' -> 1.0 (mom+son), 'bombshell' -> 1.0, 'a7f3c9d2' -> 0.0
    """
    t = token.lower()
    n = len(t)
    if n < 2:
        return 0.0
    words = dictionary()
    # best[i] = most characters coverable in t[:i]
    best = [0] * (n + 1)
    for i in range(1, n + 1):
        best[i] = best[i - 1]                      # leave t[i-1] uncovered
        for j in range(max(0, i - 20), i - 1):     # words of length 2..20
            if t[j:i] in words:
                best[i] = max(best[i], best[j] + (i - j))
    return best[n] / n


# Kinship and household words. A name built around these is a description someone
# wrote on purpose, so it outranks an equally "English" but generic name.
KIN = {"mom", "mum", "mommy", "mother", "dad", "daddy", "father", "parents",
       "bro", "brother", "sis", "sister", "sibling", "son", "daughter", "kid",
       "kids", "child", "children", "baby", "twins", "aunt", "auntie", "uncle",
       "cousin", "niece", "nephew", "grandma", "grandpa", "granny", "grandad",
       "grandmother", "grandfather", "nana", "papa", "wife", "husband", "spouse",
       "family", "familia", "home", "reunion", "wedding", "birthday", "anniversary",
       "holiday", "christmas", "thanksgiving", "dinner", "lunch", "picnic"}

# Names that are pure machine output: whatever else they contain, they score 0
# and lose to any other candidate. Add your own patterns here.
JUNK = [
    re.compile(r"TG\s*-\s*\[\s*@\S+\s*\]"),      # "TG - [ @Van_Vault ] 2060"
    re.compile(r"^\s*@\w+"),                     # leading channel handle
    re.compile(r"^[\W_]*\d+[\W_]*$"),            # "2334", "_0001_"
    re.compile(r"^(video|img|vid|dsc|mov|pxl|photo|image|screenshot|"
               r"download|untitled|new file)[\W_]*\(?\d*\)?[\W_]*$", re.I),
]

HEX = re.compile(r"^[0-9a-f]{8,}$")
NOISE = re.compile(r"@|https?|www\.|\.com|\.net|\bTG\b|\bIMG\b|\bDSC\b|\bVID\b", re.I)
# "x (1).mp4", "x copy.mp4", "x - Copy (2).mp4", "x-1.mp4": duplicate markers,
# and a strong hint that THIS is the derived file rather than the original
# (letters-only boundaries, since \b treats "_" as a letter and misses "x_copy")
COPYMARK = re.compile(r"\(\s*\d+\s*\)\s*$|(?<![a-z])cop(y|ie)(?![a-z])|[-_ ]\d\s*$", re.I)


def naturalness(path):
    """0..1 -- how much a filename reads like English rather than machine output."""
    stem = os.path.splitext(os.path.basename(path))[0]
    if not stem:
        return 0.0
    if any(j.search(stem) for j in JUNK):
        return 0.0                         # known machine name -- never wins
    # split on separators and camelCase boundaries
    parts = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", stem)
    raw = [t for t in re.split(r"[^A-Za-z0-9]+", parts) if t]
    if not raw:
        return 0.0

    covered = total = 0
    penalty = 0.0
    kin = set()
    for t in raw:
        if HEX.match(t.lower()) and not t.isdigit():
            total += len(t)
            penalty += 0.5                 # md5/uuid fragment -- decisive
            continue
        # split letters from digits: "momson59" -> "momson", "59"
        for piece in re.findall(r"[A-Za-z]+|\d+", t):
            total += len(piece)
            if piece.isdigit():
                if len(piece) >= 6:
                    penalty += 0.15        # timestamps, ids
            else:
                covered += wordbreak(piece) * len(piece)
                kin |= kin_words(piece)

    score = covered / max(total, 1)
    if NOISE.search(stem):
        penalty += 0.3                     # site names, telegram tags, camera prefixes
    if COPYMARK.search(stem):
        penalty += 0.25
    if " " in stem:
        score += 0.05                      # written like a phrase, not a slug
    base = max(0.0, min(1.0, score - penalty))
    # kinship bonus sits on top, so it breaks ties between two natural names
    return base + min(0.3, 0.15 * len(kin))


def junk_name(path):
    stem = os.path.splitext(os.path.basename(path))[0]
    return bool(stem) and any(j.search(stem) for j in JUNK)


def auto_junk(paths):
    """The single non-junk copy in a group, when every other name is machine
    output. No folder question can justify keeping "TG - [ @X ] 2060" over a
    real name, so this is decided without asking. None if it is not clear-cut.
    """
    real = [p for p in paths if not junk_name(p)]
    return real[0] if len(real) == 1 and len(real) < len(paths) else None


def auto_kin(paths):
    """For a pair of copies, the one whose name mentions family -- but only when
    it is the only one that does. Returns None whenever there is any ambiguity.
    """
    if len(paths) != 2:
        return None
    named = [p for p in paths
             if any(kin_words(w) for w in re.findall(r"[A-Za-z]+", os.path.basename(p)))]
    return named[0] if len(named) == 1 else None


def kin_words(token):
    """Kinship words inside a token, including run-together ones ('momson')."""
    t = token.lower()
    if t in KIN:
        return {t}
    return {w for w in KIN if len(w) >= 3 and w in t}


# tie-breakers for duplicates sharing a folder, where no folder rule can apply.
# Each is a sort key; the smallest wins. All end in the path itself so the
# result is deterministic when everything else ties.
def copied(path):
    """True if the name carries a duplicate marker: 'x (1)', 'x copy', 'x-2'."""
    return bool(COPYMARK.search(os.path.splitext(os.path.basename(path))[0]))


POLICIES = {
    # a copy-marked name never beats an unmarked one, however English it reads
    "e": lambda p: (copied(p), -round(naturalness(p), 3), len(os.path.basename(p)), p),
    "n": lambda p: (len(os.path.basename(p)), p),
    "o": lambda p: (os.path.getmtime(p), p),
}
