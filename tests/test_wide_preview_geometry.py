import importlib.machinery
import importlib.util
from pathlib import Path
import tkinter as tk

from PIL import Image, ImageDraw
import pytest
from src.lyrics_feed import encode_banner


def test_banner_first_update_is_never_clipped_and_preserves_knob_labels():
    path=Path(__file__).resolve().parents[1]/"gui.pyw"
    loader=importlib.machinery.SourceFileLoader("n4_geometry_for_test",str(path))
    spec=importlib.util.spec_from_loader(loader.name,loader)
    module=importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    try:
        root=tk.Tk()
    except tk.TclError:
        pytest.skip("requires a Tk display")
    root.geometry("740x255+20000+20000")
    try:
        gui=module.N4ControlGUI.__new__(module.N4ControlGUI)
        gui.root=root
        gui._photo_refs={}
        event_targets=[]
        gui._bind_slot_events=lambda widget,kind,slot: event_targets.append((widget,kind,slot))
        gui._build_strip_preview(root)
        image=Image.new("RGB",(800,112))
        draw=ImageDraw.Draw(image)
        draw.rectangle((0,0,20,111),fill=(255,0,0))
        draw.rectangle((779,0,799,111),fill=(0,255,0))
        frame=encode_banner(image)
        for strip_w in (142,85,142):
            # No individual tile images have yet been requested.
            gui._show_lyric_banner(frame,strip_w)
            root.update()
            widget=gui._banner_preview
            photo=gui._photo_refs["lyric_banner"]
            assert widget.winfo_ismapped() and widget.winfo_manager()=="grid"
            assert (widget.winfo_width(),widget.winfo_height()) == (photo.width(),photo.height())
            assert widget.master.winfo_width() >= photo.width() == (4*strip_w+40)
            assert widget.master.winfo_height() >= photo.height()
            assert tuple(root.tk.call(str(photo),"get",3,photo.height()//2))[0] > 220
            assert tuple(root.tk.call(str(photo),"get",photo.width()-4,photo.height()//2))[1] > 220
            labels=[w for w,kind,_ in event_targets if kind=="knob" and isinstance(w,tk.Label) and w.cget("text")]
            assert len(labels)==4 and all(w.winfo_ismapped() for w in labels)
            assert all(not holder.winfo_ismapped() for holder in gui.knob_frames.values())
        gui._show_lyric_banner(None,142)
        root.update()
        assert not gui._banner_preview.winfo_ismapped()
        assert all(holder.winfo_ismapped() for holder in gui.knob_frames.values())
    finally:
        root.destroy()