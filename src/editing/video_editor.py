"""Motor de edição de vídeo multi-plataforma (9:16 e 16:9) com FFmpeg + Pillow.

Responsabilidades:
- Cortar clipes aprovados nos timestamps exatos indicados pela análise de IA;
- Renderizar versões verticais 9:16 (1080x1920: TikTok, Instagram Reels, YouTube Shorts)
  com blur background, gameplay centralizado, destaque/pop-up do chat, legendas estilo
  zoeira queimadas e selo visual do canal;
- Renderizar versões horizontais 16:9 (1920x1080: YouTube Horizontal) com edição limpa,
  zoom pontual no chat, legendas estilizadas e selo do canal;
- Gerar compilados 16:9 por canal quando houver múltiplos clipes aprovados;
- Salvar vídeos, legendas `.srt`, thumbnails e metadados `.json` em
  `output/<canal>/<plataforma>/<nome_padronizado>.*`;
- Registrar auditoria em `StudioLoggerDB` (`src/storage/logger_db.py`) quando disponível.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw

from src.thumbnails.thumb_generator import (
    ThumbnailGenerator,
    _hex_para_rgba,
    _quebrar_linhas_texto,
    carregar_config_canais,
    carregar_fonte,
    renderizar_badge_canal,
    resolver_raiz_projeto,
)

try:
    from src.storage.logger_db import StudioLoggerDB
except Exception:  # pragma: no cover - opcional caso o módulo não esteja presente
    StudioLoggerDB = None  # type: ignore[assignment,misc]


def _encontrar_binario(nome: str) -> str:
    """Localiza binários FFmpeg/FFprobe no PATH ou diretórios padrão."""
    encontrado = shutil.which(nome)
    if encontrado:
        return encontrado
    for prefixo in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"):
        candidato = os.path.join(prefixo, nome)
        if os.path.isfile(candidato) and os.access(candidato, os.X_OK):
            return candidato
    raise RuntimeError(f"Binário '{nome}' não encontrado no PATH do sistema.")


@lru_cache(maxsize=16)
def ffmpeg_suporta_filtro(nome_filtro: str) -> bool:
    """Verifica se o FFmpeg instalado possui um determinado filtro (ex.: `ass`, `drawtext`)."""
    try:
        ffmpeg_bin = _encontrar_binario("ffmpeg")
        proc = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-filters"],
            capture_output=True,
            text=True,
            check=False,
        )
        padrao = re.compile(rf"\s+{re.escape(nome_filtro)}\s+")
        return bool(padrao.search(proc.stdout))
    except Exception:
        return False


def obter_info_video(video_path: Path | str) -> Dict[str, Any]:
    """Lê metadados técnicos do vídeo (duração, resolução, fps e áudio) via ffprobe."""
    caminho = Path(video_path)
    if not caminho.exists():
        raise FileNotFoundError(f"Arquivo de vídeo não encontrado: {caminho}")

    ffprobe_bin = _encontrar_binario("ffprobe")
    cmd = [
        ffprobe_bin,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(caminho),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"Erro ao inspecionar vídeo com ffprobe: {proc.stderr.strip()}")

    dados = json.loads(proc.stdout or "{}")
    streams = dados.get("streams", [])
    fmt = dados.get("format", {})

    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    duracao = float(fmt.get("duration") or (video_stream or {}).get("duration") or 0.0)
    largura = int((video_stream or {}).get("width") or 1920)
    altura = int((video_stream or {}).get("height") or 1080)

    fps = 30.0
    fps_raw = str((video_stream or {}).get("avg_frame_rate") or "30/1")
    if "/" in fps_raw:
        num, den = fps_raw.split("/", 1)
        if float(den) > 0:
            fps = float(num) / float(den)

    return {
        "duracao_seg": duracao,
        "width": largura,
        "height": altura,
        "fps": fps if fps > 0 else 30.0,
        "has_audio": audio_stream is not None,
    }


def gerar_slug(texto: str, max_len: int = 36) -> str:
    """Converte texto livre em slug ASCII limpo para nomes padronizados de arquivos."""
    normalizado = unicodedata.normalize("NFKD", str(texto or ""))
    ascii_only = normalizado.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_only).strip("_")
    slug = re.sub(r"_+", "_", slug)
    if not slug:
        return "clipe"
    return slug[:max_len].rstrip("_") or "clipe"


def _formatar_tempo_srt(segundos: float) -> str:
    """Formata segundos para timestamp SRT (HH:MM:SS,mmm)."""
    total_ms = max(0, int(round(segundos * 1000)))
    horas, resto = divmod(total_ms, 3_600_000)
    minutos, resto = divmod(resto, 60_000)
    segs, ms = divmod(resto, 1000)
    return f"{horas:02d}:{minutos:02d}:{segs:02d},{ms:03d}"


def _formatar_tempo_ass(segundos: float) -> str:
    """Formata segundos para timestamp ASS (H:MM:SS.cc)."""
    total_cs = max(0, int(round(segundos * 100)))
    horas, resto = divmod(total_cs, 360_000)
    minutos, resto = divmod(resto, 6_000)
    segs, cs = divmod(resto, 100)
    return f"{horas:d}:{minutos:02d}:{segs:02d}.{cs:02d}"


def _hex_para_ass_bgr(cor_hex: str) -> str:
    """Converte cor hexadecimal #RRGGBB para formato ASS &H00BBGGRR."""
    limpa = cor_hex.strip().lstrip("#")
    if len(limpa) != 6:
        return "&H00FFFFFF"
    rr, gg, bb = limpa[0:2], limpa[2:4], limpa[4:6]
    return f"&H00{bb}{gg}{rr}".upper()


def _extrair_legendas_relativas(
    clipe: Dict[str, Any],
    corte_inicio: float,
    duracao_corte: float,
) -> List[Dict[str, Any]]:
    """Normaliza legendas do manifesto para tempos relativos ao início do corte."""
    brutas = clipe.get("legendas") or clipe.get("subtitles") or []
    resultado: List[Dict[str, Any]] = []
    for item in brutas:
        texto = str(item.get("texto") or item.get("text") or "").strip()
        if not texto:
            continue
        ini_abs = float(item.get("inicio_seg", item.get("start_sec", corte_inicio)))
        fim_abs = float(item.get("fim_seg", item.get("end_sec", ini_abs + 2.0)))
        ini_rel = max(0.0, ini_abs - corte_inicio)
        fim_rel = min(duracao_corte, fim_abs - corte_inicio)
        if fim_rel <= ini_rel + 0.15:
            continue
        resultado.append(
            {
                "inicio_seg": round(ini_rel, 3),
                "fim_seg": round(fim_rel, 3),
                "texto": texto,
                "destaque": bool(item.get("destaque", item.get("highlight", False))),
                "falante": str(item.get("falante") or item.get("speaker") or ""),
            }
        )
    return resultado


def _extrair_zooms_relativos(
    clipe: Dict[str, Any],
    corte_inicio: float,
    duracao_corte: float,
) -> List[Dict[str, Any]]:
    """Normaliza momentos de zoom no chat para tempos relativos ao início do corte."""
    brutos = clipe.get("zooms_chat") or clipe.get("chat_zoom_moments") or []
    resultado: List[Dict[str, Any]] = []
    for item in brutos:
        ini_abs = float(item.get("inicio_seg", item.get("start_sec", corte_inicio)))
        fim_abs = float(item.get("fim_seg", item.get("end_sec", ini_abs + 2.5)))
        ini_rel = max(0.0, ini_abs - corte_inicio)
        fim_rel = min(duracao_corte, fim_abs - corte_inicio)
        if fim_rel <= ini_rel + 0.2:
            continue
        resultado.append(
            {
                "inicio_seg": round(ini_rel, 3),
                "fim_seg": round(fim_rel, 3),
                "regiao": str(item.get("regiao") or "bottom_left"),
                "motivo": str(item.get("motivo") or item.get("reason") or ""),
                "texto_chat": str(item.get("texto_chat") or ""),
            }
        )
    return resultado


def gerar_legenda_srt(
    legendas_relativas: Sequence[Dict[str, Any]],
    caminho_srt: Path | str,
) -> Path:
    """Salva legendas no formato SRT padrão."""
    destino = Path(caminho_srt)
    destino.parent.mkdir(parents=True, exist_ok=True)
    blocos: List[str] = []
    for idx, item in enumerate(legendas_relativas, start=1):
        ini = _formatar_tempo_srt(float(item["inicio_seg"]))
        fim = _formatar_tempo_srt(float(item["fim_seg"]))
        texto = str(item["texto"]).upper() if item.get("destaque") else str(item["texto"])
        blocos.append(f"{idx}\n{ini} --> {fim}\n{texto}\n")
    destino.write_text("\n".join(blocos), encoding="utf-8")
    return destino


def gerar_legenda_ass(
    legendas_relativas: Sequence[Dict[str, Any]],
    canal_cfg: Dict[str, Any],
    largura: int,
    altura: int,
    caminho_ass: Path | str,
) -> Path:
    """Gera arquivo de legenda estilizada ASS com cores, contorno e destaque do canal."""
    destino = Path(caminho_ass)
    destino.parent.mkdir(parents=True, exist_ok=True)

    palette = canal_cfg.get("palette", {})
    typo = canal_cfg.get("typography", {})
    vertical = altura > largura
    font_size = int(typo.get("subtitle_size_9_16", 64) if vertical else typo.get("subtitle_size_16_9", 52))
    outline = int(typo.get("outline_width", 4))
    cor_normal = _hex_para_ass_bgr(str(palette.get("subtitle_text", "#FFFFFF")))
    cor_destaque = _hex_para_ass_bgr(str(palette.get("subtitle_highlight", "#FFB800")))
    cor_borda = _hex_para_ass_bgr(str(palette.get("subtitle_outline", "#0A0E14")))
    margin_v = int(altura * (0.14 if vertical else 0.08))

    cabecalho = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {largura}
PlayResY: {altura}
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial Black,{font_size},{cor_normal},&H000000FF,{cor_borda},&H80000000,-1,0,0,0,100,100,0,0,1,{outline},2,2,48,48,{margin_v},1
Style: Destaque,Arial Black,{int(font_size * 1.12)},{cor_destaque},&H000000FF,{cor_borda},&H80000000,-1,0,0,0,100,100,0,0,1,{outline + 1},3,2,48,48,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    linhas_eventos: List[str] = []
    for item in legendas_relativas:
        ini = _formatar_tempo_ass(float(item["inicio_seg"]))
        fim = _formatar_tempo_ass(float(item["fim_seg"]))
        estilo = "Destaque" if item.get("destaque") else "Default"
        texto = str(item["texto"]).replace("\n", "\\N").replace("{", "").replace("}", "")
        if item.get("destaque"):
            texto = texto.upper()
        linhas_eventos.append(f"Dialogue: 0,{ini},{fim},{estilo},,0,0,0,,{texto}")

    destino.write_text(cabecalho + "\n".join(linhas_eventos) + "\n", encoding="utf-8")
    return destino


def _renderizar_legenda_png(
    texto: str,
    destaque: bool,
    canal_cfg: Dict[str, Any],
    largura_video: int,
    altura_video: int,
) -> Image.Image:
    """Renderiza overlay PNG transparente de legenda estilo zoeira (fallback universal sem libass)."""
    palette = canal_cfg.get("palette", {})
    typo = canal_cfg.get("typography", {})
    vertical = altura_video > largura_video

    base_size = int(typo.get("subtitle_size_9_16", 60) if vertical else typo.get("subtitle_size_16_9", 48))
    font_size = int(base_size * (1.1 if destaque else 0.96))
    fontes = [typo.get("subtitle_font", "")] + list(typo.get("fallback_fonts", []))
    fonte = carregar_fonte(fontes, font_size)

    cor_texto = _hex_para_rgba(
        str(palette.get("subtitle_highlight", "#FFB800") if destaque else palette.get("subtitle_text", "#FFFFFF")),
        255,
    )
    cor_borda = _hex_para_rgba(str(palette.get("subtitle_outline", "#0A0E14")), 255)
    stroke_w = max(3, int(typo.get("outline_width", 4)) + (1 if destaque else 0))

    texto_exib = texto.upper() if destaque else texto
    largura_max = int(largura_video * 0.86)

    tmp = Image.new("RGBA", (largura_video, 300), (0, 0, 0, 0))
    tmp_draw = ImageDraw.Draw(tmp)
    linhas = _quebrar_linhas_texto(tmp_draw, texto_exib, fonte, largura_max, max_linhas=2)

    alturas: List[int] = []
    larguras: List[int] = []
    for linha in linhas:
        bb = tmp_draw.textbbox((0, 0), linha, font=fonte, stroke_width=stroke_w)
        larguras.append(bb[2] - bb[0])
        alturas.append(bb[3] - bb[1])

    pad_x = 28
    pad_y = 16
    esp = 10
    canvas_w = min(largura_video - 40, (max(larguras) if larguras else 100) + pad_x * 2)
    canvas_h = sum(alturas) + esp * max(0, len(linhas) - 1) + pad_y * 2 + 8

    img = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Fundo semitransparente discreto para máxima legibilidade sobre gameplay
    draw.rounded_rectangle(
        (0, 0, canvas_w - 1, canvas_h - 1),
        radius=16,
        fill=(10, 14, 20, 170 if destaque else 140),
        outline=_hex_para_rgba(str(palette.get("primary", "#FF4655")), 210) if destaque else None,
        width=3 if destaque else 0,
    )

    y_cur = pad_y
    for idx, linha in enumerate(linhas):
        bb = draw.textbbox((0, 0), linha, font=fonte, stroke_width=stroke_w)
        lw = bb[2] - bb[0]
        x = (canvas_w - lw) // 2 - bb[0]
        draw.text(
            (x + 3, y_cur + 3),
            linha,
            font=fonte,
            fill=(0, 0, 0, 190),
            stroke_width=stroke_w,
            stroke_fill=(0, 0, 0, 190),
        )
        draw.text(
            (x, y_cur),
            linha,
            font=fonte,
            fill=cor_texto,
            stroke_width=stroke_w,
            stroke_fill=cor_borda,
        )
        y_cur += alturas[idx] + esp

    return img


def construir_metadados_post(
    clipe: Dict[str, Any],
    canal_cfg: Dict[str, Any],
    plataforma_id: str,
    formato: str,
    caminho_video: Path,
    caminho_thumb: Optional[Path],
    caminho_srt: Optional[Path],
    duracao_seg: float,
    tipo_video: str = "individual",
    seq: int = 1,
    titulo_override: Optional[str] = None,
) -> Dict[str, Any]:
    """Monta o dicionário completo de metadados pronto para publicação nas plataformas."""
    meta_clipe = clipe.get("metadados_post") or {}
    copy_clipe = clipe.get("copy") or {}

    hook = str(
        meta_clipe.get("titulo_curto")
        or copy_clipe.get("hook")
        or clipe.get("resumo_jogada")
        or canal_cfg.get("tagline", "Jogada insana")
    ).strip()

    if titulo_override:
        titulo = titulo_override
    elif tipo_video == "compilado":
        templates = canal_cfg.get("compilation_title_templates") or ["COMPILADO {seq} - {hook}"]
        titulo = templates[(seq - 1) % len(templates)].format(seq=seq, hook=hook)
    elif formato == "16:9":
        titulo = str(meta_clipe.get("titulo_youtube") or "").strip()
        if not titulo:
            templates = canal_cfg.get("title_templates") or ["{hook}"]
            titulo = templates[(seq - 1) % len(templates)].format(hook=hook)
    else:
        titulo = str(meta_clipe.get("titulo_curto") or meta_clipe.get("titulo_youtube") or "").strip()
        if not titulo:
            templates = canal_cfg.get("title_templates") or ["{hook}"]
            titulo = templates[(seq - 1) % len(templates)].format(hook=hook)

    hashtags_canal = list((canal_cfg.get("hashtags") or {}).get(plataforma_id, []))
    hashtags_clipe = list(meta_clipe.get("hashtags") or copy_clipe.get("hashtags") or [])
    hashtags_unicas: List[str] = []
    vistas = set()
    for tag in hashtags_clipe + hashtags_canal:
        limpa = str(tag).strip()
        if limpa and not limpa.startswith("#"):
            limpa = f"#{limpa}"
        chave = limpa.lower()
        if limpa and chave not in vistas:
            vistas.add(chave)
            hashtags_unicas.append(limpa)

    legenda_base = str(meta_clipe.get("legenda_post") or copy_clipe.get("post_caption") or titulo).strip()
    legenda_completa = f"{legenda_base}\n\n{' '.join(hashtags_unicas)}".strip()

    return {
        "clip_id": str(clipe.get("clip_id") or ""),
        "canal_id": str(canal_cfg.get("id") or ""),
        "canal_nome": str(canal_cfg.get("name") or ""),
        "canal_handle": str(canal_cfg.get("handle") or ""),
        "plataforma": plataforma_id,
        "formato": formato,
        "tipo_video": tipo_video,
        "titulo": titulo,
        "legenda_post": legenda_completa,
        "hashtags": hashtags_unicas,
        "arquivo_video": str(caminho_video),
        "arquivo_thumb": str(caminho_thumb) if caminho_thumb else "",
        "arquivo_legenda_srt": str(caminho_srt) if caminho_srt else "",
        "duracao_seg": round(float(duracao_seg), 2),
        "score_zoeira": int(clipe.get("score_zoeira") or 0),
        "nicks_detectados": list(clipe.get("nicks_detectados") or canal_cfg.get("player_nicks") or []),
        "criado_em": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


class VideoEditor:
    """Editor de vídeo multi-plataforma para Leão do Frenético (Valorant) e Rei do ARAM (LoL)."""

    def __init__(
        self,
        config_path: Optional[Path] = None,
        output_dir: Optional[Path] = None,
        logger_db: Optional[Any] = None,
        thumb_generator: Optional[ThumbnailGenerator] = None,
        use_logger_db: bool = True,
        fast_preset: str = "veryfast",
    ) -> None:
        self.raiz = resolver_raiz_projeto()
        self.config_path = Path(config_path) if config_path else self.raiz / "config" / "channels.json"
        self.config = carregar_config_canais(self.config_path)
        self.output_dir = Path(output_dir) if output_dir else self.raiz / "output"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.fast_preset = fast_preset

        if logger_db is not None:
            self.logger_db = logger_db
        elif use_logger_db and StudioLoggerDB is not None:
            self.logger_db = StudioLoggerDB()
        else:
            self.logger_db = None

        self.thumb_generator = thumb_generator or ThumbnailGenerator(
            config_path=self.config_path,
            logger_db=self.logger_db,
        )

    def _obter_canal_e_plataforma(
        self,
        canal_id: str,
        plataforma_id: str,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        canais = self.config.get("channels", {})
        plataformas = self.config.get("platforms", {})
        if canal_id not in canais:
            raise ValueError(f"Canal inválido: '{canal_id}'. Disponíveis: {list(canais.keys())}")
        if plataforma_id not in plataformas:
            raise ValueError(f"Plataforma inválida: '{plataforma_id}'. Disponíveis: {list(plataformas.keys())}")
        return canais[canal_id], plataformas[plataforma_id]

    def _resolver_timestamps_corte(
        self,
        clipe: Dict[str, Any],
        duracao_total: float,
        max_duration_sec: float,
    ) -> Tuple[float, float]:
        corte = clipe.get("corte") or {}
        inicio = float(
            corte.get("inicio_seg")
            if corte.get("inicio_seg") is not None
            else clipe.get("cut_start_sec", 0.0)
        )
        fim_padrao = duracao_total if duracao_total > 0 else 10.0
        fim = float(
            corte.get("fim_seg")
            if corte.get("fim_seg") is not None
            else clipe.get("cut_end_sec", fim_padrao)
        )
        inicio = max(0.0, min(inicio, max(0.0, duracao_total - 0.5)))
        fim = min(duracao_total, fim) if duracao_total > 0 else fim
        if fim <= inicio + 0.5:
            fim = min(duracao_total, inicio + max(1.0, duracao_total - inicio))
        if max_duration_sec > 0 and (fim - inicio) > max_duration_sec:
            fim = inicio + max_duration_sec
        return round(inicio, 3), round(fim, 3)

    def _gerar_nome_arquivo(
        self,
        canal_cfg: Dict[str, Any],
        plataforma_id: str,
        clipe: Dict[str, Any],
        seq: int,
    ) -> str:
        naming = canal_cfg.get("file_naming", {})
        date_fmt = str(naming.get("date_format", "%Y%m%d"))
        data_hoje = datetime.now(timezone.utc).strftime(date_fmt)
        meta = clipe.get("metadados_post") or {}
        copy_info = clipe.get("copy") or {}
        slug_base = (
            copy_info.get("clip_slug")
            or meta.get("titulo_curto")
            or clipe.get("resumo_jogada")
            or clipe.get("clip_id")
            or Path(str(clipe.get("arquivo_caminho", "clipe.mp4"))).stem
        )
        clip_slug = gerar_slug(str(slug_base))
        padrao = str(naming.get("clip_pattern", "{channel_id}_{platform}_{date}_{clip_slug}_{seq:03d}.mp4"))
        return padrao.format(
            channel_id=canal_cfg["id"],
            platform=plataforma_id,
            date=data_hoje,
            clip_slug=clip_slug,
            seq=seq,
        )

    def _renderizar_video_ffmpeg(
        self,
        video_origem: Path,
        video_destino: Path,
        corte_inicio: float,
        duracao_corte: float,
        canal_cfg: Dict[str, Any],
        plat_cfg: Dict[str, Any],
        legendas_rel: Sequence[Dict[str, Any]],
        zooms_rel: Sequence[Dict[str, Any]],
        has_audio: bool,
        caminho_ass: Optional[Path] = None,
    ) -> None:
        """Executa a renderização FFmpeg com layout 9:16 ou 16:9, zoom no chat, badge e legendas."""
        ffmpeg_bin = _encontrar_binario("ffmpeg")
        largura = int(plat_cfg.get("width", 1920))
        altura = int(plat_cfg.get("height", 1080))
        aspect_ratio = str(plat_cfg.get("aspect_ratio", "16:9"))
        crf = int(plat_cfg.get("crf", 20))
        vcodec = str(plat_cfg.get("video_codec", "libx264"))
        acodec = str(plat_cfg.get("audio_codec", "aac"))
        abitrate = str(plat_cfg.get("audio_bitrate", "192k"))

        chat_norm = canal_cfg.get("chat_region_norm", {"x": 0.01, "y": 0.60, "w": 0.34, "h": 0.26})
        usar_ass = bool(caminho_ass and legendas_rel and ffmpeg_suporta_filtro("ass"))

        with tempfile.TemporaryDirectory(prefix="gms_edit_") as tmp_dir:
            tmp_path = Path(tmp_dir)

            # Badge PNG do canal
            badge_escala = 1.12 if aspect_ratio == "9:16" else 0.92
            badge_img = renderizar_badge_canal(canal_cfg, largura_referencia=largura, escala=badge_escala)
            badge_png = tmp_path / "badge.png"
            badge_img.save(str(badge_png), format="PNG")

            inputs: List[str] = [
                "-ss",
                f"{corte_inicio:.3f}",
                "-t",
                f"{duracao_corte:.3f}",
                "-i",
                str(video_origem),
                "-i",
                str(badge_png),
            ]

            # Se FFmpeg não suporta libass, gera overlays PNG de legenda com Pillow
            overlays_legenda: List[Tuple[int, float, float]] = []
            if legendas_rel and not usar_ass:
                for idx, leg in enumerate(legendas_rel):
                    png_leg = tmp_path / f"sub_{idx:03d}.png"
                    sub_img = _renderizar_legenda_png(
                        texto=str(leg["texto"]),
                        destaque=bool(leg.get("destaque")),
                        canal_cfg=canal_cfg,
                        largura_video=largura,
                        altura_video=altura,
                    )
                    sub_img.save(str(png_leg), format="PNG")
                    input_idx = 2 + len(overlays_legenda)
                    inputs.extend(["-i", str(png_leg)])
                    overlays_legenda.append((input_idx, float(leg["inicio_seg"]), float(leg["fim_seg"])))

            filtros: List[str] = []
            if aspect_ratio == "9:16":
                # 9:16: fundo com blur + gameplay centralizado + pop-up de chat
                filtros.append(
                    f"[0:v]split=3[bg_src][fg_src][chat_src]"
                    if zooms_rel
                    else f"[0:v]split=2[bg_src][fg_src]"
                )
                filtros.append(
                    f"[bg_src]scale={largura}:{altura}:force_original_aspect_ratio=increase,"
                    f"crop={largura}:{altura},gblur=sigma=24[bg]"
                )
                filtros.append(
                    f"[fg_src]scale={largura}:-2:force_original_aspect_ratio=decrease[fg]"
                )
                fg_y = "(H-h)/2-110" if zooms_rel else "(H-h)/2"
                filtros.append(f"[bg][fg]overlay=(W-w)/2:{fg_y}[base]")
                atual = "base"

                if zooms_rel:
                    cx = float(chat_norm.get("x", 0.01))
                    cy = float(chat_norm.get("y", 0.58))
                    cw = float(chat_norm.get("w", 0.34))
                    ch = float(chat_norm.get("h", 0.28))
                    chat_w = int(largura * 0.84)
                    filtros.append(
                        f"[chat_src]crop=iw*{cw:.4f}:ih*{ch:.4f}:iw*{cx:.4f}:ih*{cy:.4f},"
                        f"scale={chat_w}:-2[chat_pop]"
                    )
                    enable_expr = "+".join(
                        f"between(t,{z['inicio_seg']:.3f},{z['fim_seg']:.3f})" for z in zooms_rel
                    )
                    filtros.append(
                        f"[{atual}][chat_pop]overlay=(W-w)/2:H*0.62:enable='{enable_expr}'[with_chat]"
                    )
                    atual = "with_chat"

                # Badge no topo central
                filtros.append(f"[{atual}][1:v]overlay=(W-w)/2:72[with_badge]")
                atual = "with_badge"
            else:
                # 16:9: gameplay limpo + zoom pontual no chat + badge no topo esquerdo
                if zooms_rel:
                    filtros.append("[0:v]split=2[main_src][chat_src]")
                    main_ref = "main_src"
                else:
                    main_ref = "0:v"

                filtros.append(
                    f"[{main_ref}]scale={largura}:{altura}:force_original_aspect_ratio=decrease,"
                    f"pad={largura}:{altura}:(ow-iw)/2:(oh-ih)/2:black[base]"
                )
                atual = "base"

                if zooms_rel:
                    cx = float(chat_norm.get("x", 0.01))
                    cy = float(chat_norm.get("y", 0.58))
                    cw = float(chat_norm.get("w", 0.34))
                    ch = float(chat_norm.get("h", 0.28))
                    chat_w = int(largura * 0.44)
                    filtros.append(
                        f"[chat_src]crop=iw*{cw:.4f}:ih*{ch:.4f}:iw*{cx:.4f}:ih*{cy:.4f},"
                        f"scale={chat_w}:-2[chat_zoom]"
                    )
                    enable_expr = "+".join(
                        f"between(t,{z['inicio_seg']:.3f},{z['fim_seg']:.3f})" for z in zooms_rel
                    )
                    filtros.append(
                        f"[{atual}][chat_zoom]overlay=44:H-h-140:enable='{enable_expr}'[with_chat]"
                    )
                    atual = "with_chat"

                filtros.append(f"[{atual}][1:v]overlay=42:34[with_badge]")
                atual = "with_badge"

            # Legendas queimadas (ASS nativo se disponível, senão PNG overlays)
            if usar_ass and caminho_ass is not None:
                ass_escaped = str(caminho_ass).replace("\\", "\\\\").replace(":", "\\:")
                filtros.append(f"[{atual}]ass='{ass_escaped}'[vout]")
                atual = "vout"
            elif overlays_legenda:
                sub_y = f"H-h-{int(altura * (0.14 if aspect_ratio == '9:16' else 0.08))}"
                for idx, (inp_idx, ini_s, fim_s) in enumerate(overlays_legenda):
                    prox = f"sub_{idx}"
                    filtros.append(
                        f"[{atual}][{inp_idx}:v]overlay=(W-w)/2:{sub_y}:"
                        f"enable='between(t,{ini_s:.3f},{fim_s:.3f})'[{prox}]"
                    )
                    atual = prox

            filter_complex = ";".join(filtros)

            video_destino.parent.mkdir(parents=True, exist_ok=True)
            cmd: List[str] = [
                ffmpeg_bin,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                *inputs,
                "-filter_complex",
                filter_complex,
                "-map",
                f"[{atual}]",
            ]
            if has_audio:
                cmd.extend(["-map", "0:a:0", "-c:a", acodec, "-b:a", abitrate])
            else:
                cmd.append("-an")

            cmd.extend(
                [
                    "-c:v",
                    vcodec,
                    "-preset",
                    self.fast_preset,
                    "-crf",
                    str(crf),
                    "-pix_fmt",
                    "yuv420p",
                    "-movflags",
                    "+faststart",
                    str(video_destino),
                ]
            )

            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise RuntimeError(f"FFmpeg falhou ao renderizar {video_destino.name}: {proc.stderr.strip()}")

    def editar_clipe_plataforma(
        self,
        clipe: Dict[str, Any],
        plataforma_id: str,
        seq: int = 1,
        gerar_thumb: bool = True,
        video_reuso: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Edita um clipe aprovado para uma plataforma específica, gerando vídeo, thumb e JSON."""
        canal_id = str(clipe.get("canal_id") or "")
        canal_cfg, plat_cfg = self._obter_canal_e_plataforma(canal_id, plataforma_id)

        video_origem = Path(str(clipe["arquivo_caminho"]))
        info = obter_info_video(video_origem)
        corte_inicio, corte_fim = self._resolver_timestamps_corte(
            clipe,
            duracao_total=info["duracao_seg"],
            max_duration_sec=float(plat_cfg.get("max_duration_sec", 60)),
        )
        duracao_corte = max(0.5, corte_fim - corte_inicio)

        output_subdir = str(plat_cfg.get("output_subdir", plataforma_id))
        pasta_saida = self.output_dir / canal_id / output_subdir
        pasta_saida.mkdir(parents=True, exist_ok=True)

        nome_video = self._gerar_nome_arquivo(canal_cfg, plataforma_id, clipe, seq=seq)
        caminho_video = pasta_saida / nome_video
        stem = caminho_video.stem

        legendas_rel = _extrair_legendas_relativas(clipe, corte_inicio, duracao_corte)
        zooms_rel = _extrair_zooms_relativos(clipe, corte_inicio, duracao_corte)

        caminho_srt = pasta_saida / f"{stem}.srt"
        gerar_legenda_srt(legendas_rel, caminho_srt)

        caminho_ass: Optional[Path] = None
        if legendas_rel and ffmpeg_suporta_filtro("ass"):
            caminho_ass = pasta_saida / f"{stem}.ass"
            gerar_legenda_ass(
                legendas_rel,
                canal_cfg=canal_cfg,
                largura=int(plat_cfg["width"]),
                altura=int(plat_cfg["height"]),
                caminho_ass=caminho_ass,
            )

        if video_reuso is not None and video_reuso.exists():
            shutil.copy2(video_reuso, caminho_video)
        else:
            self._renderizar_video_ffmpeg(
                video_origem=video_origem,
                video_destino=caminho_video,
                corte_inicio=corte_inicio,
                duracao_corte=duracao_corte,
                canal_cfg=canal_cfg,
                plat_cfg=plat_cfg,
                legendas_rel=legendas_rel,
                zooms_rel=zooms_rel,
                has_audio=bool(info["has_audio"]),
                caminho_ass=caminho_ass,
            )

        aspect_ratio = str(plat_cfg.get("aspect_ratio", "16:9"))
        caminho_thumb: Optional[Path] = None
        if gerar_thumb:
            thumb_info = clipe.get("thumbnail") or {}
            ts_thumb = float(
                thumb_info.get("timestamp_seg")
                if thumb_info.get("timestamp_seg") is not None
                else clipe.get("thumbnail_frame_sec")
                if clipe.get("thumbnail_frame_sec") is not None
                else (corte_inicio + duracao_corte * 0.5)
            )
            texto_thumb = str(
                thumb_info.get("texto_principal")
                or (clipe.get("metadados_post") or {}).get("titulo_curto")
                or clipe.get("resumo_jogada")
                or canal_cfg.get("tagline", "")
            )
            subtexto_thumb = str(thumb_info.get("subtexto") or "")
            sufixo = aspect_ratio.replace(":", "x")
            caminho_thumb = pasta_saida / f"{stem}_thumb_{sufixo}.png"
            self.thumb_generator.gerar(
                video_path=video_origem,
                canal_id=canal_id,
                output_path=caminho_thumb,
                aspect_ratio=aspect_ratio,
                timestamp_seg=ts_thumb,
                texto_principal=texto_thumb,
                subtexto=subtexto_thumb,
            )

        metadados = construir_metadados_post(
            clipe=clipe,
            canal_cfg=canal_cfg,
            plataforma_id=plataforma_id,
            formato=aspect_ratio,
            caminho_video=caminho_video,
            caminho_thumb=caminho_thumb,
            caminho_srt=caminho_srt,
            duracao_seg=duracao_corte,
            tipo_video="individual",
            seq=seq,
        )
        caminho_meta = pasta_saida / f"{stem}.json"
        caminho_meta.write_text(json.dumps(metadados, ensure_ascii=False, indent=2), encoding="utf-8")

        if self.logger_db is not None and hasattr(self.logger_db, "registrar_corte_gerado"):
            self.logger_db.registrar_corte_gerado(
                {
                    "clip_id": metadados["clip_id"],
                    "canal_id": canal_id,
                    "plataforma": plataforma_id,
                    "formato": aspect_ratio,
                    "tipo_video": "individual",
                    "arquivo_video": str(caminho_video),
                    "arquivo_thumb": str(caminho_thumb) if caminho_thumb else "",
                    "arquivo_metadata": str(caminho_meta),
                    "titulo": metadados["titulo"],
                    "duracao_seg": duracao_corte,
                    "status": "PRONTO",
                }
            )

        return {
            "clip_id": metadados["clip_id"],
            "canal_id": canal_id,
            "plataforma": plataforma_id,
            "formato": aspect_ratio,
            "tipo_video": "individual",
            "arquivo_video": str(caminho_video),
            "arquivo_thumb": str(caminho_thumb) if caminho_thumb else "",
            "arquivo_metadata": str(caminho_meta),
            "arquivo_legenda_srt": str(caminho_srt),
            "titulo": metadados["titulo"],
            "duracao_seg": round(duracao_corte, 2),
        }

    def editar_clipe_todas_plataformas(
        self,
        clipe: Dict[str, Any],
        plataformas: Optional[Sequence[str]] = None,
        seq: int = 1,
    ) -> List[Dict[str, Any]]:
        """Exporta um clipe aprovado para todas as plataformas configuradas (9:16 e 16:9)."""
        alvos = list(plataformas) if plataformas else list(self.config.get("platforms", {}).keys())
        resultados: List[Dict[str, Any]] = []

        # Reaproveita o stream 9:16 já renderizado entre plataformas verticais de mesma duração
        video_origem = Path(str(clipe["arquivo_caminho"]))
        info = obter_info_video(video_origem)
        cache_render: Dict[Tuple[str, int, int, float, float], Path] = {}

        for plat_id in alvos:
            plat_cfg = self.config["platforms"][plat_id]
            ini, fim = self._resolver_timestamps_corte(
                clipe,
                duracao_total=info["duracao_seg"],
                max_duration_sec=float(plat_cfg.get("max_duration_sec", 60)),
            )
            chave = (
                str(plat_cfg.get("aspect_ratio")),
                int(plat_cfg.get("width", 1080)),
                int(plat_cfg.get("height", 1920)),
                ini,
                fim,
            )
            reuso = cache_render.get(chave)
            entrega = self.editar_clipe_plataforma(
                clipe=clipe,
                plataforma_id=plat_id,
                seq=seq,
                gerar_thumb=True,
                video_reuso=reuso,
            )
            if chave not in cache_render:
                cache_render[chave] = Path(entrega["arquivo_video"])
            resultados.append(entrega)

        return resultados

    def gerar_compilado_canal(
        self,
        canal_id: str,
        arquivos_video_16_9: Sequence[Path | str],
        clipes_origem: Optional[Sequence[Dict[str, Any]]] = None,
        seq: int = 1,
        titulo_custom: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Concatena múltiplos cortes 16:9 de um canal em um compilado para YouTube Horizontal."""
        canal_cfg, plat_cfg = self._obter_canal_e_plataforma(canal_id, "youtube_horizontal")
        min_clips = int(plat_cfg.get("compilation_min_clips", 2))
        caminhos = [Path(p) for p in arquivos_video_16_9 if Path(p).exists()]
        if len(caminhos) < min_clips:
            return None

        ffmpeg_bin = _encontrar_binario("ffmpeg")
        largura = int(plat_cfg.get("width", 1920))
        altura = int(plat_cfg.get("height", 1080))
        vcodec = str(plat_cfg.get("video_codec", "libx264"))
        acodec = str(plat_cfg.get("audio_codec", "aac"))
        abitrate = str(plat_cfg.get("audio_bitrate", "256k"))
        crf = int(plat_cfg.get("crf", 18))

        infos = [obter_info_video(p) for p in caminhos]
        algum_tem_audio = any(i["has_audio"] for i in infos)

        inputs: List[str] = []
        filtros: List[str] = []
        concat_streams: List[str] = []

        for idx, (caminho, info) in enumerate(zip(caminhos, infos)):
            inputs.extend(["-i", str(caminho)])
            filtros.append(
                f"[{idx}:v]scale={largura}:{altura}:force_original_aspect_ratio=decrease,"
                f"pad={largura}:{altura}:(ow-iw)/2:(oh-ih)/2:black,fps=30,setsar=1[v{idx}]"
            )
            if algum_tem_audio:
                if info["has_audio"]:
                    filtros.append(
                        f"[{idx}:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[a{idx}]"
                    )
                else:
                    dur = max(0.5, float(info["duracao_seg"]))
                    filtros.append(
                        f"anullsrc=r=44100:cl=stereo:d={dur:.3f}[a{idx}]"
                    )
                concat_streams.append(f"[v{idx}][a{idx}]")
            else:
                concat_streams.append(f"[v{idx}]")

        n = len(caminhos)
        if algum_tem_audio:
            filtros.append(f"{''.join(concat_streams)}concat=n={n}:v=1:a=1[vout][aout]")
        else:
            filtros.append(f"{''.join(concat_streams)}concat=n={n}:v=1:a=0[vout]")

        pasta_saida = self.output_dir / canal_id / str(plat_cfg.get("output_subdir", "youtube_horizontal"))
        pasta_saida.mkdir(parents=True, exist_ok=True)
        naming = canal_cfg.get("file_naming", {})
        data_hoje = datetime.now(timezone.utc).strftime(str(naming.get("date_format", "%Y%m%d")))
        padrao = str(naming.get("compilation_pattern", "{channel_id}_compilado_{date}_{seq:03d}.mp4"))
        caminho_video = pasta_saida / padrao.format(channel_id=canal_id, date=data_hoje, seq=seq)
        stem = caminho_video.stem

        cmd: List[str] = [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            *inputs,
            "-filter_complex",
            ";".join(filtros),
            "-map",
            "[vout]",
        ]
        if algum_tem_audio:
            cmd.extend(["-map", "[aout]", "-c:a", acodec, "-b:a", abitrate])
        else:
            cmd.append("-an")

        cmd.extend(
            [
                "-c:v",
                vcodec,
                "-preset",
                self.fast_preset,
                "-crf",
                str(crf),
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(caminho_video),
            ]
        )

        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg falhou ao gerar compilado {caminho_video.name}: {proc.stderr.strip()}")

        info_final = obter_info_video(caminho_video)
        primeiro_clipe = dict(clipes_origem[0]) if clipes_origem else {"clip_id": f"compilado_{canal_id}_{seq:03d}"}
        caminho_thumb = pasta_saida / f"{stem}_thumb_16x9.png"
        self.thumb_generator.gerar(
            video_path=caminho_video,
            canal_id=canal_id,
            output_path=caminho_thumb,
            aspect_ratio="16:9",
            timestamp_seg=min(2.0, info_final["duracao_seg"] * 0.25),
            texto_principal=f"COMPILADO #{seq}",
            subtexto=str(canal_cfg.get("badge_text", canal_cfg.get("name", ""))),
        )

        metadados = construir_metadados_post(
            clipe=primeiro_clipe,
            canal_cfg=canal_cfg,
            plataforma_id="youtube_horizontal",
            formato="16:9",
            caminho_video=caminho_video,
            caminho_thumb=caminho_thumb,
            caminho_srt=None,
            duracao_seg=info_final["duracao_seg"],
            tipo_video="compilado",
            seq=seq,
            titulo_override=titulo_custom,
        )
        metadados["clipes_incluidos"] = [str(p) for p in caminhos]
        caminho_meta = pasta_saida / f"{stem}.json"
        caminho_meta.write_text(json.dumps(metadados, ensure_ascii=False, indent=2), encoding="utf-8")

        if self.logger_db is not None and hasattr(self.logger_db, "registrar_corte_gerado"):
            self.logger_db.registrar_corte_gerado(
                {
                    "clip_id": f"compilado_{canal_id}_{seq:03d}",
                    "canal_id": canal_id,
                    "plataforma": "youtube_horizontal",
                    "formato": "16:9",
                    "tipo_video": "compilado",
                    "arquivo_video": str(caminho_video),
                    "arquivo_thumb": str(caminho_thumb),
                    "arquivo_metadata": str(caminho_meta),
                    "titulo": metadados["titulo"],
                    "duracao_seg": info_final["duracao_seg"],
                    "status": "PRONTO",
                }
            )

        return {
            "clip_id": f"compilado_{canal_id}_{seq:03d}",
            "canal_id": canal_id,
            "plataforma": "youtube_horizontal",
            "formato": "16:9",
            "tipo_video": "compilado",
            "arquivo_video": str(caminho_video),
            "arquivo_thumb": str(caminho_thumb),
            "arquivo_metadata": str(caminho_meta),
            "titulo": metadados["titulo"],
            "duracao_seg": round(info_final["duracao_seg"], 2),
            "total_clipes": len(caminhos),
        }

    def processar_triagem(
        self,
        triagem_path: Optional[Path | str] = None,
        plataformas: Optional[Sequence[str]] = None,
        gerar_compilado: bool = True,
    ) -> Dict[str, Any]:
        """Lê `data/triagem.json`, edita todos os clipes aprovados e gera compilados por canal."""
        caminho_triagem = Path(triagem_path) if triagem_path else self.raiz / "data" / "triagem.json"
        if not caminho_triagem.exists():
            return {
                "status": "SEM_TRIAGEM",
                "clipes_processados": 0,
                "cortes_gerados": [],
                "compilados_gerados": [],
                "erros": [],
            }

        exec_uid: Optional[str] = None
        if self.logger_db is not None and hasattr(self.logger_db, "registrar_execucao"):
            exec_uid = self.logger_db.registrar_execucao(
                modulo="editing",
                acao="processar_triagem",
                status="EM_ANDAMENTO",
                origem=str(caminho_triagem),
                destino=str(self.output_dir),
            )

        manifesto = json.loads(caminho_triagem.read_text(encoding="utf-8"))
        aprovados = manifesto.get("aprovados")
        if aprovados is None:
            aprovados = [
                c for c in manifesto.get("clipes", []) if str(c.get("status_triagem")) == "APROVADO"
            ]

        cortes_gerados: List[Dict[str, Any]] = []
        compilados_gerados: List[Dict[str, Any]] = []
        erros: List[Dict[str, str]] = []
        videos_16_9_por_canal: Dict[str, List[Path]] = {}
        clipes_por_canal: Dict[str, List[Dict[str, Any]]] = {}

        for seq, clipe in enumerate(aprovados, start=1):
            canal_id = str(clipe.get("canal_id") or "")
            if canal_id not in self.config.get("channels", {}):
                erros.append(
                    {
                        "clip_id": str(clipe.get("clip_id") or ""),
                        "erro": f"Canal desconhecido ou vazio: '{canal_id}'",
                    }
                )
                continue
            try:
                entregas = self.editar_clipe_todas_plataformas(
                    clipe=clipe,
                    plataformas=plataformas,
                    seq=seq,
                )
                cortes_gerados.extend(entregas)
                for entrega in entregas:
                    if entrega.get("plataforma") == "youtube_horizontal":
                        videos_16_9_por_canal.setdefault(canal_id, []).append(Path(entrega["arquivo_video"]))
                        clipes_por_canal.setdefault(canal_id, []).append(clipe)
            except Exception as exc:
                erros.append({"clip_id": str(clipe.get("clip_id") or ""), "erro": str(exc)})

        if gerar_compilado:
            for canal_id, lista_videos in videos_16_9_por_canal.items():
                try:
                    comp = self.gerar_compilado_canal(
                        canal_id=canal_id,
                        arquivos_video_16_9=lista_videos,
                        clipes_origem=clipes_por_canal.get(canal_id),
                        seq=1,
                    )
                    if comp is not None:
                        compilados_gerados.append(comp)
                except Exception as exc:
                    erros.append({"clip_id": f"compilado_{canal_id}", "erro": str(exc)})

        status_final = "CONCLUIDO" if not erros else "CONCLUIDO_COM_AVISOS"
        resumo = {
            "status": status_final,
            "clipes_processados": len(aprovados),
            "cortes_gerados": cortes_gerados,
            "compilados_gerados": compilados_gerados,
            "erros": erros,
        }

        if exec_uid and self.logger_db is not None and hasattr(self.logger_db, "finalizar_execucao"):
            self.logger_db.finalizar_execucao(
                exec_uid,
                status=status_final,
                detalhes={
                    "clipes_processados": len(aprovados),
                    "total_cortes": len(cortes_gerados),
                    "total_compilados": len(compilados_gerados),
                    "total_erros": len(erros),
                },
                erro="; ".join(e["erro"] for e in erros) if erros else "",
            )

        return resumo
