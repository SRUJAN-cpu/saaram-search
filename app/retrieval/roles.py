"""Local role intent. Discovery hints and evidence are separate from subject terms."""
import re
import unicodedata
from dataclasses import dataclass

from app.context.focus import FILLER
from app.contracts import FindRequest


def _words(text: str):
    # Keep combining marks with their letters, including in Indic scripts.
    word = []
    for char in unicodedata.normalize("NFKC", text):
        if char.isalnum() or (word and unicodedata.category(char).startswith("M")):
            word.append(char)
        elif word:
            yield "".join(word).casefold()
            word.clear()
    if word:
        yield "".join(word).casefold()


def role_terms(role: str | None) -> set[str]:
    return set(_words(role or ""))


def coverage(terms: set[str], text: str | None) -> float:
    if not terms or not text:
        return 0.0
    return len(terms.intersection(_words(text))) / len(terms)


@dataclass(frozen=True)
class Need:
    aliases: re.Pattern
    hint: str
    facets: tuple[re.Pattern, ...]

    def strength(self, text: str) -> float:
        # Two independent signals saturate the bonus. Repetition does not count.
        return min(1.0, .5 * sum(bool(f.search(text)) for f in self.facets))


def _need(aliases: str, hint: str, *facets: str) -> Need:
    def pattern(options):
        return re.compile(r"\b(?:" + options + r")\b", re.I)
    return Need(pattern(aliases), hint, tuple(map(pattern, facets)))


# Decision types, with alternate evidence for each part of the decision.
NEEDS = (
    _need("finance|financial|budget|accounting|accountant|cfo|finops|spend|overages?",
          "pricing billing",
          r"pricing|prices?|costs?|fees?|rates?|dues|usd|eur|inr",
          r"per (?:seat|unit|user|month|year|visitor)|monthly|annually|each month|subscription",
          r"bill(?:ed|ing)?|charg(?:ed|es?)|overages?|discounts?|invoices?"),
    _need("engineering|software engineer|developer relations|integration|architectural|capacity",
          "technical limits",
          r"api|sdk|endpoint[s]?|integration|protocols?",
          r"quotas?|limits?|throttl\w*|concurren\w*|requests per|throughput",
          r"payloads?|maximum|exceed|dependencies|compatib\w*"),
    _need("security|infosec|cybersecurity|ciso|threat|access control",
          "access controls encryption",
          r"access controls?|permissions?|privileges?|authorization|isolation|rbac",
          r"authenticat\w*|tokens?|credentials?|sso|mfa|passkeys?",
          r"encrypt\w*|tls|at rest|in transit|vulnerabilit\w*"),
    _need("privacy|dpo|data protection|gdpr", "data retention deletion",
          r"retention|retained|storage period|residency",
          r"delet\w*|erase\w*|erasure|opt out", r"consent|personal data|subprocessors?|gdpr"),
    _need("legal|counsel|lawyer|compliance|attorney", "terms liability",
          r"terms|agreements?|contracts?|licen[cs]\w*", r"liability|indemn\w*|warrant\w*",
          r"jurisdiction|governing law|termination|compliance|written notice"),
    _need("procurement|purchasing|buyer|sourcing", "pricing contract terms",
          r"pricing|quotes?|discounts?|fees?", r"contract\w*|agreements?|renewals?",
          r"minimum order|commitment|vendors?|delivery|lead time"),
    _need("reliability|sre|devops|operations|uptime|incident response", "uptime recovery",
          r"uptime|availability|sla|service level", r"failover|recovery|backup\w*|restor\w*",
          r"incidents?|outages?|downtime|monitoring|alerts?"),
    _need("support|help desk|helpdesk|customer service", "troubleshooting resolution",
          r"troubleshoot\w*|errors?|symptoms?|diagnos\w*", r"fix\w*|resolv\w*|reset|workaround",
          r"tickets?|escalat\w*|contact|response time"),
)


@dataclass(frozen=True)
class Intent:
    literal: set[str]
    needs: tuple[Need, ...]

    def match(self, text: str | None) -> tuple[float, str]:
        if not text or not self.literal:
            return 0.0, ""
        if not self.needs:
            return coverage(self.literal, text), ""
        normalized = " ".join(_words(text[:4096]))
        return max((need.strength(normalized), need.hint) for need in self.needs)

    def evidence(self, text: str | None) -> float:
        return self.match(text)[0]


def intent_for(role: str | None) -> Intent:
    words = list(_words((role or "")[:512]))
    description = " ".join(words)
    # Prefer explicit roles, then infer from a description of the work.
    needs = [need for need in NEEDS if need.aliases.search(description)]
    if not needs and description:
        needs = [need for need in NEEDS if need.strength(description) == 1]
    return Intent(set(words), tuple(needs[:2]))


def subject_query(request: FindRequest, intent: Intent) -> str:
    if not intent.needs:
        return request.query
    subject = " ".join(FILLER.sub(" ", request.query).split())
    return subject or request.query


def discovery_query(request: FindRequest) -> str:
    intent = intent_for(request.role)
    if not intent.literal:
        return request.query
    if not intent.needs:
        return f"{request.query} {' '.join(request.role.split())[:96]}"
    subject = subject_query(request, intent)
    present = role_terms(subject)
    hints = dict.fromkeys(term for need in intent.needs for term in need.hint.split()
                          if term not in present)
    return " ".join([subject, *list(hints)[:4]])
