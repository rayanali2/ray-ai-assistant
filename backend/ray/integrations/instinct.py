"""Preparing a text message to Instinct, the owner's separate internship assistant.

Instinct is reached by text message and has no API. This only opens a message in Messages
with the words already in it. It never sends one, and it cannot apply to anything.
"""

import re
from urllib.parse import quote, urlsplit

from ray.config import get_settings
from ray.integrations import command
from ray.services.errors import ServiceError

MAX_CHARS = 1_200


def compose(company: str, role: str, link: str, notes: str) -> str:
    """The message, from only what was passed in."""
    link, company = link.strip(), company.strip()
    what = role.strip() + (f" at {company}" if company else "")
    if not link:
        lines = [f"Please look into this: {what}."]
    else:
        parts = urlsplit(link)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ServiceError("The posting link must be a web address starting with http.")
        lines = [f"Please look at this internship: {what}.", link]
    if notes.strip():
        lines.append(f"Notes: {notes.strip()}")
    return "\n".join(lines)[:MAX_CHARS]


def address(body: str, contact: str = "") -> str:
    number = re.sub(r"[^\d+]", "", contact)
    return f"sms:{number}?body={quote(body, safe='')}"


async def open_message(body: str) -> dict[str, object]:
    """Open the message for the person to read and send. Returns the text either way."""
    opened = False
    tool = command.find("open")
    if tool is not None:
        try:
            done = await command.run(
                [tool, address(body, get_settings().instinct_contact)], seconds=10
            )
            opened = done.code == 0
        except ServiceError:
            opened = False
    say = (
        "I opened a message to Instinct in Messages with this text. It has NOT been sent: "
        "you still have to press send, and nothing has been applied for."
        if opened
        else "I could not open Messages. Copy this text and send it to Instinct yourself. "
        "Nothing has been sent and nothing has been applied for."
    )
    return {"sent": False, "opened": opened, "message": body, "say": say}
