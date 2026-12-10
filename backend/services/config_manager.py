import re
import unicodedata


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def matches(text, keywords):
    normalized = normalize(text)
    return any(re.search(r"(?<!\w)" + re.escape(keyword) + r"(?!\w)", normalized) for keyword in keywords)
