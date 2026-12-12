"""Legacy path for the system prompt; without a reader it reads the local disk."""
from bigcode.coding.context.system_prompt import *  # noqa: F401,F403
from bigcode.coding.context import system_prompt as _current


def _local_reader():
    from bigcode.connections.fs import LocalFileReader

    return LocalFileReader()


def build_system_prompt(
    *, cwd, tool_names, instruction_paths, role_instruction=None, repo_root=None,
    permission_mode="default", memory_content="", reader=None,
):
    if reader is None:
        reader = _local_reader()
    return _current.build_system_prompt(
        cwd=cwd, tool_names=tool_names, instruction_paths=instruction_paths, role_instruction=role_instruction,
        repo_root=repo_root, permission_mode=permission_mode, memory_content=memory_content, reader=reader,
    )


def build_environment_context(*, config, registry, model_ref=None, capabilities=None, reader=None):
    if reader is None:
        reader = _local_reader()
    return _current.build_environment_context(
        config=config, registry=registry, model_ref=model_ref, capabilities=capabilities, reader=reader
    )
