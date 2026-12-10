"""Windows 系统音量与麦克风控制封装（基于 pycaw）。"""

from __future__ import annotations

from dataclasses import dataclass

from src.output_pair import FIRST_OUTPUT, SECOND_OUTPUT, WindowsOutputs, audio_thread_com, switch_outputs

from comtypes import CLSCTX_ALL
from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume


@dataclass
class AudioLevel:
    percent: int
    muted: bool


class SystemAudio:
    """读取/调整 Windows 默认扬声器与默认麦克风的音量（0~100）和静音状态。"""

    def __init__(self) -> None:
        self._spk = None
        self._mic = None

    def _get_speaker_vol(self):
        if self._spk is None:
            dev = AudioUtilities.GetSpeakers()
            if hasattr(dev, "EndpointVolume"):
                self._spk = dev.EndpointVolume
            else:
                iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
                self._spk = iface.QueryInterface(IAudioEndpointVolume)
        return self._spk

    def _get_mic_vol(self):
        if self._mic is None:
            dev = AudioUtilities.GetMicrophone()
            if hasattr(dev, "EndpointVolume"):
                self._mic = dev.EndpointVolume
            else:
                iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
                self._mic = iface.QueryInterface(IAudioEndpointVolume)
        return self._mic

    def _read_endpoint(self, getter) -> AudioLevel:
        try:
            ep = getter()
            pct = int(round(ep.GetMasterVolumeLevelScalar() * 100))
            muted = bool(ep.GetMute())
            return AudioLevel(percent=max(0, min(100, pct)), muted=muted)
        except Exception:
            # 设备切换时重置缓存并重试一次
            self._spk = None
            self._mic = None
            try:
                ep = getter()
                pct = int(round(ep.GetMasterVolumeLevelScalar() * 100))
                muted = bool(ep.GetMute())
                return AudioLevel(percent=max(0, min(100, pct)), muted=muted)
            except Exception:
                return AudioLevel(percent=0, muted=True)

    def get_speaker(self) -> AudioLevel:
        return self._read_endpoint(self._get_speaker_vol)

    def get_mic(self) -> AudioLevel:
        return self._read_endpoint(self._get_mic_vol)

    def toggle_output_pair(self, params: dict) -> tuple[bool, str]:
        try:
            with audio_thread_com():
                target = switch_outputs(WindowsOutputs(), params.get("first", FIRST_OUTPUT),
                                        params.get("second", SECOND_OUTPUT))
            return True, target.name
        except Exception as exc:
            return False, str(exc)
        finally:
            # Follow the new render endpoint with the existing speaker knob, not the old cached COM interface.
            self._spk = None

    def change_speaker(self, delta: int) -> AudioLevel:
        cur = self.get_speaker()
        target = max(0, min(100, cur.percent + delta))
        try:
            ep = self._get_speaker_vol()
            ep.SetMasterVolumeLevelScalar(target / 100.0, None)
            if target > 0 and cur.muted:
                ep.SetMute(0, None)
        except Exception:
            self._spk = None
        return self.get_speaker()

    def toggle_speaker_mute(self) -> AudioLevel:
        cur = self.get_speaker()
        try:
            self._get_speaker_vol().SetMute(0 if cur.muted else 1, None)
        except Exception:
            self._spk = None
        return self.get_speaker()

    def change_mic(self, delta: int) -> AudioLevel:
        cur = self.get_mic()
        target = max(0, min(100, cur.percent + delta))
        try:
            ep = self._get_mic_vol()
            ep.SetMasterVolumeLevelScalar(target / 100.0, None)
            if target > 0 and cur.muted:
                ep.SetMute(0, None)
        except Exception:
            self._mic = None
        return self.get_mic()

    def toggle_mic_mute(self) -> AudioLevel:
        cur = self.get_mic()
        try:
            self._get_mic_vol().SetMute(0 if cur.muted else 1, None)
        except Exception:
            self._mic = None
        return self.get_mic()
