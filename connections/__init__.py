"""Adapters for what sits outside the agent: storage, MCP, Git, processes and configuration.

Each subpackage implements an interface declared in ``bigcode.coding``; only
``bigcode.bootstrap`` wires the concrete implementations into a session.
"""
