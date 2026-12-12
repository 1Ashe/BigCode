"""Legacy path for transcript replay; without a journal it uses the local session files."""
from bigcode.coding.context.transcript import *  # noqa: F401,F403
from bigcode.coding.context.transcript import Transcript as _Transcript


class Transcript(_Transcript):
    def __init__(self, path, journal=None):
        if journal is None:
            from bigcode.connections.storage.session_files import SessionFileStore

            journal = SessionFileStore()
        super().__init__(path, journal)
