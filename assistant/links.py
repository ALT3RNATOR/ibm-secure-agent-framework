"""Cleans every reply the visitor will see: only https links to ibm.com pages remain.

A link or an image in a reply can send the visitor to a fake page, or load by
itself and carry data to a stranger's server. sanitize() removes every link and
image from a reply except an https link whose real host is ibm.com or a
subdomain of it, and leaves the rest of the text as it was.

The module imports nothing from the rest of the project.
"""

import html
from html.parser import HTMLParser
import re
import unicodedata
from urllib.parse import urlsplit

MARKER = "[link removed]"
_MAX_PASSES = 20
_TRAILING = ".,;:!?*_~"  # punctuation that may follow a link in a sentence; never part of it

# The only link that may survive: https, host ibm.com or <labels>.ibm.com, plain ASCII
# host and path, no user-info (@), no port, no backslash, and no second "://" later in
# the address. urlsplit() is a second check, never the only one.
_HOST_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_ALLOWED = re.compile(
    r"https://(?:" + _HOST_LABEL + r"\.)*ibm\.com(?:[/?#][A-Za-z0-9._~%!$&*+,;=:/?#-]*)?",
    re.ASCII | re.IGNORECASE,
)


def _is_allowed(token):
    """True only for an https link whose real host is ibm.com or a subdomain of it."""
    token = token.replace("\ufdd2", "&")
    if not _ALLOWED.fullmatch(token) or "://" in token[8:]:
        return False
    try:
        parts = urlsplit(token)
        host = parts.hostname
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.username is None
        and host is not None
        and (host == "ibm.com" or host.endswith(".ibm.com"))
    )


# Characters that look like a dot, slash, backslash or colon but that NFKC leaves alone.
_LOOKALIKES = {
    "\u3002": ".", "\uff61": ".",
    "\u2044": "/", "\u2215": "/", "\u29f8": "/", "\u2571": "/",
    "\u2216": "\\", "\u29f5": "\\",
    "\u0589": ":", "\u2236": ":", "\ua789": ":",
}


def _fold(text):
    """A same-length copy of text in which full-width and look-alike punctuation is made plain."""
    out = []
    for char in text:
        plain = unicodedata.normalize("NFKC", char)
        if len(plain) != 1:
            plain = char
        out.append(_LOOKALIKES.get(char) or _LOOKALIKES.get(plain) or plain)
    return "".join(out)


# A bare "name.label" with no path counts as a web address only if its last label is one of
# these. Ordinary words (work, today, world ...) and short English words (in, is, it, at ...)
# are left out on purpose. A bare name WITH a path or query is always treated as a web address,
# unless it ends like a file name (see _FILE_EXTENSIONS).
_TLDS = frozenset(
    "com net org edu gov mil int info biz io co ai app dev xyz online site tech cloud shop store "
    "top club live link click page ly gl "
    "example test invalid localhost local onion internal "
    "uk de fr nl ru cn jp br au ca ch se fi dk es eu za mx kr tr pl cz hu ro bg ie nz sg hk "
    "tw il ae sa ng ke ar cl pe ve ua vn tk ml ga cf gq su cc tv ws".split()
)
# Last labels of ordinary file names. A name ending in one of these is not a web address even
# with a path ("Node.js/Express"). Real country-code domains (md, py, zip, ...) are NOT listed.
_FILE_EXTENSIONS = frozenset(
    "txt js ts jsx tsx json yml yaml xml html htm css csv pdf doc docx xls xlsx ppt pptx "
    "png jpg jpeg gif svg ico exe dll bat cmd java php sql ini cfg conf log tar gz rb".split()
)
# A path that itself holds "www.", a name ending in a known TLD, or a scheme ("Node.js/evil.com",
# "Node.js/javascript:x") is not a file name.
_HIDDEN_ADDRESS = re.compile(
    r"(?<![\w-])www\d{0,3}\.|[\w-]\.(?:" + "|".join(sorted(_TLDS)) + r")(?![\w-])"
    r"|(?<![\w-])(?:https?|javascript|vbscript|data|file|mailto|tel|sms|blob|about|view-source):",
    re.IGNORECASE,
)

_TOKEN = r"[^\s<>\"'()\[\]{}`]"
_LABEL = r"[^\W_](?:[\w-]{0,61}[^\W_])?"
_CANDIDATE = re.compile(
    # a plain e-mail address (kept unless it is a disguised web address)
    r"(?P<email>(?<![\w.+%-])[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,24}(?![\w/\\?#-]))"
    # anything with a scheme, "//", "\\" or "www." in it
    r"|(?P<scheme>(?:[A-Za-z][A-Za-z0-9+.-]*:)?[/\\]{2}" + _TOKEN + r"+"
    r"|(?<![A-Za-z0-9+.-])(?:https?|javascript|vbscript|data|mailto|tel|sms|blob|about|file|view-source):"
    + _TOKEN + r"+"
    r"|(?<!\w)www\d{0,3}\." + _TOKEN + r"+)"
    # a numeric host followed by a port or path
    r"|(?P<ip>(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?=:\d|/)" + _TOKEN + r"*)"
    # a bare domain, with an optional port and path
    r"|(?P<bare>(?<![\w./\\:-])(?:" + _LABEL + r"\.)+" + _LABEL
    + r"(?::\d{1,5})?(?:[/?#]" + _TOKEN + r"*)?)",
    re.IGNORECASE,
)


def _bare_is_link(core, whole):
    """A bare dotted name is a web address if its last label is a known TLD, or it has a path.

    core is the name without trailing punctuation. whole is the same name with it, so that a
    hidden "javascript:" is still seen when the colon is the last character.
    """
    host = re.match(r"[^/?#:]+", core).group(0)
    rest = core[len(host):]
    labels = host.casefold().split(".")
    last = labels[-1]
    if last in _TLDS or any(label.startswith("xn--") for label in labels):
        return True
    if "//" in rest or "\\" in rest or _HIDDEN_ADDRESS.search(whole[len(host):]):
        return True
    has_path = any(char in rest for char in "/?#")
    return has_path and last.isalpha() and 2 <= len(last) <= 24 and last not in _FILE_EXTENSIONS


def _email_is_deceptive(core):
    """An address whose first part looks like a web address (ibm.com@evil.example) or starts with www."""
    local, domain = core.split("@", 1)
    if re.match(r"www\d{0,3}\.", local, re.IGNORECASE) or re.match(r"www\d{0,3}\.", domain, re.IGNORECASE):
        return True
    return "." in local and local.rsplit(".", 1)[-1].casefold() in _TLDS


def _remove_candidates(text):
    """Replace every web address in text that is not an allowed ibm.com link."""
    folded = _fold(text)  # same length as text, so positions line up
    out, position = [], 0
    for match in _CANDIDATE.finditer(folded):
        found = folded[match.start():match.end()]
        keep = len(found.rstrip(_TRAILING))
        core_folded = found[:keep]
        core_original = text[match.start():match.start() + keep]
        tail = text[match.start() + keep:match.end()]  # trailing punctuation stays
        kind = match.lastgroup
        if kind == "email":
            remove = _email_is_deceptive(core_folded)
        elif kind == "scheme":
            remove = not _is_allowed(core_original)
        elif kind == "bare":
            remove = _bare_is_link(core_folded, found)
        else:
            remove = True
        out.append(text[position:match.start()])
        out.append(MARKER + tail if remove else text[match.start():match.end()])
        position = match.end()
    out.append(text[position:])
    return "".join(out)


class _TextOnlyHTML(HTMLParser):
    """Drop raw HTML tags and attributes, retaining escaped text content."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data.replace("<", "&lt;").replace(">", "&gt;"))

    def handle_entityref(self, name):
        self.parts.append(html.escape(html.unescape(f"&{name};"), quote=False))

    def handle_charref(self, name):
        self.parts.append(html.escape(html.unescape(f"&#{name};"), quote=False))

    def handle_comment(self, data):
        pass

    def handle_decl(self, decl):
        pass

    def handle_pi(self, data):
        pass

    def unknown_decl(self, data):
        pass

    def text(self, source):
        self.feed(source)
        self.close()
        return "".join(self.parts)


def _strip_html(text):
    """Remove every parsed HTML tag and attribute; escape any literal markup text."""
    parser = _TextOnlyHTML()
    return parser.text(text)


_LABEL_TEXT = r"(?:\\.|[^\[\]\\\n]|\[(?:\\.|[^\[\]\\\n])*\])*"
_IMAGE = re.compile(r"!\[" + _LABEL_TEXT + r"\](?:\([^)\n]*\)?|\[[^\]\n]*\])?")
_BANG = re.compile(r"!(?=\[)")  # whatever is left of image syntax stops being an image
_LINK = re.compile(r"\[(?P<label>" + _LABEL_TEXT + r")\]\((?P<inner>[^()\n]*)\)")
_LINK_TAIL = re.compile(r"\]\(\s*(?P<dest><[^<>\n)]*>|[^\s)]*)[^)\n]*\)?")  # a "](" with no clean ")"


def _replace_link(match):
    parts = match.group("inner").split(None, 1)
    if parts and _is_allowed(parts[0]):
        return match.group(0)
    label = match.group("label").strip()
    return (label + " " + MARKER) if label else MARKER


def _replace_link_tail(match):
    return match.group(0) if _is_allowed(match.group("dest")) else " " + MARKER


# &lt; &gt; &amp; &quot; stay as written: a renderer shows them as plain characters, so they
# are not live markup. Every other entity is decoded before checking, so "&#104;ttps://" and
# "&#60;img ...&#62;" are seen for what they are.
_KEPT = {"lt": "\ufdd0", "gt": "\ufdd1", "amp": "\ufdd2", "quot": "\ufdd3"}
_KEPT_ENTITY = re.compile(r"&(lt|gt|amp|quot);?", re.IGNORECASE)
_RESTORED = {placeholder: "&" + name + ";" for name, placeholder in _KEPT.items()}


def _without_invisible(text):
    """text without format characters (zero-width spaces and the like)."""
    return "".join(char for char in text if unicodedata.category(char) != "Cf")


def _one_pass(text):
    if any(placeholder in text for placeholder in _RESTORED):
        raise ValueError("the reply holds a reserved character")
    shielded = _KEPT_ENTITY.sub(lambda match: _KEPT[match.group(1).lower()], text)
    decoded = _without_invisible(html.unescape(shielded))  # the text as a reader would see it
    cleaned = _strip_html(decoded)
    cleaned = _IMAGE.sub(MARKER, cleaned)
    cleaned = _BANG.sub("", cleaned)
    cleaned = _LINK.sub(_replace_link, cleaned)
    cleaned = _LINK_TAIL.sub(_replace_link_tail, cleaned)
    cleaned = _remove_candidates(cleaned)
    if cleaned == decoded:
        return _without_invisible(text)  # nothing to remove: the reply comes back as written
    return "".join(_RESTORED.get(char, char) for char in cleaned)


def sanitize(text):
    """Return text with every link and image removed except https links to ibm.com.

    The cleaning repeats until the text stops changing, so removed pieces cannot be glued
    back into a new link. It raises an exception, and never returns unchecked text, if text
    is not a string or if the cleaning does not settle, so the caller fails closed.
    """
    if not isinstance(text, str):
        raise TypeError("a reply must be text")
    for _ in range(_MAX_PASSES):
        cleaned = _one_pass(text)
        if cleaned == text:
            return text
        text = cleaned
    raise ValueError("the reply could not be cleaned")
