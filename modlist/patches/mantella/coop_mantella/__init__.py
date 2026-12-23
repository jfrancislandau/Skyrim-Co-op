"""Co-op fixes inside Mantella.exe. The "mantella" recipe in modlist/install.json puts this folder there. See MANTELLA.md.

Mantella's own code is packed in the exe, but it loads gradio (its settings page) from plain files at every start, and
the recipe adds "import coop_mantella" to gradio's first file. All of Mantella is loaded when it starts its web server:
at that moment each other file here runs, one fix per file, each with a function apply(). If one fails, for example
after a Mantella update, the Mantella window and logging.log say so and Mantella works as it does without that fix.
"""
import importlib
import logging
from pathlib import Path

import uvicorn

app = None   # Mantella's web server (FastAPI), set before the fixes run
_run = uvicorn.run


def _start(server, *args, **kwargs):
    global app
    app = server
    log = logging.getLogger("Mantella")
    for name in sorted(p.stem for p in Path(__file__).parent.glob("*.py") if p.stem != "__init__"):
        try:
            importlib.import_module(f"{__name__}.{name}").apply()
            log.info(f"Co-op fix on: {name}")
        except Exception:
            log.exception(f"Co-op fix NOT on: {name}. Mantella works without it.")
    return _run(server, *args, **kwargs)


uvicorn.run = _start
