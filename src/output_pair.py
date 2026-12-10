"""Switch only a uniquely identified pair of active *render* endpoints, on demand."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass

FIRST_OUTPUT = ""
SECOND_OUTPUT = ""


@dataclass(frozen=True)
class Output:
    id: str
    name: str


def select_target(outputs, names, current_ids):
    """Plan a switch, without touching Windows. Partial/substring matches are unsafe."""
    pair = []
    for name in names:
        query = (name or "").strip().casefold()
        if not query:
            raise ValueError("请先填写两个播放设备名")
        matches = [
            output for output in outputs
            if output.id and (output.name.strip().casefold() == query
                              or output.name.strip().casefold().endswith(f" ({query})"))
        ]
        if len(matches) != 1:
            raise ValueError(f"播放设备未连接或名称不唯一：{name}")
        pair.append(matches[0])
    if pair[0].id == pair[1].id:
        raise ValueError("两个名称指向同一设备")
    if len(current_ids) != 2 or current_ids[0] != current_ids[1]:
        raise ValueError("系统与多媒体默认输出不一致，未切换")
    for index, output in enumerate(pair):
        if output.id == current_ids[0]:
            return pair[1 - index]
    raise ValueError("当前输出不是指定的两个设备，未切换")


class WindowsOutputs:
    """Lazy adapter: no enumerating or setting defaults at startup or on redraw."""

    def __init__(self):
        from pycaw.constants import DEVICE_STATE, EDataFlow, ERole
        from pycaw.pycaw import AudioUtilities

        if not callable(getattr(AudioUtilities, "SetDefaultDevice", None)):
            raise RuntimeError("当前 pycaw 版本不支持切换默认播放设备")
        self.api = AudioUtilities
        self.render = EDataFlow.eRender.value
        self.active = DEVICE_STATE.ACTIVE.value
        # The independent default communications endpoint must be left alone.
        self.roles = (ERole.eConsole, ERole.eMultimedia)
        self.enumerator = AudioUtilities.GetDeviceEnumerator()

    def outputs(self):
        return [Output(device.id, device.FriendlyName or "") for device in
                self.api.GetAllDevices(self.render, self.active) if device is not None]

    def current(self, role):
        return self.enumerator.GetDefaultAudioEndpoint(self.render, role.value).GetId()

    def set(self, role, device_id):
        self.api.SetDefaultDevice(device_id, roles=[role])


@contextmanager
def audio_thread_com():
    """The HID worker may be a new thread, or already in a different COM apartment."""
    from comtypes import CoInitialize, CoUninitialize

    try:
        CoInitialize()
    except OSError as exc:
        if getattr(exc, "winerror", None) not in (-2147417850, 0x80010106):  # RPC_E_CHANGED_MODE
            raise
        yield
    else:
        try:
            yield
        finally:
            CoUninitialize()


def switch_outputs(backend, first=FIRST_OUTPUT, second=SECOND_OUTPUT):
    """Return only after both non-communications defaults are verified; roll back partial writes."""
    roles = backend.roles
    original = tuple(backend.current(role) for role in roles)
    target = select_target(backend.outputs(), (first, second), original)
    if tuple(backend.current(role) for role in roles) != original:
        raise RuntimeError("默认输出已在其它位置更改，未切换")
    attempted = False
    try:
        for role, old in zip(roles, original):
            current = backend.current(role)
            if current == target.id:  # Some drivers move the other role with the first.
                continue
            if current != old:
                raise RuntimeError("默认输出已在其它位置更改")
            attempted = True
            backend.set(role, target.id)
        if not all(backend.current(role) == target.id for role in roles):
            raise RuntimeError("Windows 未确认默认输出")
    except Exception as exc:
        if attempted:
            # Do not overwrite an unrelated output chosen externally during the switch.
            for role, old in reversed(tuple(zip(roles, original))):
                try:
                    if backend.current(role) == target.id:
                        backend.set(role, old)
                except Exception:
                    pass
            try:
                restored = tuple(backend.current(role) for role in roles) == original
            except Exception:
                restored = False
            if not restored:
                raise RuntimeError("未能确认已恢复原输出，请检查 Windows 声音设置") from exc
        raise
    return target
