"""Which device a sentence is about, decided by the words and not by parser order.

The phone parser and the television parser each refuse a sentence that does not name
their device, so whichever runs first wins the sentence that names both. That is how
«اربط بالتلفون» reached the television: the word «بالتلفون» was not in the phone's
list, the phone refused, the TV parser took the pairing verb, and the answer he got
was the television's timeout line.

Here the words decide before either parser runs:

* one device named  -> that device, and the other parser is never asked;
* both named        -> the device attached to the verb («اربط الموبايل على
  التلفزيون» is the phone), and when there is no verb to attach to, a question
  instead of a guess;
* neither named     -> None, so the sentence stays the laptop's.
"""

from __future__ import annotations

from typing import Literal

from jarvis.devices import arabic

DeviceChoice = Literal["phone", "tv", "ask"]

WHICH_DEVICE_AR = "تحب أربط التلفزيون ولا الموبايل؟"
WHICH_DEVICE_EN = "Do you mean the TV or the phone?"


def route_device(message: str) -> DeviceChoice | None:
    """phone | tv | ask | None - the one decision the chat route needs."""
    status, _matches = arabic.device_of(message)
    if status is None:
        # «اربط» alone: a pairing verb with no device. Ask, never guess - «وصل» and
        # «اتصل» are ordinary words ("وصلت البيت"), so only these two count.
        if arabic.verb_index(message, ("اربط", "اقرن", "اربطلي", "pair")) is not None:
            return "ask"
        return None
    if status == "both":
        picked = arabic.nearest_to_verb(message)
        return picked if picked in ("phone", "tv") else "ask"
    return "phone" if status == "phone" else "tv"


def which_device_question(arabic_text: bool = True) -> str:
    return WHICH_DEVICE_AR if arabic_text else WHICH_DEVICE_EN


__all__ = ["DeviceChoice", "route_device", "which_device_question", "arabic"]
