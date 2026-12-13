"""Interface gráfica desktop (CustomTkinter + fallback macOS Tk 8.5) da Central de Aprovações."""

from src.approval_ui.app import (
    CTK_DISPONIVEL,
    MACOS_TK85_COMPAT,
    TK_VERSION,
    USAR_CTK_NATIVO,
    StudioApprovalApp,
    StudioApprovalTkCompatApp,
    abrir_pasta_sistema,
    abrir_video_sistema,
    iniciar_app,
)

__all__ = [
    "CTK_DISPONIVEL",
    "MACOS_TK85_COMPAT",
    "TK_VERSION",
    "USAR_CTK_NATIVO",
    "StudioApprovalApp",
    "StudioApprovalTkCompatApp",
    "abrir_pasta_sistema",
    "abrir_video_sistema",
    "iniciar_app",
]
