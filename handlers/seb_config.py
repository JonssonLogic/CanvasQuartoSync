"""The Safe Exam Browser config file (``.seb``) for an exam sitting (#66).

The file lets SEB reach the institution's login, the sitting's start page, its
quiz and its receipt page, and nothing else. It is an unencrypted XML plist,
which SEB for Windows reads as it is. It must hold no comments (SEB's parser
rejects them), so everything about it is explained here instead.

Only the quit password's SHA-256 hash goes into the file. Students can read it, and
could work out a short password from the hash. All the password does is close SEB, which
the computer's power button does too, so the one ``cqs exam new`` makes is easy to type
rather than strong (exam_templates.quit_password).

Out of reach: Canvas does not check SEB's Config Key or Browser Exam Key, so a
student who writes a freer ``.seb`` of their own is not stopped. That is a limit
of Canvas, not of this file.
"""

import hashlib
import plistlib
from dataclasses import dataclass
from urllib.parse import urlsplit

from handlers import seb_url_filter

# Hosts every Canvas login passes through, whatever the institution uses.
CANVAS_LOGIN_HOSTS = ('login.instructure.com', 'sso.canvaslms.com')

RESTART_TEXT = {
    'swedish': 'Tillbaka till tentans startsida?',
    'english': "Back to the exam's start page?",
}

# The settings every sitting gets, from the hand-made file the design was
# worked out with. In order: what SEB is, quitting, the exam session, the
# browser window, what the browser may do, the taskbar, and the desktop.
FIXED_SETTINGS = (
    ('sebConfigPurpose', 0),                  # 0: starts an exam (not: configures SEB)
    ('sebMode', 0),                           # 0: start URL, not a SEB server
    ('allowQuit', True),
    ('quitURLConfirm', True),                 # the quit link asks "quit?" first
    ('quitURLRestart', False),
    ('restartExamUseStartURL', True),         # the home button goes to the start page
    ('restartExamPasswordProtected', False),
    ('examSessionClearCookiesOnStart', True),  # every start needs a fresh login
    ('examSessionClearCookiesOnEnd', True),    # and no login is left behind
    ('examSessionReconfigureAllow', False),
    ('downloadAndOpenSebConfig', False),
    ('browserViewMode', 0),                   # a window, full screen
    ('mainBrowserWindowWidth', '100%'),
    ('mainBrowserWindowHeight', '100%'),
    ('enableBrowserWindowToolbar', True),     # home (drawn as |◀) and reload buttons
    ('browserWindowAllowAddressBar', False),
    ('browserWindowShowURL', 1),              # 1: a blocked page's address shows in SEB's
    ('newBrowserWindowShowURL', 1),           # message (0 shows ""), never in the title
    ('allowBrowsingBackForward', False),
    ('browserWindowAllowReload', True),
    ('showReloadButton', True),
    ('showReloadWarning', True),
    ('newBrowserWindowByLinkPolicy', 1),      # a link meant for a new window opens in this one
    ('newBrowserWindowByLinkBlockForeign', False),
    ('allowDownloads', False),
    ('allowUploads', False),
    ('allowPrint', False),
    ('allowFind', False),
    ('allowSpellCheck', False),
    ('allowDeveloperConsole', False),
    ('enableZoomPage', True),
    ('showTaskBar', True),
    ('showTime', True),
    ('allowWlan', True),                      # pick a network again from SEB's taskbar
    ('allowApplicationLog', False),
    ('showApplicationLogButton', False),
    ('allowVirtualMachine', False),
    ('allowScreenSharing', False),
    ('createNewDesktop', True),
    ('killExplorerShell', False),
    ('enablePrintScreen', False),
    ('URLFilterEnable', True),
    ('URLFilterEnableContentFilter', False),  # embedded content (New Quizzes, images) is not filtered
)


@dataclass(frozen=True)
class Rule:
    expression: str
    why: str


@dataclass
class SebPlan:
    """Everything that goes into one sitting's .seb file."""
    host: str                   # https://ju.instructure.com
    course_id: int
    start_slug: str
    receipt_slug: str
    quiz_id: int
    quit_url: str
    extra_pages: tuple = ()     # (slug, file) for also_allow pages
    extra_quizzes: tuple = ()   # (assignment id, file) for also_allow quizzes and assignments
    login_hosts: tuple = ()     # the institution's identity provider, from [seb] login_hosts
    canvas_aliases: tuple = ()  # the institution's own Canvas address that Canvas's login
                                # passes through (canvas.ju.se for ju.instructure.com)
    quiz_host: str = ''         # the New Quizzes host, from the quiz's LTI launch URL
    language: str = 'swedish'

    @property
    def bare_host(self):
        return urlsplit(self.host if '//' in self.host else 'https://' + self.host).hostname

    @property
    def base(self):
        return f"https://{self.bare_host}/courses/{self.course_id}"

    @property
    def start_url(self):
        return f"{self.base}/pages/{self.start_slug}"

    @property
    def receipt_url(self):
        return f"{self.base}/pages/{self.receipt_slug}"


def filter_rules(plan):
    """The URL filter's allow rules, each with the reason it is there."""
    course = f"{plan.bare_host}/courses/{plan.course_id}"
    rules = [
        Rule(f"{course}/pages/{plan.start_slug}", "the start page"),
        Rule(f"{course}/pages/{plan.receipt_slug}", "the receipt page"),
    ]
    rules += [Rule(f"{course}/pages/{slug}", f"{name} (also_allow)") for slug, name in plan.extra_pages]
    rules += [
        Rule(f"{course}/assignments/{plan.quiz_id}", "the quiz"),
        Rule(f"{course}/assignments/{plan.quiz_id}/*", "the quiz's own pages"),
    ]
    for qid, name in plan.extra_quizzes:
        rules += [Rule(f"{course}/assignments/{qid}", f"{name} (also_allow)"),
                  Rule(f"{course}/assignments/{qid}/*", f"{name}'s own pages")]
    rules += [
        Rule(f"{course}/modules/items/*", "the module's Next and Previous buttons; "
                                          "the page they lead to is filtered too"),
        Rule(f"{plan.bare_host}/login*", "Canvas's login"),
        Rule(f"{plan.bare_host}/SAML2/*", "Canvas's SAML sign-in, on the way to the institution's"),
    ]
    rules += [Rule(f"{a}/login*", "Canvas's login at the institution's own Canvas address")
              for a in plan.canvas_aliases]
    rules += [Rule(h, "Instructure's login service") for h in CANVAS_LOGIN_HOSTS]
    rules += [Rule(h, "the institution's login ([seb] login_hosts)") for h in plan.login_hosts]
    if plan.quiz_host:
        rules.append(Rule(plan.quiz_host, "New Quizzes, in case it opens as a page of its own"))
    # A [seb] login_hosts line written before a rule was automatic adds nothing.
    seen, unique = set(), []
    for r in rules:
        if r.expression.lower() not in seen:
            seen.add(r.expression.lower())
            unique.append(r)
    return unique


def _instructure_login(host):
    return any(host == h or host.endswith('.' + h) for h in CANVAS_LOGIN_HOSTS)


def login_aliases(chain, canvas_host):
    """The institution's own Canvas addresses in Canvas's login chain.

    ``chain`` is the addresses ``https://<host>/login`` redirects through for
    someone not logged in. Canvas may send its login to the institution's own
    address for it first (ju.instructure.com/login -> canvas.ju.se/login): a
    /login address on a host that is neither Canvas's nor Instructure's login
    service. Only its /login addresses are let through, so the rest of Canvas
    stays blocked there too.
    """
    out = []
    for url in chain or ():
        u = urlsplit(url)
        host = (u.hostname or '').lower()
        if not host or host == canvas_host.lower() or _instructure_login(host):
            continue
        if u.path.lower().startswith('/login') and host not in out:
            out.append(host)
    return tuple(out)


def blocked_login_steps(plan, chain):
    """The addresses in Canvas's login chain the file would block, as host and path."""
    allow = [seb_url_filter.rule(r.expression) for r in filter_rules(plan)]
    out = []
    for url in chain or ():
        if seb_url_filter.decide(url, allow, [], plan.quit_url) == 'block':
            u = urlsplit(url)
            step = f"{u.hostname}{u.path}"
            if step not in out:
                out.append(step)
    return out


def hash_password(password):
    """SEB's ``hashedQuitPassword``: the SHA-256 hex of the password."""
    return hashlib.sha256(password.encode('utf-8')).hexdigest()


def build_seb(plan, password_hash=None):
    """The ``.seb`` file's bytes: an XML plist with no comments."""
    settings = {'startURL': plan.start_url, 'quitURL': plan.quit_url,
                'restartExamText': RESTART_TEXT.get(plan.language, RESTART_TEXT['english'])}
    for key, value in FIXED_SETTINGS:
        settings[key] = value
    settings['URLFilterRules'] = [
        {'active': True, 'regex': False, 'action': 1, 'expression': r.expression}
        for r in filter_rules(plan)]
    if password_hash:
        settings['hashedQuitPassword'] = password_hash
    return plistlib.dumps(settings, fmt=plistlib.FMT_XML, sort_keys=False)


def self_test(plan):
    """``[(url, expected, got, why)]``: what the filter must allow, block and quit on."""
    host, base = plan.bare_host, plan.base
    other = f"https://{host}/courses/{int(plan.course_id) + 1}"
    expect = [
        (plan.start_url, 'allow', 'the start page'),
        (plan.receipt_url, 'allow', 'the receipt page'),
        (f"{base}/assignments/{plan.quiz_id}", 'allow', 'the quiz'),
        (f"{base}/assignments/{plan.quiz_id}/submissions/1", 'allow', 'a page of the quiz'),
        (f"{base}/modules/items/123", 'allow', 'Next / Previous'),
        (f"https://{host}/login/saml", 'allow', "Canvas's login"),
        (f"https://{host}/SAML2/Login", 'allow', "Canvas's SAML sign-in"),
        (f"https://{CANVAS_LOGIN_HOSTS[0]}/login", 'allow', "Instructure's login"),
    ]
    for a in plan.canvas_aliases:
        expect += [(f"https://{a}/login", 'allow', f"Canvas's login at {a}"),
                   (f"https://{a}/", 'block', f"the dashboard at {a}"),
                   (f"https://{a}/courses/{plan.course_id}", 'block', f"the course home page at {a}")]
    expect += [(f"{base}/pages/{slug}", 'allow', f"{name} (also_allow)") for slug, name in plan.extra_pages]
    expect += [(f"{base}/assignments/{qid}", 'allow', f"{name} (also_allow)") for qid, name in plan.extra_quizzes]
    expect += [(f"https://{h}/common/oauth2/authorize", 'allow', 'the institution\'s login')
               for h in plan.login_hosts]
    if plan.quiz_host:
        expect.append((f"https://{plan.quiz_host}/lti/launch", 'allow', 'New Quizzes'))
    expect += [
        (plan.quit_url, 'quit', 'the quit link on the receipt page'),
        (f"https://{host}/", 'block', 'the dashboard'),
        (base, 'block', 'the course home page'),
        (f"{base}/modules", 'block', 'the module list'),
        (f"{base}/pages", 'block', "the course's other pages"),
        (f"{base}/pages/{plan.start_slug}-2", 'block', 'a page whose name starts the same'),
        (f"{base}/files", 'block', 'files'),
        (f"{base}/assignments", 'block', 'the assignment list'),
        (f"{base}/assignments/{int(plan.quiz_id) + 1}", 'block', 'another quiz'),
        (f"https://{host}/conversations", 'block', 'the inbox'),
        (f"{other}/pages/{plan.start_slug}", 'block', 'another course'),
        ('https://www.google.com/', 'block', 'a search engine'),
        ('https://chatgpt.com/', 'block', 'a chatbot'),
    ]
    allow = [seb_url_filter.rule(r.expression) for r in filter_rules(plan)]
    return [(url, want, seb_url_filter.decide(url, allow, [], plan.quit_url), why)
            for url, want, why in expect]
