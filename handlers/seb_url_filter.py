# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, You can
# obtain one at https://mozilla.org/MPL/2.0/.
#
# A Python port of the simplified URL filter rules of Safe Exam Browser for
# Windows (https://github.com/SafeExamBrowser/seb-win-refactoring, MPL-2.0),
# so that cqs can test a .seb file's URL filter the way SEB applies it.
# This file alone is under the MPL-2.0; the rest of CanvasQuartoSync is MIT.
"""SEB's simplified URL filter rules: does a rule let a URL through? (#66)

A rule such as ``ju.instructure.com/courses/1/pages/seb-start`` matches by
parts. A host without a leading dot also matches its subdomains, a path
matches with or without a trailing slash, ``*`` matches anything, and a part
the rule leaves out matches everything.
"""

import re
from urllib.parse import urlsplit

_PARTS = (r"(?:([^\:]*)\://)?(?:([^\:\@]*)(?:\:([^\@]*))?\@)?(?:([^/\:\?#]*))?"
          r"(?:\:([0-9\*]*))?([^\?#]*)?(?:\?([^#]*))?(?:#(.*))?")


def _escape(s):
    return re.escape(s).replace(r"\*", ".*")


def _build(expression):
    return re.compile("^" + expression + "$", re.IGNORECASE)


def rule(expression):
    """Compile one simplified rule into the regexes SEB matches with."""
    m = re.match(_PARTS, expression)
    g = [m.group(i) or "" for i in range(1, 9)]
    r = {}
    if g[0]:
        r["scheme"] = _build(_escape(g[0]))
    host = g[3]
    alnum = re.fullmatch(r"[a-zA-Z0-9]+", host) is not None
    exact = host.startswith(".")
    host = host[1:] if exact else host
    host_re = _escape(host)
    if not alnum and not exact:
        host_re = r"(.+?\.)*" + host_re            # a host also matches its subdomains
    r["host"] = _build(host_re)
    path = g[5]
    if path.strip() and path != "/":
        path_re = _escape(path)
        path_re = path_re + "?" if path_re.endswith("/") else path_re + "/?"
        r["path"] = _build(path_re)
    if g[6].strip():
        r["query"] = _build(r"\??" + _escape(g[6]))
    return r


def matches(r, url):
    u = urlsplit(url)
    if "scheme" in r and not r["scheme"].match(u.scheme):
        return False
    if not r["host"].match(u.hostname or ""):
        return False
    if "path" in r and not r["path"].match(u.path or "/"):
        return False
    if "query" in r and not r["query"].match(("?" + u.query) if u.query else ""):
        return False
    return True


def decide(url, allow, block, quit_url):
    """``'quit'``, ``'allow'`` or ``'block'`` for ``url``, as SEB decides it."""
    if url.rstrip("/").lower() == quit_url.rstrip("/").lower():
        return "quit"
    if any(matches(r, url) for r in block):       # block rules are checked first
        return "block"
    if any(matches(r, url) for r in allow):
        return "allow"
    return "block"                                # the default is to block
