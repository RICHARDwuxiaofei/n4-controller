"""Opt-in MBox-N4 page; no changes to the original driver, config, or firmware."""
from __future__ import annotations

import argparse
import importlib
import io
import json
import os
import re
import runpy
import sys
import time
import uuid
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent
SNAPSHOT = ROOT / "runtime" / "status.json"
LIVE_SNAPSHOT = ROOT / "runtime" / "status-live.json"
OFF_INBOX = ROOT / "private" / "port-off"
OFF_KNOBS = {3: "c3", 4: "a"}
DOUBLE_PRESS_MIN = 0.12  # Reject duplicate press-only HID frames.
DOUBLE_PRESS_MAX = 0.9
CONFIRM_HINTS = {True: "再按关闭", False: "再按开启"}
OFF_LABELS = {"on": "已开启", "already_on": "已开启", "off": "已关闭", "already_off": "已关闭", "shared": "共用保护",
              "unavailable": "未就绪", "failed": "未确认"}
UUID_HEX = re.compile(r"[0-9a-f]{32}")
PORTS = ("c1", "c2", "c3", "a")
TOTAL_KEY = 5
LABELS = ("C1", "C2", "C3", "USB-A")
COLORS = ((101, 213, 176), (99, 176, 245), (239, 174, 99), (192, 159, 236))
PAGE_NAME = "充电 · 10 Ultra"
PAGE = {"name": PAGE_NAME, "keys": {
    "9": {"action": "page_prev", "label": "上一页"}, "10": {"action": "page_next", "label": "下一页"}},
    "knobs": {},  # Reserved for per-port actions; navigation is keys 9/10 only.
    "_cuktech": True}


def snapshot(path=SNAPSHOT, *, expected_source=None):
    try:
        with path.open("rb") as handle:
            raw = handle.read(64 * 1024)
        data = json.loads(raw)
        if data["version"] != 1 or data["source"] not in {"mock", "live"}:
            return {}
        if expected_source is not None and data["source"] != expected_source:
            return {}
        if data["status"] != "ready" or not 0 <= time.time() - data["updated_at"] < 8:
            return {"source": data["source"], "ports": {}}
        if not isinstance(data["ports"], dict) or set(data["ports"]) != set(PORTS):
            return {}
        return data
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def num(value):
    return f"{value:.1f}" if isinstance(value, (int, float)) else "—"


def _plain_node(path):
    try:
        return not path.is_symlink() and not path.is_junction()
    except OSError:
        return False


def small_json(path):
    if not _plain_node(path.parent.parent) or not _plain_node(path.parent) or not _plain_node(path):
        return {}
    try:
        with path.open("rb") as handle:
            raw = handle.read(1025)
        if len(raw) > 1024:
            return {}
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, UnicodeError):
        return {}


def control_session(inbox=OFF_INBOX, *, now=None, toggle=False):
    now = time.time() if now is None else now
    marker = small_json(inbox / "session.json")
    stamp, session = marker.get("updated_at"), marker.get("session", "")
    if (type(marker.get("version")) is not int or marker["version"] != 1
            or not isinstance(session, str) or UUID_HEX.fullmatch(session) is None
            or type(stamp) not in (float, int) or not 0 <= now - stamp < 8
            or (toggle and marker.get("two_way") is not True)):
        return None
    return session


def enqueue_port_off(port, state, *, inbox=OFF_INBOX, now=None, toggle=False,
                     expected_enabled=None, expected_session=None):
    if port not in OFF_KNOBS.values() or state.get("source") != "live":
        return None, "仅只读"
    rows = state.get("ports", {})
    opposite = "a" if port == "c3" else "c3"
    row, other = rows.get(port, {}), rows.get(opposite, {})
    if row.get("combined_into") or row.get("combined_with") or other.get("combined_into") or other.get("combined_with") or other.get("active") is True:
        return None, "共用保护"
    if state.get("status") != "ready" or type(row.get("active")) is not bool or other.get("active") is not False:
        return None, "未就绪"
    now = time.time() if now is None else now
    if type(state.get("updated_at")) not in (float, int) or not 0 <= now - state["updated_at"] < 8:
        return None, "读数过期"
    session = control_session(inbox, now=now, toggle=toggle)
    if session is None:
        return None, "未解锁"
    if expected_session is not None and expected_session != session:
        return None, "请重新双击"
    enabled = row.get("enabled")
    if expected_enabled is not None and enabled is not expected_enabled:
        return None, "状态已变"
    if toggle and type(enabled) is not bool:
        return None, "开关未知"
    enable = toggle and enabled is False
    ask_id = uuid.uuid4().hex
    temp = inbox / (ask_id + ".pending")
    output = inbox / (ask_id + ".json")
    try:
        with temp.open("x", encoding="utf-8") as handle:
            request = {"version": 1, "session": session, "port": port, "requested_at": now}
            if enable:
                request["enable"] = True
            json.dump(request, handle)
        temp.replace(output)
    except OSError:
        return None, "提交失败"
    return (ask_id, session, now), ("开启中" if enable else "请求中")


def port_off_reply(request, port, *, inbox=OFF_INBOX, now=None):
    ask_id, session, at = request
    now = time.time() if now is None else now
    if not isinstance(ask_id, str) or UUID_HEX.fullmatch(ask_id) is None:
        return "未确认"
    ack = small_json(inbox / f"{ask_id}.result.json")
    stamp = ack.get("updated_at")
    status = ack.get("status")
    if (type(ack.get("version")) is int and ack["version"] == 1
            and ack.get("session") == session and ack.get("port") == port
            and type(stamp) in (int, float) and at <= stamp <= now
            and isinstance(status, str) and status in OFF_LABELS):
        return OFF_LABELS[status]
    return "未确认" if now - at >= 9 else None


def long_strip(state, renderer):
    """Draw once across the ordinary N4's full 800 × 112 live LCD layer."""
    from src.lyrics_feed import encode_banner

    canvas = Image.new("RGB", (800, 112), (18, 23, 31))
    draw = ImageDraw.Draw(canvas)
    for y in range(112):
        draw.line((0, y, 799, y), fill=(18 - y // 30, 23 - y // 25, 31 - y // 25))
    for x in (199, 399, 599):
        draw.line((x, 13, x, 98), fill=(57, 67, 82))
    top, figure, small = map(renderer.get_font, (21, 32, 17))
    values = state.get("ports", {})
    for i, port in enumerate(PORTS):
        left = i * 200 + 16
        right = i * 200 + 182
        row = values.get(port, {})
        active = row.get("active") is True
        shared = bool(row.get("combined_into"))
        enabled = row.get("enabled")
        if enabled is True:
            # One tinted band across this column, not separate hardware tiles.
            accent = COLORS[i]
            for y in range(112):
                tint = (0.22 - y * 0.00085)
                base = (18 - y // 30, 23 - y // 25, 31 - y // 25)
                draw.line((i * 200 + 1, y, i * 200 + 198, y),
                          fill=tuple(round(b + c * tint) for b, c in zip(base, accent)))
            color, watts_color, detail_color = accent, (250, 252, 255), (193, 211, 229)
        elif enabled is False:
            color, watts_color, detail_color = (112, 124, 141), (111, 122, 139), (100, 111, 126)
        else:
            color, watts_color, detail_color = (149, 164, 184), (188, 201, 218), (148, 164, 185)
        protocol = row.get("protocol")
        if not row:
            tag = "离线"
        elif enabled is False:
            tag = "已禁用"
        elif enabled is not True:
            tag = "开关未知"
        elif shared or row.get("combined_with"):
            tag = "共享"
        elif row.get("active") is False:
            tag = "已启用"
        elif isinstance(protocol, str) and not protocol.startswith("UNKNOWN"):
            tag = protocol.replace("_", " ")[:13]
        elif active:
            tag = "协议未知"
        else:
            tag = "待确认"
        tag = state.get("_off_notice", {}).get(port, tag)
        draw.ellipse((left, 19, left + 6, 25), fill=color)
        draw.text((left + 13, 22), LABELS[i], font=top, fill=color, anchor="lm")
        tag_font = small
        if draw.textlength(tag, font=tag_font) > 93:
            tag_font = renderer.get_font(14)
        if draw.textlength(tag, font=tag_font) > 96:
            tag = "协议未知"
        notice_color = (255, 213, 142) if tag in CONFIRM_HINTS.values() else color
        draw.text((right, 22), tag, font=tag_font, fill=notice_color, anchor="rm")
        if shared:
            main, detail = "合并至 C3", "不单独计量"
            font = renderer.get_font(26)
        else:
            value = num(row.get("power_w"))
            main = f"{value} W" if value != "—" else "— W"
            detail = f'{num(row.get("voltage_v"))} V  ·  {num(row.get("current_a"))} A' if row else "无实时数据"
            font = figure
        draw.text((left, 57), main, font=font, fill=watts_color, anchor="lm")
        draw.text((left, 91), detail, font=small, fill=detail_color, anchor="lm")

    banner = encode_banner(canvas)
    if banner is None:
        raise ValueError("Charger strip could not be encoded within the N4 frame limit")
    return banner


def frames(state, renderer):
    source = state.get("source")
    values = state.get("ports", {})
    watts = num(state.get("total_w"))
    key = renderer.render_key_tile(
        f"{watts} W" if values else "— W",
        ("模拟 · " if source == "mock" else "") + ("总功率" if values else "未连接"),
        active=bool(values), accent=(105, 221, 197) if source != "mock" else (231, 167, 89),
    )
    return {TOTAL_KEY: key}, long_strip(state, renderer)


def load_n4(n4):
    n4 = Path(n4).resolve()
    if not (n4 / "app.py").is_file() or not (n4 / "src" / "renderer.py").is_file():
        raise SystemExit("找不到现有 N4 工作目录")
    sys.path.insert(0, str(n4))
    os.chdir(n4)
    return importlib.import_module("app"), importlib.import_module("src.renderer")


def mixin(app, renderer, snapshot_reader=None, start_on_charger=False, allow_port_off=False, charger_slot=None, allow_port_toggle=False):
    allow_port_off = allow_port_off or allow_port_toggle

    class ChargerN4(app.N4App):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._off_requests = {}
            self._off_notices = {}
            self._off_last_input = {}
            self._off_last_button = {}
            self._off_arm = None
            if start_on_charger:
                self.page = self._charger_page_index(len(super()._current_profile()["pages"]))

        def _charger_page_index(self, stock_count):
            return stock_count if charger_slot is None else min(stock_count, charger_slot - 1)

        def _current_profile(self):
            original = super()._current_profile()
            return {**original, "pages": self.display_pages(original["pages"])}

        def display_pages(self, existing):
            index = self._charger_page_index(len(existing))
            return [*existing[:index], PAGE, *existing[index:]]

        def get_snapshot(self, **kwargs):
            snap = super().get_snapshot(**kwargs)
            if self._on_charger_page():
                snap["virtual_page_frames"] = self._charger_frames()
            return snap

        def _on_charger_page(self):
            return bool(self._current_page_data().get("_cuktech"))

        def _clear_off_arm(self):
            if getattr(self, "_off_arm", None) is not None:
                self._off_arm = None
                self._charger_next_read = 0

        def _switch_page(self, sd, target_page):
            self._clear_off_arm()
            return super()._switch_page(sd, target_page)

        def handle_touch_tap(self, sd, zone):
            if self._on_charger_page():
                self._clear_off_arm()
                return
            return super().handle_touch_tap(sd, zone)

        def handle_knob_press(self, sd, knob, pressed):
            if not self._on_charger_page():
                self._clear_off_arm()
                return super().handle_knob_press(sd, knob, pressed)
            if not pressed:
                return
            if not allow_port_off or knob not in OFF_KNOBS or snapshot_reader is None:
                self._clear_off_arm()
                return
            port = OFF_KNOBS[knob]
            now_mono = time.monotonic()
            if port in self._off_requests or now_mono - self._off_last_input.get(port, -100.0) < 1.5:
                self._clear_off_arm()
                return

            armed = self._off_arm
            last_button = self._off_last_button.get(port)
            self._off_last_button[port] = now_mono
            if last_button is not None and now_mono - last_button < DOUBLE_PRESS_MIN:
                return  # Continuous duplicate HID frames never accumulate into a double press.
            state = snapshot_reader()
            enabled = state.get("ports", {}).get(port, {}).get("enabled")
            session = control_session(toggle=allow_port_toggle)
            if state.get("source") != "live" or state.get("status") != "ready" or type(enabled) is not bool or session is None:
                self._clear_off_arm()
                self._off_notices[port] = ("未就绪", now_mono + 3)
                self._charger_next_read = 0
                return

            if (not armed or armed[0] != port or now_mono - armed[1] > DOUBLE_PRESS_MAX
                    or armed[2] is not enabled or armed[3] != session):
                self._off_notices.pop(port, None)
                self._off_arm = (port, now_mono, enabled, session)
                self._charger_next_read = 0
                return

            self._clear_off_arm()
            self._off_last_input[port] = now_mono
            request, notice = enqueue_port_off(port, state, toggle=allow_port_toggle,
                                               expected_enabled=enabled, expected_session=session)
            if request is not None:
                self._off_requests[port] = request
            self._off_notices[port] = (notice, now_mono + (12 if request is not None else 4))
            self._charger_next_read = 0

        def _read_charger_display(self, current):
            state = snapshot_reader() if snapshot_reader is not None else snapshot()
            if not allow_port_off:
                return state
            for port, request in tuple(self._off_requests.items()):
                notice = port_off_reply(request, port)
                if notice is not None:
                    self._off_requests.pop(port, None)
                    self._off_notices[port] = (notice, current + 5)
            notices = {p: msg for p, (msg, deadline) in self._off_notices.items() if deadline >= current}
            if self._off_arm:
                port, at, enabled, _ = self._off_arm
                if current - at >= DOUBLE_PRESS_MAX:
                    self._off_arm = None
                elif state.get("source") == "live" and state.get("status") == "ready":
                    notices[port] = CONFIRM_HINTS[enabled] if allow_port_toggle else CONFIRM_HINTS[True]
                    self._charger_next_read = min(getattr(self, "_charger_next_read", current + 1.0), at + DOUBLE_PRESS_MAX)
            return {**state, "_off_notice": notices}

        def _render_single_key(self, sd, key, refresh=True):
            if key == TOTAL_KEY and self._on_charger_page():
                image = self._charger_frames()[0][key]
                sd.set_key_image(key, image, refresh=refresh)
                self._charger_painted_total = (sd, image)
                return
            super()._render_single_key(sd, key, refresh=refresh)

        def render_strip_slot(self, sd, slot, refresh=True):
            if self._on_charger_page():
                # Knob redraws must never put individual tiles on our shared canvas.
                return
            super().render_strip_slot(sd, slot, refresh=refresh)

        def _put_charger_banner(self, sd, banner, refresh):
            if banner == getattr(self, "_painted_banner", None) and sd is getattr(self, "_charger_banner_device", None):
                if refresh:
                    sd.refresh()
                return False
            sd.set_strip_banner(banner, refresh=refresh)
            self._painted_banner = banner
            self._charger_banner_device = sd
            return True

        def render_all_strips(self, sd, refresh=True):
            if self._on_charger_page():
                self._put_charger_banner(sd, self._charger_frames()[1], refresh)
                return
            self._clear_off_arm()
            self._charger_banner_device = None
            super().render_all_strips(sd, refresh=refresh)

        def _charger_frames(self):
            current = time.monotonic()
            if current >= getattr(self, "_charger_next_read", 0):
                self._charger_next_read = current + 1.0
                state = self._read_charger_display(current)
                signature = (state.get("source"), state.get("total_w"), state.get("ports"), state.get("_off_notice"))
                if signature != getattr(self, "_charger_signature", None):
                    self._charger_pixels = frames(state, renderer)
                    self._charger_signature = signature
            return self._charger_pixels

        def _tick_player(self, sd):
            super()._tick_player(sd)
            if not self._on_charger_page():
                self._clear_off_arm()
                return
            keys, banner = self._charger_frames()
            key = keys[TOTAL_KEY]
            key_changed = (sd, key) != getattr(self, "_charger_painted_total", None)
            if key_changed:
                sd.set_key_image(TOTAL_KEY, key, refresh=False)
                self._charger_painted_total = (sd, key)
            banner_changed = self._put_charger_banner(sd, banner, False)
            if key_changed or banner_changed:
                sd.refresh()
                self._emit_snapshot()
    return ChargerN4


def preview(renderer, target, snapshot_reader=None):
    state = snapshot_reader() if snapshot_reader is not None else snapshot()
    keys, banner = frames(state, renderer)
    bottom = Image.open(io.BytesIO(banner)).convert("RGB").rotate(180)
    board = Image.new("RGB", (832, 270), (12, 18, 23))
    top = Image.open(io.BytesIO(keys[TOTAL_KEY])).convert("RGB").rotate(180)
    board.paste(top, (612, 12))
    board.paste(bottom, (16, 142))
    target.parent.mkdir(exist_ok=True)
    board.save(target)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--n4-root", type=Path, default=ROOT.parents[1])
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--gui", action="store_true", help="Launch the existing N4 control panel with the charger page.")
    parser.add_argument("--charger-page", action="store_true", help="Start on the charger page.")
    parser.add_argument("--charger-live", action="store_true", help="Use live telemetry only, never the demo snapshot.")
    controls = parser.add_mutually_exclusive_group()
    controls.add_argument("--charger-port-off", action="store_true", help="Physical knob 3/4 OFF only.")
    controls.add_argument("--charger-port-toggle", action="store_true", help="Physical knob 3/4 two-way switching for C3 or USB-A only.")
    parser.add_argument("--charger-slot", type=int, help="Insert the charger at this 1-based page number; default appends it.")
    args, passthrough = parser.parse_known_args()
    if args.charger_slot is not None and args.charger_slot < 1:
        parser.error("--charger-slot must be 1 or greater")
    if (args.charger_port_off or args.charger_port_toggle) and not args.charger_live:
        parser.error("Physical port control requires --charger-live")
    app, renderer = load_n4(args.n4_root)
    reader = (lambda: snapshot(LIVE_SNAPSHOT, expected_source="live")) if args.charger_live else None
    if args.preview:
        path = ROOT / "runtime" / ("n4-preview-live.png" if args.charger_live else "n4-preview.png")
        preview(renderer, path, reader)
        print(path)
        return 0
    app.N4App = mixin(app, renderer, reader, args.charger_page, args.charger_port_off, args.charger_slot,
                     allow_port_toggle=args.charger_port_toggle)
    sys.argv = [sys.argv[0], *passthrough]
    if args.gui:
        runpy.run_path(str(Path.cwd() / "gui.pyw"), run_name="__main__")
        return 0
    return app.main()


if __name__ == "__main__":
    raise SystemExit(main())
