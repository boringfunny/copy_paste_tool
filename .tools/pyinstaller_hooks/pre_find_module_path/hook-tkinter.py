def pre_find_module_path(hook_api):
    # Local override: the bundled Python layout has Tcl/Tk files present, but
    # PyInstaller's availability probe marks it as broken in this environment.
    # Keep tkinter discoverable and provide Tcl/Tk paths via runtime hook.
    return
