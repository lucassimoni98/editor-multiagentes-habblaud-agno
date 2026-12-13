"""Módulo de edição de vídeo multi-plataforma para o Gaming Media Studio."""

from src.editing.video_editor import (
    VideoEditor,
    construir_metadados_post,
    ffmpeg_suporta_filtro,
    gerar_legenda_ass,
    gerar_legenda_srt,
    gerar_slug,
    obter_info_video,
)

__all__ = [
    "VideoEditor",
    "construir_metadados_post",
    "ffmpeg_suporta_filtro",
    "gerar_legenda_ass",
    "gerar_legenda_srt",
    "gerar_slug",
    "obter_info_video",
]
