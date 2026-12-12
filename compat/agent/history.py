"""Legacy path for session history; without a files store it uses the local session files."""
from bigcode.coding.history import *  # noqa: F401,F403
from bigcode.coding.history import SessionHistory as _SessionHistory


class SessionHistory(_SessionHistory):
    def __init__(self, project_state_dir, session_id, files=None, *, transcript_path=None, persist_snapshot=True):
        if files is None:
            from bigcode.connections.storage.session_files import SessionFileStore

            files = SessionFileStore()
        super().__init__(project_state_dir, session_id, files, transcript_path=transcript_path, persist_snapshot=persist_snapshot)
