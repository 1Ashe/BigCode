"""Legacy path for session snapshots and their on-disk index."""

from bigcode.coding.snapshot import *  # noqa: F401,F403
from bigcode.coding.snapshot import DEFAULT_MAX_SESSION_AGE_DAYS
from bigcode.connections.storage.session_files import SessionFileStore as _Store


def next_session_id(project_state_dir):
    return _Store().next_session_id(project_state_dir)


def save_session_snapshot(project_state_dir, snapshot):
    return _Store().save_snapshot(project_state_dir, snapshot)


def load_session_snapshot(project_state_dir, session_id):
    return _Store().load_snapshot(project_state_dir, session_id)


def list_session_snapshots(project_state_dir):
    return _Store().list(project_state_dir)


def cleanup_old_sessions(project_state_dir, *, max_age_days=DEFAULT_MAX_SESSION_AGE_DAYS):
    _Store().cleanup(project_state_dir, max_age_days=max_age_days)
