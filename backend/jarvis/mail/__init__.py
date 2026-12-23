"""His mail: three accounts, read here, written only after his yes."""
from jarvis.mail.account import Account, accounts_path, example_file, find_account, load_accounts
from jarvis.mail.client import MailAuthError, Mailbox, MailError, MailUnavailable
from jarvis.mail.service import MAIL_TOOLS, MAIL_WRITE_TOOLS, MailService, describe, preview

__all__ = [
    "Account",
    "MAIL_TOOLS",
    "MAIL_WRITE_TOOLS",
    "MailAuthError",
    "MailService",
    "Mailbox",
    "MailError",
    "MailUnavailable",
    "accounts_path",
    "describe",
    "example_file",
    "find_account",
    "load_accounts",
    "preview",
]
