"""Escritório Virtual Pixel-Art estilo Habblaud para o Gaming Media Studio.

Expõe o servidor HTTP leve (`server.py`) e a interface web pixel-art (`office.html`)
integrados em tempo real ao `StudioLoggerDB` e ao `ApprovalManager`.
"""

from src.habblaud_office.server import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    HabblaudOfficeServer,
    build_office_state,
    start_habblaud_server,
)

__all__ = [
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "HabblaudOfficeServer",
    "build_office_state",
    "start_habblaud_server",
]
