"""Switch one named OBS WASAPI microphone source; no Windows audio APIs or startup work."""

from __future__ import annotations

from dataclasses import dataclass


# Names must be explicitly configured and match OBS audio devices exactly.
RAZER_MIC = ""
VD_MIC = ""
_KIND = "wasapi_input_capture"


@dataclass(frozen=True)
class _Choice:
    id: str
    name: str


def _device_id(call, source):
    ok, response = call("get_input_settings", source)
    if not ok or response is None:
        raise RuntimeError(f"无法读取 OBS 输入源：{source}")
    if getattr(response, "input_kind", None) != _KIND:
        raise ValueError(f"不是 OBS 的 Windows 音频输入采集源：{source}")
    settings = getattr(response, "input_settings", None)
    if not isinstance(settings, dict):
        raise RuntimeError("OBS 未返回可识别的输入设置")
    return settings.get("device_id")  # The OBS default may also be omitted.


def _choices(call, source, names):
    ok, response = call("get_input_properties_list_property_items", source, "device_id")
    items = getattr(response, "property_items", None)
    if not ok or not isinstance(items, (list, tuple)) or not all(isinstance(i, dict) for i in items):
        raise RuntimeError("无法读取 OBS 的麦克风设备列表")

    result = []
    for name in names:
        query = name.strip().casefold() if isinstance(name, str) else ""
        if not query:
            raise ValueError("请填写两个麦克风设备名")
        matches = []
        for item in items:
            label = item.get("itemName")
            if not isinstance(label, str):
                continue
            folded = label.strip().casefold()
            if folded == query or folded.endswith(f" ({query})"):
                matches.append(item)
        if len(matches) != 1 or matches[0].get("itemEnabled") is not True:
            raise ValueError(f"OBS 麦克风未连接、不可用或名称不唯一：{name}")
        match = matches[0]
        value = match.get("itemValue")
        if not isinstance(value, str) or not value.strip() or value.strip().casefold() == "default":
            raise ValueError("必须选择具体的麦克风，不能选择系统默认设备")
        if sum(i.get("itemValue") == value for i in items) != 1:
            raise ValueError("OBS 报告了重复的设备标识，未切换")
        result.append(_Choice(value, match["itemName"]))
    if result[0].id == result[1].id:
        raise ValueError("两个麦克风设置指向了同一设备")
    return result


def switch_obs_mic(call, input_name, first=RAZER_MIC, second=VD_MIC) -> str:
    """Explicit button press only. Return the verified OBS device label, never set OS defaults.

    `call` is OBSController._call (or an offline test double). Readback confirms the
    OBS binding, not whether a remote headset is connected or transmitting audio.
    """
    if not isinstance(input_name, str) or not input_name.strip():
        raise ValueError("请指定要切换的 OBS 麦克风输入源")
    names = (first, second)
    current = _device_id(call, input_name)
    pair = _choices(call, input_name, names)
    if current not in (pair[0].id, pair[1].id):
        raise ValueError("OBS 当前使用默认或第三个设备；请先在源属性中选择指定的两个麦克风之一")
    target = pair[1] if current == pair[0].id else pair[0]
    # Recheck the device menu and binding before writing in case the user changed either.
    if _choices(call, input_name, names) != pair or _device_id(call, input_name) != current:
        raise RuntimeError("OBS 麦克风设置已变化，未切换")
    ok, _ = call("set_input_settings", input_name, {"device_id": target.id}, overlay=True)
    if not ok:
        raise RuntimeError("OBS 未确认切换请求，请检查源属性")
    if _device_id(call, input_name) != target.id:
        raise RuntimeError("OBS 麦克风切换后的设备未能核实，请检查源属性")
    return target.name
