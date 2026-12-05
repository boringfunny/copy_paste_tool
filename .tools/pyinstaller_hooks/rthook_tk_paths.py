import os
import sys

base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
os.environ.setdefault("TCL_LIBRARY", os.path.join(base, "_tcl_data"))
os.environ.setdefault("TK_LIBRARY", os.path.join(base, "_tk_data"))
