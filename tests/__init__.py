"""Tesztek utánzott mpv-vel: nem szól semmi, nem kell hozzá soundbar.

Futtatás a projekt mappájából:  .venv/bin/python -m unittest

A program saját mappáit (beállítások, zenetár, napló) még az importok előtt ideiglenes helyre
irányítjuk, hogy a tesztek a valódi adatokhoz ne férjenek hozzá.
"""

import atexit
import logging
import os
import shutil
import tempfile

_TMP = tempfile.mkdtemp(prefix="vinyl-teszt-")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
for _var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"):
    os.environ[_var] = os.path.join(_TMP, _var.lower())
os.environ["QT_QPA_PLATFORM"] = "offscreen"
logging.getLogger("vinyl").addHandler(logging.NullHandler())
logging.getLogger("vinyl").propagate = False
