"""
Domain existence check for sender domains, used by sweep.py's hardcoded
"Spam Domain" check (which decides deletions) and by debug_spam.py.

Originally used RDAP (Registration Data Access Protocol, the structured
JSON replacement for WHOIS) to check whether a sender's domain is actually
registered. RDAP required an HTTP round trip per domain, was subject to
rate limiting from the public rdap.org bootstrap redirector (causing real
spam to occasionally be missed on one sweep pass), and was slower overall.

This module asks DNS instead, using only the standard library: it sends a
small DNS query straight to this Mac's DNS server (listed in
/etc/resolv.conf) and reads the answer code. Only an explicit NXDOMAIN
("this name does not exist") counts as a nonexistent domain. A domain that
exists but has no website address -- one used only for email, or a public
suffix such as com.cn -- answers "exists" and is never flagged. (Up to
v1.1.1 this used socket.gethostbyname(), which on macOS gives the same
error for "exists, no address" as for "does not exist", so real senders
could be flagged.)

Version: 1.1.6

Change log:
  - v1.1.6 (2026-12-12): Messages that point to the documentation now name
    a step in the new INSTALL.md or a named section of README.md, since the
    README's numbered setup sections moved to INSTALL.md.
  - v1.1.2 (2026-12-12): Only a DNS NXDOMAIN answer now marks a domain as
    nonexistent. The check sends its own DNS query to the Mac's DNS server
    instead of looking up an IPv4 address, so real senders under suffixes
    missing from MULTI_PART_SUFFIXES (com.cn, co.in, com.sg, ...), domains
    used only for email, and IPv6-only domains are no longer flagged. If
    no DNS server is listed, or DNS stops answering, the check is switched
    off for the rest of the run with a plain-words warning in errors.log.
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
import os
import re
import socket
import struct
from typing import Optional

from common import logger

# One DNS label: letters, digits and hyphens, 1-63 long, no hyphen at
# either end. Matched against the lowercased, punycode (ASCII) form.
_LABEL_RE = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")

# Domains that always exist. If DNS doesn't confirm at least one of them,
# a "does not exist" answer can't be trusted.
RESOLVER_CHECK_DOMAINS = ("example.com", "iana.org")

# Where macOS lists the DNS server(s) it is using.
RESOLV_CONF_PATH = "/etc/resolv.conf"

DNS_PORT = 53
DNS_TIMEOUT_SECONDS = 2.0
MAX_NAMESERVERS = 3
# After this many lookups in a row get no usable answer, DNS is treated as
# down and the check is switched off for the rest of the run, so a sweep
# doesn't spend minutes waiting on a dead DNS server.
MAX_INCONCLUSIVE_IN_A_ROW = 3

RCODE_NOERROR = 0
RCODE_NXDOMAIN = 3

# Common two-label public suffixes under which the registrable domain is
# three labels long (e.g. example.co.uk). For these, the check looks up
# example.co.uk rather than co.uk, so a made-up domain under them is still
# caught. A suffix missing from this list is harmless: the check then looks
# up the suffix itself (e.g. com.cn), which exists, so the sender is never
# flagged -- a made-up domain under it just isn't caught by this check.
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


# ---------------------------------------------------------------------------
# A minimal DNS client (standard library only)
# ---------------------------------------------------------------------------

def system_nameservers(path: str = RESOLV_CONF_PATH) -> list[str]:
    """Return the DNS server addresses listed in /etc/resolv.conf, or []
    if the file is missing or lists none."""
    servers = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 2 and parts[0] == "nameserver":
                    servers.append(parts[1])
    except OSError:
        return []
    return servers[:MAX_NAMESERVERS]


def _build_question(name: str) -> bytes:
    """DNS question section for an A/IN query of name (ASCII, no
    trailing dot)."""
    labels = b"".join(bytes([len(label)]) + label.encode("ascii") for label in name.split("."))
    return labels + b"\x00" + struct.pack(">HH", 1, 1)


def query_rcode(server: str, name: str) -> Optional[int]:
    """Ask one DNS server about name; return the reply's RCODE (0 =
    NOERROR, the name exists; 3 = NXDOMAIN, it does not), or None if no
    matching reply arrived in time."""
    try:
        infos = socket.getaddrinfo(server, DNS_PORT, type=socket.SOCK_DGRAM)
    except (socket.gaierror, OSError):
        return None
    if not infos:
        return None
    family, socktype, proto, _, address = infos[0]

    query_id = int.from_bytes(os.urandom(2), "big")
    question = _build_question(name)
    # Header: id, flags (recursion desired), 1 question, 0 other records.
    packet = struct.pack(">HHHHHH", query_id, 0x0100, 1, 0, 0, 0) + question

    try:
        with socket.socket(family, socktype, proto) as sock:
            sock.settimeout(DNS_TIMEOUT_SECONDS)
            sock.connect(address)
            sock.send(packet)
            for _ in range(5):  # ignore a few stray or mismatched replies
                reply = sock.recv(4096)
                if len(reply) < 12 + len(question):
                    continue
                reply_id, flags = struct.unpack(">HH", reply[:4])
                is_response = bool(flags & 0x8000)
                same_question = reply[12:12 + len(question)].lower() == question.lower()
                if reply_id == query_id and is_response and same_question:
                    return flags & 0x000F
    except (socket.timeout, OSError):
        return None
    return None


# Per-run state: many spam messages in one sweep often share a domain, and
# a DNS outage only needs reporting once.
_domain_status_cache = {}
_dns_state = {"off_reason": None, "inconclusive_in_a_row": 0}


def _switch_dns_off(reason: str) -> None:
    if _dns_state["off_reason"] is None:
        _dns_state["off_reason"] = reason
        logger.warning(
            "Spam Domain check is off for the rest of this run: %s. Messages are still "
            "checked by your config.json rules, and the next run tries again. If this "
            "keeps happening, see the Spam Domain check section of README.md", reason,
        )


def dns_name_exists(name: str) -> Optional[bool]:
    """True if DNS says name exists (NOERROR, with or without addresses),
    False if it says name does not exist (NXDOMAIN), or None if there was
    no usable answer -- never treated as a spam signal."""
    if not name or _dns_state["off_reason"]:
        return None
    servers = system_nameservers()
    if not servers:
        _switch_dns_off(f"no DNS server is listed in {RESOLV_CONF_PATH}")
        return None
    for server in servers:
        rcode = query_rcode(server, name)
        if rcode in (RCODE_NOERROR, RCODE_NXDOMAIN):
            _dns_state["inconclusive_in_a_row"] = 0
            return rcode == RCODE_NOERROR
    _dns_state["inconclusive_in_a_row"] += 1
    if _dns_state["inconclusive_in_a_row"] >= MAX_INCONCLUSIVE_IN_A_ROW:
        _switch_dns_off(f"the DNS server ({', '.join(servers)}) stopped answering")
    return None


def resolver_is_working() -> bool:
    """True if DNS confirms at least one always-existing domain."""
    return any(dns_name_exists(d) is True for d in RESOLVER_CHECK_DOMAINS)


def check_domain_registration(domain: str) -> str:
    """Check whether a sender domain exists, via DNS.

    Returns one of:
      - "malformed"    -- not a well-formed domain name (see
                           normalize_domain()) -- never a spam signal
      - "registered"   -- DNS says the domain exists (whether or not it
                           has a website address)
      - "unregistered" -- either the domain has no dot at all (e.g.
                           'zdmcWfwdOzmoE', structurally invalid -- no
                           real domain has zero dots) or DNS answers
                           NXDOMAIN while known domains are confirmed
      - "unknown"       -- no usable DNS answer (DNS down, no DNS server
                           listed, timeouts) -- never a spam signal

    Only "unregistered" may lead to a deletion.
    """
    if not domain:
        return "unknown"
    normalized = normalize_domain(domain)
    if normalized is None:
        return "malformed"
    reg_domain = registrable_domain(normalized)

    if "." not in reg_domain:
        # No dot anywhere -- structurally cannot be a real internet
        # domain (every real domain is at least label.tld).
        return "unregistered"

    if reg_domain in _domain_status_cache:
        return _domain_status_cache[reg_domain]

    exists = dns_name_exists(reg_domain)
    if exists is True:
        status = "registered"
    elif exists is False:
        # Only believe "does not exist" if DNS still confirms domains that
        # always exist. If it doesn't, say "unknown" and don't cache it.
        if not resolver_is_working():
            return "unknown"
        status = "unregistered"
    else:
        # Not cached: a later message may get an answer.
        return "unknown"

    _domain_status_cache[reg_domain] = status
    return status
