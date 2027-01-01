"""
Lead-mining helpers.

None of the freelance portals expose a client's website or email as a
structured field, so the real signal is whatever the client self-discloses in
the job description. These helpers pull that signal out:

  - extract_emails : any email addresses written in the text
  - extract_urls   : real website URLs (tech-stack names like node.js, react.js
                     are filtered out so they are not mistaken for domains)
  - extract_handles: social / code handles (GitHub, LinkedIn, etc.) that can be
                     resolved to a company later
"""
import re

# Tech words that look like domains ("node.js", "next.js") but are NOT websites.
_TECH_FALSE_DOMAINS = {
    "node.js", "next.js", "nuxt.js", "react.js", "vue.js", "express.js",
    "angular.js", "three.js", "d3.js", "ember.js", "backbone.js", "meteor.js",
    "nest.js", "svelte.js", "jquery.js", "chart.js", "socket.js", "redux.js",
    "asp.net", "vb.net", "ado.net",
}

_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")

# http(s):// or www. or bare domain.tld/path
_URL_RE = re.compile(
    r"\b(?:https?://|www\.)[a-zA-Z0-9\-._~%]+\.[a-zA-Z]{2,}(?:/[^\s<>\"')]*)?"
    r"|\b[a-zA-Z0-9\-]+\.(?:com|net|org|io|co|ai|app|dev|xyz|tech|store|shop|"
    r"online|site|cloud|digital|agency|studio|solutions|biz|info|us|uk|ca|au|"
    r"de|fr|es|it|nl|in|pk|ph|br|jp)\b(?:/[^\s<>\"')]*)?",
    re.IGNORECASE,
)

_GITHUB_RE = re.compile(r"github\.com/[A-Za-z0-9_\-]+", re.IGNORECASE)
_LINKEDIN_RE = re.compile(r"linkedin\.com/(?:company|in)/[A-Za-z0-9_\-]+", re.IGNORECASE)


def extract_emails(text: str) -> list[str]:
    if not text:
        return []
    found = {m.group(0).lower() for m in _EMAIL_RE.finditer(text)}
    return sorted(found)


def extract_urls(text: str) -> list[str]:
    if not text:
        return []
    out = set()
    for m in _URL_RE.finditer(text):
        raw = m.group(0).rstrip(".,);:'\"")
        low = raw.lower()
        # strip scheme/www to compare against the tech blocklist
        bare = low.replace("https://", "").replace("http://", "").replace("www.", "")
        bare_host = bare.split("/")[0]
        if bare_host in _TECH_FALSE_DOMAINS:
            continue
        if low.startswith("http") or low.startswith("www."):
            out.add(raw)
        else:
            # bare domain -> add as-is (host only, keep path)
            out.add(raw)
    return sorted(out)


def extract_handles(text: str) -> dict:
    if not text:
        return {}
    gh = sorted({m.group(0).lower() for m in _GITHUB_RE.finditer(text)})
    li = sorted({m.group(0).lower() for m in _LINKEDIN_RE.finditer(text)})
    out = {}
    if gh:
        out["github"] = gh
    if li:
        out["linkedin"] = li
    return out


def mine_description(text: str) -> dict:
    """Return every lead signal we can pull from a job description."""
    return {
        "emails_in_text": extract_emails(text),
        "websites_in_text": extract_urls(text),
        "handles_in_text": extract_handles(text),
    }
