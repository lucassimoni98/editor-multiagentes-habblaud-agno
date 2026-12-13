"""Módulo de ingestão e sincronização de clipes (Google Drive + fallback local)."""

from .drive_sync import (
    DEFAULT_DRIVE_FOLDER_ID,
    DEFAULT_DRIVE_FOLDER_URL,
    EXTENSOES_VIDEO_SUPORTADAS,
    ClipArquivo,
    DriveSyncService,
    SyncResult,
    calcular_hash_arquivo,
)

__all__ = [
    "DEFAULT_DRIVE_FOLDER_ID",
    "DEFAULT_DRIVE_FOLDER_URL",
    "EXTENSOES_VIDEO_SUPORTADAS",
    "ClipArquivo",
    "DriveSyncService",
    "SyncResult",
    "calcular_hash_arquivo",
]
