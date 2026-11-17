"""AWS Lambda for the Desk Hub Alexa Smart Home skill: forwards every Alexa directive to Home Assistant.

Alexa -> this Lambda (eu-west-1) -> https://<BASE_URL>/api/alexa/smart_home (Cloudflare Tunnel) -> Home Assistant -> MQTT -> lamp.
No secrets live here. The bearer token is the one Alexa obtained by account linking against Home Assistant's own OAuth
(/auth/authorize, /auth/token), and it arrives inside each directive.

Environment variables (set in the Lambda console):
  BASE_URL  required, e.g. https://ha.example.com (no trailing slash)
  DEBUG     optional, "true" to log the endpoint and the reported properties (never the token; leave off normally)
Runtime: Python 3.x, handler lambda_function.lambda_handler, timeout 10 s, trigger: Alexa Smart Home with the skill ID.
"""
import json
import logging
import os
import urllib.error
import urllib.request

log = logging.getLogger()
DEBUG = os.environ.get("DEBUG", "").lower() in ("1", "true", "yes")
log.setLevel(logging.DEBUG if DEBUG else logging.INFO)
TIMEOUT_S = 8   # leave headroom under the Lambda timeout so Alexa gets a proper error rather than a timeout
# Cloudflare's browser integrity check rejects urllib's default "Python-urllib/3.x" user agent (403, error 1010),
# so every call must carry its own.
USER_AGENT = "desk-hub-alexa-lambda/1.0"


def _token(directive):
    """The account-link token: endpoint scope for most directives, payload grantee/scope for discovery and auth."""
    for path in (("endpoint", "scope"), ("payload", "grantee"), ("payload", "scope")):
        node = directive
        for key in path:
            node = node.get(key) if isinstance(node, dict) else None
        if isinstance(node, dict) and node.get("token"):
            return node["token"]
    return None


def _error(directive, kind, message):
    header = directive.get("header", {})
    log.warning("error response %s: %s (directive %s.%s)", kind, message, header.get("namespace"), header.get("name"))
    event = {"header": {"namespace": "Alexa", "name": "ErrorResponse", "messageId": header.get("messageId", "error"),
                        "payloadVersion": "3"},
             "payload": {"type": kind, "message": message}}
    if header.get("correlationToken"):
        event["header"]["correlationToken"] = header["correlationToken"]
    if "endpoint" in directive:
        event["endpoint"] = {"endpointId": directive["endpoint"].get("endpointId", "")}
    return {"event": event}


def lambda_handler(event, context):
    directive = event.get("directive")
    if not isinstance(directive, dict) or directive.get("header", {}).get("payloadVersion") != "3":
        return _error(directive or {}, "INVALID_DIRECTIVE", "only payloadVersion 3 directives are supported")
    base_url = os.environ.get("BASE_URL", "").rstrip("/")
    if not base_url.startswith("https://"):
        return _error(directive, "INTERNAL_ERROR", "BASE_URL is not set to an https URL")
    token = _token(directive)
    if not token:
        return _error(directive, "INVALID_AUTHORIZATION_CREDENTIAL", "no account-link token in the directive")

    header = directive["header"]
    log.info("directive %s.%s", header.get("namespace"), header.get("name"))
    if DEBUG:
        log.debug("endpoint %s", directive.get("endpoint", {}).get("endpointId"))

    req = urllib.request.Request(f"{base_url}/api/alexa/smart_home", data=json.dumps(event).encode("utf-8"), method="POST",
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                                          "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        log.error("Home Assistant answered HTTP %s", e.code)
        if e.code in (401, 403):
            return _error(directive, "INVALID_AUTHORIZATION_CREDENTIAL", f"Home Assistant refused the token (HTTP {e.code})")
        return _error(directive, "INTERNAL_ERROR", f"Home Assistant answered HTTP {e.code}")
    except Exception as e:  # network, TLS, timeout, bad JSON
        log.error("could not reach Home Assistant: %s", type(e).__name__)
        return _error(directive, "BRIDGE_UNREACHABLE", "Home Assistant could not be reached")

    if DEBUG:
        # Never log the body as-is: Home Assistant echoes the bearer token back in event.endpoint.scope.
        props = [(p.get("namespace", "").split(".")[-1], p.get("name"), p.get("value"))
                 for p in body.get("context", {}).get("properties", [])]
        log.debug("response %s %s", body.get("event", {}).get("header", {}).get("name"), props)
    return body
