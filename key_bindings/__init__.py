# Mini Dock app entry point: the app manager loads this package and looks up
# NAME and the lifecycle hooks here. The implementation lives in key_bindings.py.
from .key_bindings import NAME, on_boot, on_start, on_resume, on_pause, on_stop
