"""Narrow verification of Microsoft's trusted ARC override on a Graph result.

Only service policy supplies trusted_sealers and microsoft_keys (selector to
base64 DER public key). No message-directed key lookups. Exchange validates
the intermediary and MIME body. We authenticate its signed result and bind
the signed sender and message headers to this delivery. This is not a MIME
validator. As for direct delivery, the tenant must protect its ingress headers.
"""
from __future__ import annotations

import base64
from email import policy
import re
from typing import Any, Mapping

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa


_SEAL = "arc-seal"
_AMS = "arc-message-signature"
_AAR = "arc-authentication-results"
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_DOMAIN = rf"(?:{_LABEL}\.)+{_LABEL}"


def _require(condition):
    if not condition:
        raise ValueError("Unverified Microsoft ARC override")


def _public_key(data):
    _require(isinstance(data, str) and 0 < len(data) <= 1024)
    try:
        key = serialization.load_der_public_key(base64.b64decode(data, validate=True))
    except (ValueError, UnsupportedAlgorithm):
        raise ValueError("Invalid Microsoft ARC public key") from None
    _require(isinstance(key, rsa.RSAPublicKey) and 2048 <= key.key_size <= 4096)
    return key


def validate_arc_policy(config):
    """Allow exact domains and overlapping public keys for selector rotation."""
    _require(isinstance(config, dict) and set(config) == {"trusted_sealers", "microsoft_keys"})
    domains, keys = config["trusted_sealers"], config["microsoft_keys"]
    _require(isinstance(domains, list) and 1 <= len(domains) <= 16
             and all(isinstance(d, str) and len(d) <= 253 and re.fullmatch(_DOMAIN, d)
                     and d != "microsoft.com" for d in domains)
             and len(set(domains)) == len(domains))
    _require(isinstance(keys, dict) and 1 <= len(keys) <= 4)
    for selector, data in keys.items():
        _require(isinstance(selector, str) and re.fullmatch(_LABEL, selector))
        _public_key(data)


def _tags(value):
    tags = {}
    for field in value.removesuffix(";").split(";"):
        name, eq, raw = field.strip().partition("=")
        _require(eq and re.fullmatch("[a-z]+", name) and name not in tags and raw.strip())
        tags[name] = raw.strip()
    return tags


def _decode(value):
    return base64.b64decode(value.replace(" ", ""), validate=True)


def _verify_signed_fields(key, rows, signature, tags):
    # RFC 6376 relaxed header canonicalization. Only the signature being
    # checked has its b= value elided and lacks the final CRLF.
    name, raw = signature
    unsigned, count = re.subn(r"(^|; *)b=[^;]*", r"\1b=", raw)
    _require(count == 1)
    signed = "\r\n".join(k + ":" + v for k, v in [*rows, (name, unsigned.rstrip())])
    key.verify(_decode(tags["b"]), signed.encode("ascii"), padding.PKCS1v15(), hashes.SHA256())


def _authenticate_microsoft(rows, first, last, keys, message, address):
    # RFC 8617 section 5.1.1. Each set is signed AAR, AMS, AS, oldest first.
    seal, ams = _tags(last[0][1]), _tags(last[1][1])
    _require(seal["cv"] == "pass" and set(seal) <= {"i", "a", "d", "s", "t", "cv", "b"})
    for tags in (seal, ams):
        _require(tags["i"] == "2" and tags["a"] == "rsa-sha256"
                 and tags["d"] == "microsoft.com" and tags["s"] in keys)
    _verify_signed_fields(_public_key(keys[seal["s"]]), [*first[::-1], last[2], last[1]], last[0], seal)

    # A seal authenticates the results and the AMS, not the From field itself.
    _require(ams["c"] in ("relaxed/relaxed", "relaxed/simple", "relaxed")
             and "l" not in ams and len(_decode(ams["bh"])) == 32)
    names = [name.strip().lower() for name in ams["h"].split(":")]
    _require(1 <= len(names) <= 64 and all(re.fullmatch(r"[a-z0-9-]+", n) for n in names))
    fields = {}
    for row in rows:
        fields.setdefault(row[0], []).append(row)
    for name in ("from", "message-id", "subject", "date"):
        _require(name in names and len(fields.get(name, [])) == 1)
    _require(re.fullmatch(r"<[^<>\s]+@[^<>\s]+>", fields["message-id"][0][1])
             and fields["message-id"][0][1] == message.get("internetMessageId")
             and fields["subject"][0][1] == message.get("subject"))
    signed = [fields[name].pop() for name in names if fields.get(name)]
    _verify_signed_fields(_public_key(keys[ams["s"]]), signed, last[1], ams)
    author = policy.default.header_factory("From", next(v for k, v in signed if k == "from"))
    _require(not author.defects and len(author.addresses) == 1 and len(author.groups) == 1
             and author.groups[0].display_name is None
             and author.addresses[0].addr_spec.lower() == address.lower())


def _results(text):
    # Comments never supply a method, an aligned identity or a reason code.
    plain = re.sub(r"\([^()]*\)", " ", text.lower())
    _require(not any(c in plain for c in '()"\\'))
    parts = [" ".join(p.split()) for p in plain.split(";") if p.strip()]
    result = {}
    for part in parts:
        method, eq, value = part.partition("=")
        _require(eq and method not in result and re.fullmatch("[a-z][a-z0-9_-]*", method))
        _require(not re.search(r" (?:dkim|dmarc|compauth|arc|spf) *=", value))
        result[method] = value
    return result


def _aligned(result, outcome, prop, domain):
    return (result.startswith(outcome + " ")
            and re.findall(r"(?:^| )" + re.escape(prop) + r"=([^ ]+)", result) == [domain])


def _trusted_verdict(first, last, final, domain):
    _require(first.startswith("i=1;") and last.startswith("i=2;"))
    original = _results(first.split(";", 2)[2])
    _require(_aligned(original["dkim"], "pass", "header.d", domain)
             and _aligned(original["dmarc"], "pass", "header.from", domain))
    _, issuer, results = last.lower().split(";", 2)
    _require(issuer.strip() in {"mx.microsoft.com", "mx.microsoft.com 1"})
    # oda=1 is meaningful only inside Microsoft's signed arc=pass evaluation.
    arc, = [p.strip() for p in results.split(";") if p.strip().startswith("arc=")]
    match = re.fullmatch(r"arc=pass \(([^()]*)\)", arc)
    _require(match and match[1].split().count("oda=1") == 1
             and len(re.findall(r"\boda\s*=", match[1])) == 1)
    microsoft, delivery = _results(results), _results(final)
    _require(microsoft["arc"] == "pass" and delivery["compauth"] == "pass reason=130")
    for verdict in (microsoft, delivery):
        _require(_aligned(verdict["dkim"], "fail", "header.d", domain)
                 and _aligned(verdict["dmarc"], "fail", "header.from", domain))


def verified_override(message: Mapping[str, Any], address: str, config, ingress, position, source) -> bool:
    """Accept only a complete, ordered intermediary -> Microsoft pair."""
    try:
        validate_arc_policy(config)
        rows = [(h["name"].lower(), re.sub(r"[ \t\r\n]+", " ", h["value"]).strip(" "))
                for h in message["internetMessageHeaders"]]
        (outer, edge), (inner, _) = ingress
        # The upper delivery source may be an internal Exchange relay.
        if source != edge:
            _require(re.fullmatch(rf"{_DOMAIN}\.prod\.outlook\.com", source)
                     and any(re.search(r"(?:^| )(?:from|by) " + re.escape(source) + r" ", v.lower())
                             for k, v in rows[:outer] if k == "received"))
        indices = [i for i, (k, _) in enumerate(rows) if k.startswith("arc-")]
        _require([rows[i][0] for i in indices] == [_SEAL, _AMS, _AAR] * 2
                 and indices[2] < position < outer < indices[3] and indices[5] < inner)
        last = [rows[i] for i in indices[:3]]
        first = [rows[i] for i in indices[3:]]
        seal, signature = _tags(first[0][1]), _tags(first[1][1])
        _require(seal["d"] in config["trusted_sealers"] and signature["d"] == seal["d"]
                 and seal["i"] == signature["i"] == "1" and seal["cv"] == "none")
        for tags in (seal, signature):
            _require(tags["a"] == "rsa-sha256" and tags["s"] and len(_decode(tags["b"])) >= 128)
        _require("from" in signature["h"].lower().replace(" ", "").split(":")
                 and len(_decode(signature["bh"])) == 32 and "l" not in signature)
        _authenticate_microsoft(rows, first, last, config["microsoft_keys"], message, address)
        _trusted_verdict(first[2][1], last[2][1], rows[position][1], address.lower().split("@")[1])
        return True
    except (InvalidSignature, UnsupportedAlgorithm, ValueError, KeyError, IndexError):
        return False
