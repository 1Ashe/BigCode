"""Legacy path for the tmux pane backend."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.connections.process.panes.tmux")
