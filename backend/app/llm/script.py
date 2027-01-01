"""The model sometimes slips a Bangla syllable into a Banglish word. This writes it in Latin letters."""
import unicodedata

_LETTERS = {
    "অ": "o", "আ": "a", "ই": "i", "ঈ": "i", "উ": "u", "ঊ": "u", "ঋ": "ri", "এ": "e", "ঐ": "oi", "ও": "o", "ঔ": "ou",
    "ক": "k", "খ": "kh", "গ": "g", "ঘ": "gh", "ঙ": "ng", "চ": "ch", "ছ": "chh", "জ": "j", "ঝ": "jh", "ঞ": "n",
    "ট": "t", "ঠ": "th", "ড": "d", "ঢ": "dh", "ণ": "n", "ত": "t", "থ": "th", "দ": "d", "ধ": "dh", "ন": "n",
    "প": "p", "ফ": "ph", "ব": "b", "ভ": "bh", "ম": "m", "য": "j", "র": "r", "ল": "l", "শ": "sh", "ষ": "sh", "স": "s",
    "হ": "h", "ৎ": "t", "ং": "ng", "ঃ": "h", "ঁ": "", "়": "", "্": "",
    "া": "a", "ি": "i", "ী": "i", "ু": "u", "ূ": "u", "ৃ": "ri", "ে": "e", "ৈ": "oi", "ো": "o", "ৌ": "ou", "।": ".",
    **{chr(0x09E6 + digit): str(digit) for digit in range(10)}}


WRITE_IN = {"bangla": "Bangla, in Bangla letters", "banglish": "Banglish: Bangla words in Latin letters, not English",
            "english": "English"}


def wrong_letters(text: str, language: str) -> bool:
    """More than a stray syllable in Bangla letters. Turning whole sentences into Latin letters cannot be read."""
    letters = [c for c in text if c.isalpha()]
    return language != "bangla" and sum("\u0980" <= c <= "\u09ff" for c in letters) > len(letters) * 0.1


def one_script(text: str, language: str) -> str:
    """Text for somebody who writes in Latin letters. Bangla texts stay as they are."""
    if language == "bangla":
        return text
    text = unicodedata.normalize("NFC", text).replace("\u09af\u09bc", "y").replace("\u09a1\u09bc", "r").replace("\u09a2\u09bc", "rh")
    return "".join(_LETTERS.get(c, c) for c in text)
