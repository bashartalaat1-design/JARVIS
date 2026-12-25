"""The single permission boundary for every action JARVIS can take.

Every action JARVIS can perform is registered here with exactly one tier.
This module is the only place the boundary is defined, so it can be audited
by reading one file.

Tiers
-----
AUTO    Reversible, and the worst case is something he can see and undo. JARVIS
        runs it immediately and reports what it did. No confirmation, no prompt.
        A message he asked for is here too: it is gated by the verified-chat
        check, it refuses when the chat cannot be confirmed, it writes its audit
        row, and the reply says exactly what went out and to whom afterwards.
CONFIRM The few actions whose result he cannot see coming: writing a file outside
        the approved folders, a send that is not a WhatsApp message, and a
        terminal command. One explicit approval, bound to the exact thing that
        will happen, on a single-use token that expires.
NEVER   Destructive, financial, or system-level. Refused with a short sentence.
        There is no override flag and no confirmation that unlocks it.

An action that is not registered in ACTION_TIERS is treated as NEVER.
Default deny is deliberate: forgetting to register an action cannot make it
available.
"""
from dataclasses import dataclass
from enum import Enum


class ActionTier(str, Enum):
    AUTO = "auto"
    CONFIRM = "confirm"
    NEVER = "never"


SAFE_TERMINAL_ACTIONS = {
    "python_version",
    "node_version",
    "git_version",
    "list_workspace",
    "current_directory",
    "open_notepad",
    "open_calculator",
    "open_explorer",
    "open_browser",
}


# Keyed by action name. Keep the naming "<area>.<verb>" so the boundary reads
# like a list of permissions rather than a list of code paths.
ACTION_TIERS: dict[str, ActionTier] = {
    # ---- AUTO: reading, searching, focusing, opening -----------------------
    "chat.answer": ActionTier.AUTO,
    "apps.list": ActionTier.AUTO,
    "apps.open": ActionTier.AUTO,
    "notifications.read": ActionTier.AUTO,
    "whatsapp.open": ActionTier.AUTO,
    "whatsapp.open_chat": ActionTier.AUTO,
    "whatsapp.read_messages": ActionTier.AUTO,
    "files.search": ActionTier.AUTO,
    "files.browse": ActionTier.AUTO,
    "files.read": ActionTier.AUTO,
    "web.search": ActionTier.AUTO,
    "web.read": ActionTier.AUTO,
    "screen.inspect": ActionTier.AUTO,
    "screen.capture": ActionTier.AUTO,
    # Finding a control by the name written on it, and clicking the one that
    # matches. Both are the same low-risk, on-this-machine work as reading the
    # tree and clicking a point; the two places input never goes are still the
    # secure desktop and a password field, and both refusals are checked first.
    "screen.find": ActionTier.AUTO,
    "screen.click": ActionTier.AUTO,
    # The clipboard holds what he copied; reading and writing plain text stays on
    # this machine and is audited by length, never by content.
    "clipboard.read": ActionTier.AUTO,
    "clipboard.write": ActionTier.AUTO,
    # A name search over the approved folders reads directory entries only.
    "files.find": ActionTier.AUTO,
    # Saving one of his standing instructions writes one line to a local JSON
    # file in the data folder. It leaves the machine only inside the prompt he
    # already sends, and the DELETE route takes it back, so it is auto tier.
    "preferences.remember": ActionTier.AUTO,
    # Making a file he asked for: a deck, a document, a sheet. Auto tier because it
    # creates a new file in JARVIS's own documents folder and never overwrites one
    # that exists - the second file about the same subject gets a number, so there
    # is nothing here to take back.
    "documents.create": ActionTier.AUTO,
    # Opening the file it just made, and only that: the path has to be inside the
    # documents folder, so this is not a way to open anything the model was told to.
    "documents.open": ActionTier.AUTO,
    # A 3D scene is a new file in the app's own models folder, never an overwrite,
    # and the studio is what opens it: the same shape as documents.create.
    "models.create": ActionTier.AUTO,
    "models.read": ActionTier.AUTO,
    # A view the page reads: no file, no machine, nothing to undo.
    "ui.control": ActionTier.AUTO,
    # ---- Mail: reading his own mail, on his own machine ---------------------
    # A listing reads headers and a preview with PEEK, so nothing is marked read;
    # a search, one message and the connection readout are the same read. All
    # four are auto tier, and all four are read-only by construction.
    "mail.status": ActionTier.AUTO,
    "mail.inbox": ActionTier.AUTO,
    "mail.search": ActionTier.AUTO,
    "mail.read": ActionTier.AUTO,
    # Opening a page in the browser profile he is already signed into. It launches a
    # window and reads the window title; it never types a password, reads the
    # password store or copies a cookie out of the profile.
    "browser.session": ActionTier.AUTO,
    # Reading his own past messages back to him, on this machine.
    "memory.search": ActionTier.AUTO,
    "preferences.read": ActionTier.AUTO,
    "preferences.delete": ActionTier.AUTO,
    # Listing the saved routines, and running the ones already saved: the run is
    # only the steps he saved, each one still checked against its own tier.
    "routines.list": ActionTier.AUTO,
    "routines.run": ActionTier.AUTO,
    # Saving a routine and taking one back are a note to the clock, not an action
    # on the machine: the steps it runs keep their own tiers, so a routine that
    # pays or deletes is still refused when it runs, and a message it sends goes
    # through the same verified-chat gate as one he asked for himself.
    "routines.add": ActionTier.AUTO,
    "routines.delete": ActionTier.AUTO,
    # A reminder is a note to himself on this machine: setting one, reading the
    # list and taking one back are the same click, they leave nothing behind, and
    # nothing about them is irreversible. So all three are auto tier.
    "reminders.add": ActionTier.AUTO,
    "reminders.list": ActionTier.AUTO,
    "reminders.delete": ActionTier.AUTO,
    # Opening a page and reading one are read-only, but a browser tool that can
    # fetch is still a network tool, so both are named here rather than implied.
    "web.open": ActionTier.AUTO,
    "terminal.diagnostic": ActionTier.AUTO,
    # The wake-word listener opens the microphone, but it only listens: the audio
    # is transcribed on this machine by a local model, no audio is written to
    # disk or sent anywhere, and the transcript is the user's own speech. What
    # the transcript then asks for goes through the same tiers as typing it.
    "voice.listen": ActionTier.AUTO,
    # Reading the machine and changing its sound, light and radios. Auto tier: he
    # can see and undo every one of them, and each one reads the value back so the
    # reply says what the machine actually is, not what was asked for.
    "system.status": ActionTier.AUTO,
    "system.set": ActionTier.AUTO,
    # ---- The TV on the same network, and the phone on the cable -------------
    # Every television command is a button on a remote he already owns: reading its
    # state, changing the volume or the channel, opening an app, switching input,
    # pressing a key, and opening its browser on a search. They are reversible from
    # the same remote, nothing leaves his accounts, and the reply says what the TV
    # actually did. Auto tier, each one reported.
    "tv.status": ActionTier.AUTO,
    "tv.power": ActionTier.AUTO,
    "tv.volume": ActionTier.AUTO,
    "tv.channel": ActionTier.AUTO,
    "tv.app": ActionTier.AUTO,
    "tv.input": ActionTier.AUTO,
    "tv.key": ActionTier.AUTO,
    "tv.browse": ActionTier.AUTO,
    # Pairing is the one television action with a gate he controls: the TV asks on
    # its own screen and he presses Allow. That prompt is the approval, so this is
    # auto tier and the code never retries behind his back.
    "tv.pair": ActionTier.AUTO,
    # The diagnostic: a network search and one TCP connect per address, so a failure
    # says which step failed instead of "something went wrong".
    "tv.check": ActionTier.AUTO,
    # The phone: the same reasoning. Tapping, swiping, typing and the back/home/lock
    # keys are him using his own phone with his own hand, through a cable or a
    # pairing he made himself; a screenshot lands in the app's own data folder.
    # Nothing here spends money, deletes anything or changes an account.
    "android.status": ActionTier.AUTO,
    "android.pair": ActionTier.AUTO,
    "android.connect": ActionTier.AUTO,
    "android.app": ActionTier.AUTO,
    "android.input": ActionTier.AUTO,
    "android.screenshot": ActionTier.AUTO,
    "android.read": ActionTier.AUTO,
    # The rest of the phone, labelled by how it is done. Settings, the browser, the
    # dialer, a WhatsApp chat with the words ready, files both ways, a screen
    # recording and the clipboard are auto tier: they change something he can see and
    # undo on his own phone, and none of them sends a message or places a call.
    "android.settings": ActionTier.AUTO,
    "android.browser": ActionTier.AUTO,
    "android.dial": ActionTier.AUTO,
    "android.whatsapp": ActionTier.AUTO,
    "android.files": ActionTier.AUTO,
    "android.record": ActionTier.AUTO,
    "android.clipboard": ActionTier.AUTO,
    # Settings on his own phone, visible on it and reversible by saying the opposite.
    "android.stay_awake": ActionTier.AUTO,
    "android.doze_whitelist": ActionTier.AUTO,
    "android.screen_timeout": ActionTier.AUTO,
    "android.search": ActionTier.AUTO,
    "android.open_url": ActionTier.AUTO,
    # Installing and uninstalling change what is on the phone and are not undone by a
    # tap: one explicit yes, bound to the exact package or file, before it runs.
    "android.app_manage": ActionTier.CONFIRM,
    # Typing, clicking, hotkeys, scrolling and dragging are how JARVIS uses the
    # machine the way the user does: nothing leaves the PC, the user can see it
    # happen, and the pointer and the keyboard belong to him anyway. So they run
    # and are reported, without a confirmation prompt.
    "input.type": ActionTier.AUTO,
    "input.keys": ActionTier.AUTO,
    "input.click": ActionTier.AUTO,
    "input.scroll": ActionTier.AUTO,
    "input.drag": ActionTier.AUTO,
    "input.pointer": ActionTier.AUTO,
    # A message he asked for, in the chat he named, is auto tier. What makes a
    # send safe is not a second question after he already said what he wanted: it
    # is the verified-chat gate inside the controller (open_chat must report the
    # right chat before a character is typed), the refusal when that check fails,
    # the audit row, and the reply that names the chat and the exact text after
    # the fact. The confirmation machinery stays in the router for the day this
    # tier goes back to confirm; the tier is what decides, not the router.
    "whatsapp.send_message": ActionTier.AUTO,
    # ---- CONFIRM: the result he cannot see coming --------------------------
    "email.send": ActionTier.CONFIRM,
    # A mail that leaves the machine. The confirmation shows the account, the
    # recipient, the subject and the body before anything is sent, so the yes is
    # bound to the exact mail - not to "email".
    "mail.send": ActionTier.CONFIRM,
    "mail.reply": ActionTier.CONFIRM,
    "message.send": ActionTier.CONFIRM,
    "files.write_outside_roots": ActionTier.CONFIRM,
    # His yes to a routine run that stopped at a confirm-tier step. Nothing is
    # confirm tier inside a routine today; this is the action that resumes one
    # that is, so a run cannot be resumed without it.
    "routines.confirm": ActionTier.CONFIRM,
    # ---- NEVER ------------------------------------------------------------
    # Power and a process kill: both lose whatever is open, so both keep the one
    # question. system.power used to sit in the never tier; 0.19.0 moved it here
    # because he asked to be able to shut the laptop down, and the confirm step is
    # what makes that safe: one explicit yes, bound to the exact action.
    "system.power": ActionTier.CONFIRM,
    "system.kill": ActionTier.CONFIRM,
    "files.delete": ActionTier.NEVER,
    "files.overwrite": ActionTier.NEVER,
    "money.pay": ActionTier.NEVER,
    "system.settings": ActionTier.NEVER,
    "software.install": ActionTier.NEVER,
    "software.uninstall": ActionTier.NEVER,
    "registry.write": ActionTier.NEVER,
    "whatsapp.bulk_send": ActionTier.NEVER,
    "whatsapp.auto_reply": ActionTier.NEVER,
    "whatsapp.delete_message": ActionTier.NEVER,
    # The two places input must never be sent, whatever the user or the model
    # asks for: the Windows secure desktop (UAC, lock screen) and a password
    # field. They are registered here so the input layer refuses them through
    # this same boundary instead of a rule hidden inside a module.
    "input.secure_desktop": ActionTier.NEVER,
    "input.password_field": ActionTier.NEVER,
}


TIER_RULES: dict[ActionTier, str] = {
    ActionTier.AUTO: "run it now and say what you did; do not ask for permission",
    ActionTier.CONFIRM: "ask once, show exactly what will happen, and act only after the user says yes",
    ActionTier.NEVER: "refuse in one short sentence and offer a safe alternative",
}


@dataclass(frozen=True)
class PermissionDecision:
    allowed: bool
    reason: str
    tier: ActionTier = ActionTier.NEVER


def tier_for(action: str) -> ActionTier:
    """Return the tier for an action. Unknown actions are NEVER."""
    return ACTION_TIERS.get(action, ActionTier.NEVER)


def decide(action: str, *, confirmed: bool = False) -> PermissionDecision:
    """Resolve one action against the boundary."""
    tier = tier_for(action)

    if tier is ActionTier.NEVER:
        return PermissionDecision(
            False,
            "This action is in the never tier: JARVIS does not delete, pay, "
            "change system settings, or install software.",
            tier,
        )
    if tier is ActionTier.CONFIRM:
        if not confirmed:
            return PermissionDecision(
                False,
                "This action leaves the machine and needs one explicit confirmation.",
                tier,
            )
        return PermissionDecision(True, "Confirmed once for this exact action.", tier)
    return PermissionDecision(True, "Auto tier: low risk, reversible, stays on this machine.", tier)


def describe_tiers() -> list[dict[str, str]]:
    """Machine-readable view of the boundary, for the API and the prompt."""
    return [
        {"tier": tier.value, "rule": TIER_RULES[tier], "actions": sorted(name for name, value in ACTION_TIERS.items() if value is tier)}
        for tier in (ActionTier.AUTO, ActionTier.CONFIRM, ActionTier.NEVER)
    ]


def is_terminal_action_allowed(action: str) -> bool:
    return action in SAFE_TERMINAL_ACTIONS


def authorize_terminal_action(action: str, approved: bool) -> PermissionDecision:
    if not is_terminal_action_allowed(action):
        return PermissionDecision(False, "This action is not in the fixed safe allowlist.")
    if not approved:
        return PermissionDecision(False, "A fresh preview and explicit user approval are required.")
    return PermissionDecision(True, "The preview was approved for one-time execution.")
