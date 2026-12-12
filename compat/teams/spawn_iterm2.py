"""Legacy path for the iTerm2 pane backend."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.connections.process.panes.iterm2")
