import importlib.machinery
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
import tkinter as tk
from tkinter import ttk


def _gui_module():
    path = Path(__file__).resolve().parents[1] / "gui.pyw"
    loader = importlib.machinery.SourceFileLoader("n4_inspector_for_test", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_real_tk_inspector_rounds_inputs_and_retains_native_controls():
    gui = _gui_module()
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("requires a Tk display")
    root.geometry("740x255+20000+20000")
    root.configure(bg=gui.SURFACE)
    try:
        clicks = []
        stub = SimpleNamespace(
            root=root, inspector_pane=root,
            _clear_selected_slot=lambda: None,
            _apply_inspector_changes=lambda: None,
            _on_inspector_action_changed=lambda: clicks.append("selected"),
            _pick_slot_icon=lambda _: None,
        )
        gui.N4ControlGUI._apply_theme(stub)
        gui.N4ControlGUI._build_inspector_pane(stub)
        stub.cmb_action.combo.configure(values=("Action one", "Action two"))
        stub.var_slot_action.set("Action two")
        stub.var_slot_label.set("VRC")
        gui.N4ControlGUI._rebuild_param_fields(
            stub, {"fields": [("scene", "Scene", "text", "")]}, {"scene": "VRC"},
        )
        root.update()
        controls = []
        stack = [root]
        while stack:
            current = stack.pop()
            if isinstance(current, gui._MaterialField):
                controls.append(current)
            stack.extend(current.winfo_children())
        entries = [field for field in controls if isinstance(field, gui.MaterialEntry)]
        combos = [field for field in controls if isinstance(field, gui.MaterialCombobox)]
        assert (len(entries), len(combos)) == (5, 3)
        for field in controls:
            w, h = field.winfo_width(), field.winfo_height()
            assert 20 < w and 20 < h < 43
            assert field.cget("highlightthickness") == 0
            photo = field._frame_photo
            # Check actual Tk image alpha: corners transparent, edge and center painted.
            transparent = lambda x, y: bool(root.tk.getboolean(root.tk.call(str(photo), "transparency", "get", x, y)))
            assert all(transparent(x,y) for x,y in ((0,0),(w-1,0),(0,h-1),(w-1,h-1)))
            assert not transparent(w//2,0) and not transparent(w//2,h//2)
        assert all(isinstance(field.entry, tk.Entry) for field in entries)
        assert all(isinstance(field.combo, ttk.Combobox) and field.combo.instate(("readonly",)) for field in combos)
        assert stub.cmb_action.current() == 1
        stub.cmb_action.combo.current(0)
        stub.cmb_action.combo.event_generate("<<ComboboxSelected>>")
        root.update()
        assert stub.var_slot_action.get() == "Action one" and clicks == ["selected"]
        field = entries[0]
        field.entry.event_generate("<FocusIn>")
        root.update()
        assert field._skin_key[-1] is True
        frame_photo = field._frame_photo
        field._paint()
        assert field._frame_photo is frame_photo
        field.entry.event_generate("<FocusOut>")
        root.update()
        assert field._skin_key[-1] is False
        assert stub.var_slot_label.get() == stub._param_vars["scene"].get() == "VRC"
    finally:
        root.destroy()
