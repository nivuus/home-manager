"""Wire format of the agent's WebSocket API: the session and one command.

The agent is the mqtt system agent (nivuus/mqtt), src/websocket/sessionProtocol.ts.
Its session goes:

    server: {"type": "auth_required", ...}
    client: {"type": "auth", "token": ...}
    server: {"type": "auth_result", "success": bool}   (wrong token: closed, 1008)
    server: {"id": "welcome", "success": true, ...}
    client: {"id": <uuid>, "type": "action"|"query", "feature": ...,
             "action": ..., "params": {...}}
    server: {"id": <uuid>, "success": bool, "data"|"error": ...}

This module imports neither Home Assistant nor aiohttp: it is what `make test`
checks with python3 alone. Commands carry passphrases, so nothing here logs,
and no error raised here quotes a value -- only the agent's own reasons.

nivuus_vpn/payloads.py holds the same session rules for the `vpn` feature. Two
custom integrations cannot share a module without one depending on the other,
so the rules are stated twice; tests/test_wizard_actions.py checks both against
the same cases.
"""
from __future__ import annotations

from typing import Any
from uuid import uuid4

# RFC 6455 policy violation: the agent's answer to a wrong or missing token.
CLOSE_POLICY_VIOLATION = 1008


class AgentError(Exception):
    """The agent refused or failed the command; ``reason`` is its own words."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ProtocolError(AgentError):
    """The agent answered something this client does not understand."""


class AuthRejected(Exception):
    """The agent refused the token."""


def command(kind: str, feature: str, action: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """One command, with a fresh id for matching its reply."""
    return {
        "id": str(uuid4()),
        "type": kind,
        "feature": feature,
        "action": action,
        "params": params or {},
    }


def auth_message(token: str) -> dict[str, str]:
    return {"type": "auth", "token": token}


def is_auth_required(message: Any) -> bool:
    return isinstance(message, dict) and message.get("type") == "auth_required"


def check_auth_result(message: Any) -> None:
    """Accept a successful auth_result; raise on a refusal or anything else."""
    if not isinstance(message, dict) or message.get("type") != "auth_result":
        raise ProtocolError("expected auth_result after the token")
    if message.get("success") is not True:
        raise AuthRejected(str(message.get("error") or "token refused"))


def reply_for(message: Any, command_id: str) -> tuple[bool, Any]:
    """Is ``message`` the reply to ``command_id``? ``(True, data)`` when it is.

    ``(False, None)`` for what the agent may legitimately send in between: the
    welcome that follows authentication, broadcast events, replies to other
    commands. A reply with id ``error`` is the agent saying it could not read
    the command at all; waiting for the command's own id would only end in a
    timeout, so it raises like a failed reply does.
    """
    if not isinstance(message, dict):
        raise ProtocolError("the agent sent a message that is not a JSON object")
    message_id = message.get("id")
    if message_id not in (command_id, "error"):
        return False, None
    if message.get("success") is True and message_id == command_id:
        return True, message.get("data")
    raise AgentError(str(message.get("error") or "the agent reported a failure"))


def close_error(code: int | None, reason: str) -> Exception:
    """What the agent closing the socket means, as the exception to raise."""
    if code == CLOSE_POLICY_VIOLATION:
        return AuthRejected(reason or "token refused")
    text = f"the agent closed the connection ({code if code is not None else 'no code'}"
    text += f": {reason})" if reason else ")"
    return AgentError(text)
