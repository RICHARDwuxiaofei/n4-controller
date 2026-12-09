"""MBox-N4 控制程序的核心包。

- protocol: 纯协议层，负责字节拼装与解析
- device:   设备 IO 层，基于 hidapi
"""

from . import protocol

__all__ = ["protocol"]
__version__ = "0.1.0"
