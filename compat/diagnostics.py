"""Legacy path for the doctor report; without adapters it probes with the local implementations."""
from bigcode.modes.doctor import *  # noqa: F401,F403
from bigcode.modes import doctor as _current


async def build_doctor_report(
    config, *, model_ref=None, probe=True, timeout=10.0, env=None, registry=None, skill_registry=None, mcp_manager=None,
):
    from bigcode.bootstrap import open_mcp
    from bigcode.connections.diagnostics import probe_provider
    from bigcode.connections.fs import LocalFileReader
    from bigcode.connections.process.sandbox import HostSandbox

    if mcp_manager is None:
        mcp_manager = open_mcp(config)
    return await _current.build_doctor_report(
        config, model_ref=model_ref, probe=probe, timeout=timeout, env=env, registry=registry,
        skill_registry=skill_registry, mcp_manager=mcp_manager, reader=LocalFileReader(),
        sandbox=HostSandbox(), probe_provider=probe_provider,
    )
