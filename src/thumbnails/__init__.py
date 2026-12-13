"""Módulo de geração de thumbnails multi-formato para o Gaming Media Studio."""

from src.thumbnails.thumb_generator import (
    ThumbnailGenerator,
    carregar_config_canais,
    extrair_frame_video,
    gerar_thumbnail,
    renderizar_badge_canal,
)

__all__ = [
    "ThumbnailGenerator",
    "carregar_config_canais",
    "extrair_frame_video",
    "gerar_thumbnail",
    "renderizar_badge_canal",
]
