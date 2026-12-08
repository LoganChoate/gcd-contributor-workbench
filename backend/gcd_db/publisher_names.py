"""Shogakukan-style non-Latin publisher name formatter and phonetic transliterator.

Formats non-Latin publisher names lacking a bracketed English/Latin translation
into ``<Native Name> [<English or Phonetic Latin>]`` (matching GCD's convention
such as ``小学館 [Shogakukan]`` and ``講談社 [Kōdansha]``) using curated proper-noun
mappings, deterministic pure-Python script transliteration, and optional notes hints.
"""

from __future__ import annotations

import re
import unicodedata

_DIRECTIONAL_RE = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_WHITESPACE_RE = re.compile(r"\s+")
_BRACKET_LATIN_RE = re.compile(r"\[[^\]]+\]")
_HAS_LATIN_LETTER_RE = re.compile(r"[A-Za-z\u00C0-\u024F\u1E00-\u1EFF]")
_PAREN_LATIN_RE = re.compile(r"\(([A-Za-z][A-Za-z0-9\s.,'&/-]{2,60})\)\s*$")
_NOTES_HINT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:English\s*(?:Translation|Name)?|Also\s+known\s+as|AKA|Romanized|Latin\s*script)\s*[:\-]\s*([^\r\n;()]{2,60})", re.IGNORECASE),
)

# Curated proper-noun dictionary for CJK / non-Latin comic publishers lacking `[...]`
CURATED_PUBLISHER_NAMES: dict[str, str] = {
    # Japanese publishers
    "三省堂": "Sanseido",
    "美術出版社": "Bijutsu Shuppansha",
    "玄光社": "Genkosha",
    "水声社": "Suiseisha",
    "思文閣出版": "Shibunkaku Shuppan",
    "毎日新聞出版": "Mainichi Shimbun Publishing",
    "ほるぷ出版": "Holp Shuppan",
    "双子のライオン堂": "Futago no Lion-do",
    "デジタルカタパルト": "Digital Catapult",
    "なかよひ": "Nakayohi",
    "飛鳥新社": "Asuka Shinsha",
    "Euromanga; 飛鳥新社": "Euromanga / Asuka Shinsha",
    "小学館": "Shogakukan",
    "講談社": "Kodansha",
    "集英社": "Shueisha",
    "秋田書店": "Akita Shoten",
    "白泉社": "Hakusensha",
    "角川書店": "Kadokawa Shoten",
    "一迅社": "Ichijinsha",
    "芳文社": "Houbunsha",
    "新潮社": "Shinchosha",
    "文藝春秋": "Bungeishunju",
    # Taiwanese, Hong Kong & Chinese publishers
    "青文出版": "Ching Win Publishing",
    "天下出版": "Jonesky Publishing",
    "台灣角川": "Kadokawa Taiwan",
    "台灣東販": "Taiwan Tohan",
    "吉美文化": "Jimei Culture",
    "木馬文化; 遠足文化": "Ecus Publishing / Walkers Cultural",
    "愛米粒": "Emily Publishing",
    "四季出版": "Four Seasons Publishing",
    "Trinity Theorem / 三角定理": "Trinity Theorem",
    # Korean publishers
    "대원씨아이": "Daewon C.I.",
    "절대교감": "Jeoldaegyogam",
    "영상출판미디어": "Yeongsangchulpan Media",
    # Prominent Greek & Cyrillic publishers (proper-noun polish)
    "Τερζόπουλος/ΓΕΑ/Νέα Ακτίνα": "Terzopoulos / GEA / Nea Aktina",
    "Καθημερινή": "Kathimerini",
    "Βαβέλ": "Vavel",
    "Издательство Комикс": "Izdatelstvo Komiks",
    "Советский Союз": "Sovetskiy Soyuz",
    "Азбука-Аттикус": "Azbuka-Attikus",
    "Политика": "Politika",
    "دار الهلال": "Dar Al-Hilal",
}

_CYRILLIC_BASE: dict[str, str] = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    # Ukrainian / Belarusian / Serbian / Macedonian / Old Bulgarian
    "ґ": "g", "є": "ye", "і": "i", "ї": "yi", "ў": "w",
    "ј": "j", "љ": "lj", "њ": "nj", "ћ": "c", "ђ": "dj", "џ": "dz",
    "ѕ": "dz", "ќ": "kj", "ѓ": "gj", "ѣ": "e", "ѫ": "a", "ѳ": "f", "ѵ": "i",
}

_GREEK_BASE: dict[str, str] = {
    "α": "a", "β": "v", "γ": "g", "δ": "d", "ε": "e", "ζ": "z", "η": "i",
    "θ": "th", "ι": "i", "κ": "k", "λ": "l", "μ": "m", "ν": "n", "ξ": "x",
    "ο": "o", "π": "p", "ρ": "r", "σ": "s", "ς": "s", "τ": "t", "υ": "y",
    "φ": "f", "χ": "ch", "ψ": "ps", "ω": "o",
}

_GREEK_DIGRAPHS: dict[str, str] = {
    "ου": "ou", "αι": "ai", "ει": "ei", "οι": "oi", "υι": "yi",
    "αυ": "av", "ευ": "ev", "ηυ": "iv",
    "μπ": "b", "ντ": "d", "γκ": "g", "γγ": "ng", "τσ": "ts", "τζ": "tz",
}

_KANA_DIGRAPHS: dict[str, str] = {
    "きゃ": "kya", "きゅ": "kyu", "きょ": "kyo",
    "しゃ": "sha", "しゅ": "shu", "しょ": "sho",
    "ちゃ": "cha", "ちゅ": "chu", "ちょ": "cho",
    "にゃ": "nya", "にゅ": "nyu", "にょ": "nyo",
    "ひゃ": "hya", "ひゅ": "hyu", "ひょ": "hyo",
    "みゃ": "mya", "みゅ": "myu", "みょ": "myo",
    "りゃ": "rya", "りゅ": "ryu", "りょ": "ryo",
    "ぎゃ": "gya", "ぎゅ": "gyu", "ぎょ": "gyo",
    "じゃ": "ja", "じゅ": "ju", "じょ": "jo",
    "びゃ": "bya", "びゅ": "byu", "びょ": "byo",
    "ぴゃ": "pya", "ぴゅ": "pyu", "ぴょ": "pyo",
    "キャ": "kya", "キュ": "kyu", "キョ": "kyo",
    "シャ": "sha", "シュ": "shu", "ショ": "sho",
    "チャ": "cha", "チュ": "chu", "チョ": "cho",
    "ニャ": "nya", "ニュ": "nyu", "ニョ": "nyo",
    "ヒャ": "hya", "ヒュ": "hyu", "ヒョ": "hyo",
    "ミャ": "mya", "ミュ": "myu", "ミョ": "myo",
    "リャ": "rya", "リュ": "ryu", "リョ": "ryo",
    "ギャ": "gya", "ギュ": "gyu", "ギョ": "gyo",
    "ジャ": "ja", "ジュ": "ju", "ジョ": "jo",
    "ビャ": "bya", "ビュ": "byu", "ビョ": "byo",
    "ピャ": "pya", "ピュ": "pyu", "ピョ": "pyo",
    "ティ": "ti", "ディ": "di", "ファ": "fa", "フィ": "fi", "フェ": "fe", "フォ": "fo",
    "ウィ": "wi", "ウェ": "we", "ウォ": "wo", "ヴァ": "va", "ヴィ": "vi", "ヴ": "vu",
    "ヴェ": "ve", "ヴォ": "vo", "シェ": "she", "ジェ": "je", "チェ": "che",
}

_KANA_SINGLE: dict[str, str] = {
    "あ": "a", "い": "i", "う": "u", "え": "e", "お": "o",
    "か": "ka", "き": "ki", "く": "ku", "け": "ke", "こ": "ko",
    "さ": "sa", "し": "shi", "す": "su", "せ": "se", "そ": "so",
    "た": "ta", "ち": "chi", "つ": "tsu", "て": "te", "と": "to",
    "な": "na", "に": "ni", "ぬ": "nu", "ね": "ne", "の": "no",
    "は": "ha", "ひ": "hi", "ふ": "fu", "へ": "he", "ほ": "ho",
    "ま": "ma", "み": "mi", "む": "mu", "め": "me", "も": "mo",
    "や": "ya", "ゆ": "yu", "よ": "yo",
    "ら": "ra", "り": "ri", "る": "ru", "れ": "re", "ろ": "ro",
    "わ": "wa", "ゐ": "wi", "ゑ": "we", "を": "o", "ん": "n",
    "が": "ga", "ぎ": "gi", "ぐ": "gu", "げ": "ge", "ご": "go",
    "ざ": "za", "じ": "ji", "ず": "zu", "ぜ": "ze", "ぞ": "zo",
    "だ": "da", "ぢ": "ji", "づ": "zu", "で": "de", "ど": "do",
    "ば": "ba", "び": "bi", "ぶ": "bu", "べ": "be", "ぼ": "bo",
    "ぱ": "pa", "ぴ": "pi", "ぷ": "pu", "ぺ": "pe", "ぽ": "po",
    "ぁ": "a", "ぃ": "i", "ぅ": "u", "ぇ": "e", "ぉ": "o",
    "ゃ": "ya", "ゅ": "yu", "ょ": "yo",
    "ア": "a", "イ": "i", "ウ": "u", "エ": "e", "オ": "o",
    "カ": "ka", "キ": "ki", "ク": "ku", "ケ": "ke", "コ": "ko",
    "サ": "sa", "シ": "shi", "ス": "su", "セ": "se", "ソ": "so",
    "タ": "ta", "チ": "chi", "ツ": "tsu", "テ": "te", "ト": "to",
    "ナ": "na", "ニ": "ni", "ヌ": "nu", "ネ": "ne", "ノ": "no",
    "ハ": "ha", "ヒ": "hi", "フ": "fu", "ヘ": "he", "ホ": "ho",
    "マ": "ma", "ミ": "mi", "ム": "mu", "メ": "me", "モ": "mo",
    "ヤ": "ya", "ユ": "yu", "ヨ": "yo",
    "ラ": "ra", "リ": "ri", "ル": "ru", "レ": "re", "ロ": "ro",
    "ワ": "wa", "ヰ": "wi", "ヱ": "we", "ヲ": "o", "ン": "n",
    "ガ": "ga", "ギ": "gi", "グ": "gu", "ゲ": "ge", "ゴ": "go",
    "ザ": "za", "ジ": "ji", "ズ": "zu", "ゼ": "ze", "ゾ": "zo",
    "ダ": "da", "ヂ": "ji", "ヅ": "zu", "デ": "de", "ド": "do",
    "バ": "ba", "ビ": "bi", "ブ": "bu", "ベ": "be", "ボ": "bo",
    "パ": "pa", "ピ": "pi", "プ": "pu", "ペ": "pe", "ポ": "po",
    "ァ": "a", "ィ": "i", "ゥ": "u", "ェ": "e", "ォ": "o",
    "ャ": "ya", "ュ": "yu", "ョ": "yo",
}

# Revised Romanization of Korean Hangul Jamo tables
_HANGUL_INITIAL = (
    "g", "kk", "n", "d", "tt", "r", "m", "b", "pp", "s", "ss", "",
    "j", "jj", "ch", "k", "t", "p", "h",
)
_HANGUL_MEDIAL = (
    "a", "ae", "ya", "yae", "eo", "e", "yeo", "ye", "o", "wa", "wae",
    "oe", "yo", "u", "wo", "we", "wi", "yu", "eu", "ui", "i",
)
_HANGUL_FINAL = (
    "", "k", "k", "k", "n", "n", "n", "t", "l", "l", "l", "l", "l",
    "l", "l", "l", "m", "p", "p", "t", "t", "ng", "t", "t", "k", "t", "p", "t",
)

_ARABIC_MAP: dict[str, str] = {
    "ا": "a", "أ": "a", "إ": "i", "آ": "aa", "ب": "b", "پ": "p", "ت": "t",
    "ث": "th", "ج": "j", "چ": "ch", "ح": "h", "خ": "kh", "د": "d", "ذ": "dh",
    "ر": "r", "ز": "z", "ژ": "zh", "س": "s", "ش": "sh", "ص": "s", "ض": "d",
    "ط": "t", "ظ": "z", "ع": "a", "غ": "gh", "ف": "f", "ق": "q", "ك": "k",
    "ک": "k", "گ": "g", "ل": "l", "م": "m", "ن": "n", "ه": "h", "ة": "a",
    "و": "w", "ؤ": "u", "ي": "y", "ی": "y", "ى": "a", "ئ": "y", "ء": "'",
    "\u064e": "a", "\u064f": "u", "\u0650": "i", "\u0651": "", "\u0652": "",
}

_HEBREW_MAP: dict[str, str] = {
    "א": "a", "ב": "b", "ג": "g", "ד": "d", "ה": "h", "ו": "v", "ז": "z",
    "ח": "ch", "ט": "t", "י": "y", "כ": "k", "ך": "kh", "ל": "l", "מ": "m",
    "ם": "m", "נ": "n", "ן": "n", "ס": "s", "ע": "a", "פ": "p", "ף": "f",
    "צ": "ts", "ץ": "ts", "ק": "k", "ר": "r", "ש": "sh", "ת": "t",
}

_GEORGIAN_MAP: dict[str, str] = {
    "ა": "a", "ბ": "b", "გ": "g", "დ": "d", "ე": "e", "ვ": "v", "ზ": "z",
    "თ": "t", "ი": "i", "კ": "k", "ლ": "l", "მ": "m", "ნ": "n", "ო": "o",
    "პ": "p", "ჟ": "zh", "რ": "r", "ს": "s", "ტ": "t", "უ": "u", "ფ": "p",
    "ქ": "k", "ღ": "gh", "ყ": "q", "შ": "sh", "ჩ": "ch", "ც": "ts", "ძ": "dz",
    "წ": "ts", "ჭ": "ch", "ხ": "kh", "ჯ": "j", "ჰ": "h",
}

_ARMENIAN_MAP: dict[str, str] = {
    "ա": "a", "բ": "b", "գ": "g", "դ": "d", "ե": "e", "զ": "z", "է": "e",
    "ը": "y", "թ": "t", "ժ": "zh", "ի": "i", "լ": "l", "խ": "kh", "ծ": "ts",
    "կ": "k", "հ": "h", "ձ": "dz", "ղ": "gh", "ճ": "ch", "մ": "m", "յ": "y",
    "ն": "n", "շ": "sh", "ո": "o", "չ": "ch", "պ": "p", "ջ": "j", "ռ": "r",
    "ս": "s", "վ": "v", "տ": "t", "ր": "r", "ց": "ts", "ւ": "v", "փ": "p",
    "ք": "k", "օ": "o", "ֆ": "f", "և": "ev",
}

_THAI_MAP: dict[str, str] = {
    "ก": "k", "ข": "kh", "ค": "kh", "ง": "ng", "จ": "ch", "ฉ": "ch",
    "ช": "ch", "ซ": "s", "ญ": "y", "ด": "d", "ต": "t", "ถ": "th", "ท": "th",
    "ธ": "th", "น": "n", "บ": "b", "ป": "p", "ผ": "ph", "ฝ": "f", "พ": "ph",
    "ฟ": "f", "ภ": "ph", "ม": "m", "ย": "y", "ร": "r", "ล": "l", "ว": "w",
    "ศ": "s", "ษ": "s", "ส": "s", "ห": "h", "อ": "o", "ฮ": "h",
    "ะ": "a", "า": "a", "ิ": "i", "ี": "i", "ึ": "ue", "ื": "ue",
    "ุ": "u", "ู": "u", "เ": "e", "แ": "ae", "โ": "o", "ใ": "ai", "ไ": "ai",
}


def _strip_controls(text: str) -> str:
    cleaned = _DIRECTIONAL_RE.sub("", text or "")
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def _has_non_latin_letters(text: str) -> bool:
    for ch in text:
        if ord(ch) < 128 or ch in ("\u00aa", "\u00ba"):
            continue
        if not unicodedata.category(ch).startswith("L"):
            continue
        if "LATIN" not in unicodedata.name(ch, ""):
            return True
    return False


def _apply_case(mapped: str, is_upper: bool, next_is_upper: bool = False) -> str:
    if not mapped or not is_upper:
        return mapped
    if next_is_upper and len(mapped) > 1:
        return mapped.upper()
    return mapped[0].upper() + mapped[1:]


def _transliterate_cyrillic(text: str, country_code: str = "") -> str:
    cc = country_code.strip().lower()
    out: list[str] = []
    n = len(text)
    for idx, ch in enumerate(text):
        low = ch.lower()
        if low not in _CYRILLIC_BASE:
            out.append(ch)
            continue
        if low == "щ" and cc == "bg":
            mapped = "sht"
        elif low == "ъ" and cc == "bg":
            mapped = "a"
        elif low == "х" and cc in ("rs", "yu", "hr", "ba", "mk"):
            mapped = "h"
        else:
            mapped = _CYRILLIC_BASE[low]
        next_upper = idx + 1 < n and text[idx + 1].isupper()
        out.append(_apply_case(mapped, ch.isupper(), next_upper))
    return "".join(out)


def _strip_greek_accents(ch: str) -> str:
    decomposed = unicodedata.normalize("NFD", ch)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _transliterate_greek(text: str) -> str:
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        base = _strip_greek_accents(ch)
        low = base.lower()
        if i + 1 < n:
            next_base = _strip_greek_accents(text[i + 1])
            pair = low + next_base.lower()
            if pair in _GREEK_DIGRAPHS:
                mapped = _GREEK_DIGRAPHS[pair]
                next_upper = text[i + 1].isupper()
                out.append(_apply_case(mapped, ch.isupper(), next_upper))
                i += 2
                continue
        if low in _GREEK_BASE:
            mapped = _GREEK_BASE[low]
            next_upper = i + 1 < n and text[i + 1].isupper()
            out.append(_apply_case(mapped, ch.isupper(), next_upper))
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _transliterate_kana(text: str) -> str:
    out: list[str] = []
    i = 0
    n = len(text)
    geminate = False
    while i < n:
        ch = text[i]
        if ch in ("っ", "ッ"):
            geminate = True
            i += 1
            continue
        if ch == "ー":
            i += 1
            continue
        syllable = ""
        if i + 1 < n and text[i : i + 2] in _KANA_DIGRAPHS:
            syllable = _KANA_DIGRAPHS[text[i : i + 2]]
            i += 2
        elif ch in _KANA_SINGLE:
            syllable = _KANA_SINGLE[ch]
            i += 1
        else:
            geminate = False
            out.append(ch)
            i += 1
            continue

        if geminate and syllable:
            cons = "t" if syllable.startswith("ch") else syllable[0]
            syllable = cons + syllable
            geminate = False
        out.append(syllable)
    joined = "".join(out)
    return " ".join(w.capitalize() if w.isalpha() and w.islower() else w for w in joined.split())


def _transliterate_hangul(text: str) -> str:
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if 0xAC00 <= code <= 0xD7A3:
            offset = code - 0xAC00
            l_idx = offset // 588
            v_idx = (offset % 588) // 28
            t_idx = offset % 28
            out.append(_HANGUL_INITIAL[l_idx] + _HANGUL_MEDIAL[v_idx] + _HANGUL_FINAL[t_idx])
        else:
            out.append(ch)
    joined = "".join(out)
    return " ".join(w.capitalize() if w.isalpha() and w.islower() else w for w in joined.split())


def _transliterate_arabic(text: str) -> str:
    words = text.split()
    out_words: list[str] = []
    for word in words:
        buf: list[str] = []
        idx = 0
        if word.startswith("ال") and len(word) > 2:
            buf.append("Al-")
            idx = 2
        while idx < len(word):
            ch = word[idx]
            buf.append(_ARABIC_MAP.get(ch, ch))
            idx += 1
        token = "".join(buf)
        if token.startswith("Al-") and len(token) > 3:
            token = "Al-" + token[3].upper() + token[4:]
        elif token and token[0].isalpha():
            token = token[0].upper() + token[1:]
        out_words.append(token)
    return " ".join(out_words)


def _transliterate_simple_map(text: str, mapping: dict[str, str], *, strip_combining: bool = False) -> str:
    out: list[str] = []
    for ch in text:
        if strip_combining and unicodedata.category(ch).startswith("M"):
            continue
        out.append(mapping.get(ch, mapping.get(ch.lower(), ch)))
    joined = "".join(out)
    return " ".join(w.capitalize() if w.isalpha() and w.islower() else w for w in joined.split())


def _extract_notes_hint(notes: str) -> str:
    if not notes:
        return ""
    for pat in _NOTES_HINT_PATTERNS:
        match = pat.search(notes)
        if match:
            candidate = _strip_controls(match.group(1)).strip(" .\"'")
            if candidate and not _has_non_latin_letters(candidate):
                return candidate
    return ""


def _phonetic_transliterate(text: str, country_code: str = "") -> str:
    """Apply deterministic pure-Python phonetic transliteration for non-Latin scripts."""
    # Handle trailing Latin parenthetical like "תה ויסוצקי (Wissotzky Tea Company)"
    paren_match = _PAREN_LATIN_RE.search(text)
    if paren_match:
        return _strip_controls(paren_match.group(1))

    result = text
    has_cyrillic = any("CYRILLIC" in unicodedata.name(c, "") for c in result if unicodedata.category(c).startswith("L"))
    has_greek = any("GREEK" in unicodedata.name(c, "") for c in result if unicodedata.category(c).startswith("L"))
    has_kana = any(0x3040 <= ord(c) <= 0x30FF for c in result)
    has_hangul = any(0xAC00 <= ord(c) <= 0xD7A3 for c in result)
    has_arabic = any(0x0600 <= ord(c) <= 0x06FF for c in result)
    has_hebrew = any(0x0590 <= ord(c) <= 0x05FF for c in result)
    has_georgian = any(0x10A0 <= ord(c) <= 0x10FF or 0x2D00 <= ord(c) <= 0x2D2F for c in result)
    has_armenian = any(0x0530 <= ord(c) <= 0x058F for c in result)
    has_thai = any(0x0E00 <= ord(c) <= 0x0E7F for c in result)

    if has_cyrillic:
        result = _transliterate_cyrillic(result, country_code=country_code)
    if has_greek:
        result = _transliterate_greek(result)
    if has_kana:
        result = _transliterate_kana(result)
    if has_hangul:
        result = _transliterate_hangul(result)
    if has_arabic:
        result = _transliterate_arabic(result)
    if has_hebrew:
        result = _transliterate_simple_map(result, _HEBREW_MAP, strip_combining=True)
    if has_georgian:
        result = _transliterate_simple_map(result, _GEORGIAN_MAP)
    if has_armenian:
        result = _transliterate_simple_map(result, _ARMENIAN_MAP)
    if has_thai:
        result = _transliterate_simple_map(result, _THAI_MAP, strip_combining=True)

    result = _strip_controls(result)
    if result and not _has_non_latin_letters(result) and any(ch.isalpha() for ch in result):
        return result
    return ""


def format_publisher_display_name(
    raw_name: str,
    notes: str = "",
    country_code: str = "",
) -> str:
    """Format non-Latin publisher names into '<Native Name> [<English or Phonetic>]'."""
    cleaned = _strip_controls(raw_name)
    if not cleaned:
        return ""

    # Already Latin-only OR already has a bilingual [...] label (e.g. '小学館 [Shogakukan]' or 'Modern Times [Μόντερν Τάιμς]')
    if not _has_non_latin_letters(cleaned) or (
        _BRACKET_LATIN_RE.search(cleaned) and _HAS_LATIN_LETTER_RE.search(cleaned)
    ):
        return cleaned

    # Layer 1: Curated proper-noun dictionary
    curated = CURATED_PUBLISHER_NAMES.get(cleaned)
    if curated:
        return f"{cleaned} [{curated}]"

    # Layer 2: Deterministic pure-Python phonetic transliteration
    phonetic = _phonetic_transliterate(cleaned, country_code=country_code)
    if phonetic:
        return f"{cleaned} [{phonetic}]"

    # Layer 3: Notes hint extraction (for unmapped Kanji/Hanzi)
    hint = _extract_notes_hint(notes)
    if hint:
        return f"{cleaned} [{hint}]"

    # Partial fallback: if mixed Latin + Kanji (e.g. "Publisher; 漢字") replace curated substrings
    for native_key, latin_val in CURATED_PUBLISHER_NAMES.items():
        if native_key in cleaned:
            return f"{cleaned} [{latin_val}]"

    return cleaned
