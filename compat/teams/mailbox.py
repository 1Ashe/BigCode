"""Legacy path for mailbox messages; ``Mailbox`` is the file-backed implementation."""

from bigcode.coding.teams.mailbox import MailboxMessage, create_message  # noqa: F401
from bigcode.connections.storage.teams import FileMailbox as Mailbox  # noqa: F401
