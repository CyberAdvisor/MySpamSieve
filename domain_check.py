"""
Domain existence check for sender domains, used by sweep.py's hardcoded
"Spam Domain" check (which decides deletions) and by debug_spam.py.

Originally used RDAP (Registration Data Access Protocol, the structured
JSON replacement for WHOIS) to check whether a sender's domain is actually
registered. RDAP required an HTTP round trip per domain, was subject to
rate limiting from the public rdap.org bootstrap redirector (causing real
spam to occasionally be missed on one sweep pass), and was slower overall.

This module uses plain DNS resolution (A records) instead -- standard
library only, no HTTP, no rate limits, typically well under 100ms per
check versus RDAP's multi-second lookups. This was validated by comparing
DNS results against RDAP's verdict across 50 real spam messages with zero
disagreements before switching over.

CAVEAT worth knowing: a domain can be legitimately registered and actively
used for email while having NO A record at all (e.g. a company that sends
mail from a domain but hosts no website on it). Such a domain would show
as "does not resolve" here even though it's completely real. This is a
known tradeoff, accepted after the empirical comparison above showed no
disagreements in practice for the spam actually being seen.

Version: 1.1.0

Change log:
  - v1.1.0 (2026-12-12): A sender domain that isn't a well-formed domain name
    (e.g. 'good.com>; b@c' from a garbled From header) now gets the new
    "malformed" verdict, which never triggers deletion, instead of being
    looked up and called "unregistered". A single trailing dot is ignored,
    so 'gmail.com.' is checked as gmail.com rather than 'com.'.
    International (non-ASCII) domains are checked in their punycode form.
    Before a DNS "does not exist" answer is accepted, the resolver is
    checked against known domains; if they fail too, the verdict is
    "unknown", so a DNS outage can't cause deletions.
  - v1.0.7 (2026-11-19): registrable_domain() now keeps three labels for
    common two-part public suffixes (co.uk, com.au, etc.), so a sender like
    example.co.uk is checked as example.co.uk rather than co.uk -- which has
    no A record and would otherwise be flagged as a Spam Domain.
  - v1.0.5 (2026-08-17): Synchronized module version metadata with the
    logging and digest traceability release.
  - v1.0.4 (2026-08-17): Treat resolver failures other than an explicit
    no-such-name result as inconclusive so they cannot trigger deletion.
"""
import re
import socket
from typing import Optional

# One DNS label: letters, digits and hyphens, 1-63 long, no hyphen at
# either end. Matched against the lowercased, punycode (ASCII) form.
_LABEL_RE = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")

# Domains that always resolve. If none of them resolves either, a "does not
# exist" answer means the resolver is failing, not that the domain is fake.
RESOLVER_CHECK_DOMAINS = ("example.com", "iana.org")


# Common two-label public suffixes under which the registrable domain is
# three labels long (e.g. example.co.uk). Checking only the last two labels
# for these would look up the suffix itself (co.uk), which has no A record
# and would wrongly flag every legitimate sender under it as a Spam Domain.
# A deliberately short, hand-maintained list rather than the full public
# suffix list -- extend it if a legitimate sender under another two-part
# suffix is ever caught.
MULTI_PART_SUFFIXES = {
    "co.uk", "org.uk", "ac.uk", "gov.uk", "me.uk", "ltd.uk", "plc.uk",
    "com.au", "net.au", "org.au", "edu.au", "gov.au", "id.au",
    "co.nz", "co.za", "co.jp", "com.br", "com.mx",
}


def normalize_domain(domain: str) -> Optional[str]:
    """Return the domain lowercased, in punycode, without a single trailing
    dot -- or None if it isn't a well-formed domain name at all (spaces,
    brackets, empty labels, over-long labels, etc.).

    A garbled From header can leave text like 'good.com>; b@c' where the
    domain should be. Looking that up would fail and wrongly mark a real
    sender as a Spam Domain, so it's reported as malformed instead.
    """
    if not domain:
        return None
    domain = domain.strip()
    if domain.endswith("."):
        domain = domain[:-1]
    try:
        domain = domain.encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError):
        return None
    if not domain or len(domain) > 253:
        return None
    if not all(_LABEL_RE.match(label) for label in domain.split(".")):
        return None
    return domain


def resolver_is_working() -> bool:
    """True if at least one always-resolvable domain resolves right now."""
    return any(dns_resolves(d) is True for d in RESOLVER_CHECK_DOMAINS)


def registrable_domain(domain: str) -> str:
    """Best-effort guess at the registrable domain.

    Normally the last two dot-separated labels, e.g. 'a.b.c.example.com'
    -> 'example.com'. When the last two labels are a known two-part public
    suffix (see MULTI_PART_SUFFIXES), the last three are kept instead, e.g.
    'mail.example.co.uk' -> 'example.co.uk'.
    """
    if not domain:
        return domain
    parts = domain.split(".")
    if len(parts) < 2:
        return domain
    if len(parts) >= 3 and ".".join(parts[-2:]).lower() in MULTI_PART_SUFFIXES:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def dns_resolves(domain: str) -> Optional[bool]:
    """Check whether a domain has any DNS A record, using only the
    standard library (socket.gethostbyname).

    Returns True if it resolves, False only when the resolver explicitly
    reports that the name does not exist, or None if the check itself was
    inconclusive for some other reason (including a temporary resolver
    failure).
    """
    if not domain:
        return None
    try:
        socket.gethostbyname(domain)
        return True
    except socket.gaierror as error:
        # gethostbyname() reports several address-resolution failures as
        # gaierror. Only EAI_NONAME is a definitive "name does not exist"
        # answer; EAI_AGAIN and other values can be transient or otherwise
        # inconclusive and must not become a deletion signal.
        no_name_errors = {socket.EAI_NONAME}
        no_data = getattr(socket, "EAI_NODATA", None)
        if no_data is not None:
            no_name_errors.add(no_data)
        return False if error.errno in no_name_errors else None
    except Exception:
        return None


# Per-run cache: many spam messages in one sweep often share a domain.
_domain_status_cache = {}


def check_domain_registration(domain: str) -> str:
    """Check whether a domain is real, via DNS resolution.

    Returns one of:
      - "malformed"    -- not a well-formed domain name (see
                           normalize_domain()) -- never a spam signal
      - "registered"   -- the domain resolves (has at least one A record)
      - "unregistered" -- either the domain has no dot at all (e.g.
                           'zdmcWfwdOzmoE', structurally invalid -- no
                           real domain has zero dots) or DNS confirms no
                           such host exists
      - "unknown"       -- the check was inconclusive for some other
                           reason, including a DNS resolver that isn't
                           working -- never treated as a spam signal

    This distinction matters for deletion decisions: only a confirmed
    nonexistent domain is real evidence of spam. An inconclusive result
    must NOT be treated as a spam signal.
    """
    if not domain:
        return "unknown"
    normalized = normalize_domain(domain)
    if normalized is None:
        return "malformed"
    reg_domain = registrable_domain(normalized)

    if "." not in reg_domain:
        # No dot anywhere -- structurally cannot be a real, resolvable
        # internet domain (every real domain is at least label.tld).
        return "unregistered"

    if reg_domain in _domain_status_cache:
        return _domain_status_cache[reg_domain]

    resolves = dns_resolves(reg_domain)
    if resolves is True:
        status = "registered"
    elif resolves is False:
        # On macOS a failing resolver can also answer "no such name", so
        # only believe it if known domains still resolve. If they don't,
        # say "unknown" and don't cache it -- the next lookup tries again.
        if not resolver_is_working():
            return "unknown"
        status = "unregistered"
    else:
        status = "unknown"

    _domain_status_cache[reg_domain] = status
    return status
