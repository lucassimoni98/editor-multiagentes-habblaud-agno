"""Gerador de thumbnails 16:9 e 9:16 com identidade visual por canal.

Extrai o frame de maior impacto via FFmpeg e renderiza com Pillow:
- Ajuste de contraste e saturação conforme identidade do canal;
- Moldura colorida e vinheta de leitura;
- Texto principal em alto contraste com contorno grosso e sombra;
- Selo/badge visual do canal ("LEÃO DO FRENÉTICO" ou "REI DO ARAM").
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

try:
    from src.storage.logger_db import StudioLoggerDB
except Exception:  # pragma: no cover - opcional quando módulo de storage não está disponível
    StudioLoggerDB = None  # type: ignore[assignment,misc]


def resolver_raiz_projeto() -> Path:
    """Resolve a raiz do projeto de forma compatível com execução local e PyInstaller."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def carregar_config_canais(config_path: Optional[Path] = None) -> Dict[str, Any]:
    """Carrega `config/channels.json` a partir do caminho informado ou da raiz do projeto."""
    caminho = Path(config_path) if config_path else resolver_raiz_projeto() / "config" / "channels.json"
    if not caminho.exists():
        raise FileNotFoundError(f"Arquivo de configuração de canais não encontrado: {caminho}")
    with caminho.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _hex_para_rgba(cor_hex: str, alpha: int = 255) -> Tuple[int, int, int, int]:
    """Converte cor hexadecimal (#RRGGBB ou #RGB) em tupla RGBA."""
    limpa = cor_hex.strip().lstrip("#")
    if len(limpa) == 3:
        limpa = "".join(c * 2 for c in limpa)
    if len(limpa) != 6:
        return (255, 255, 255, alpha)
    return (
        int(limpa[0:2], 16),
        int(limpa[2:4], 16),
        int(limpa[4:6], 16),
        max(0, min(255, alpha)),
    )


def _candidatos_fonte_sistema(nomes_preferidos: Sequence[str]) -> List[Path]:
    """Monta lista ordenada de caminhos de fontes TrueType/TTC no sistema operacional."""
    diretorios = [
        resolver_raiz_projeto() / "assets" / "fonts",
        Path("/System/Library/Fonts/Supplemental"),
        Path("/System/Library/Fonts"),
        Path("/Library/Fonts"),
        Path.home() / "Library" / "Fonts",
        Path("/usr/share/fonts/truetype/dejavu"),
        Path("/usr/share/fonts/truetype/liberation"),
        Path("/usr/share/fonts"),
        Path("C:/Windows/Fonts"),
    ]

    nomes_padrao = [
        "Impact.ttf",
        "Arial Black.ttf",
        "Arial Bold.ttf",
        "HelveticaNeue.ttc",
        "Helvetica.ttc",
        "Avenir Next.ttc",
        "DejaVuSans-Bold.ttf",
        "LiberationSans-Bold.ttf",
        "arialbd.ttf",
    ]

    candidatos: List[Path] = []
    nomes_busca: List[str] = []
    for nome in nomes_preferidos:
        limpo = nome.strip()
        if not limpo:
            continue
        for ext in (".ttf", ".otf", ".ttc"):
            nomes_busca.append(f"{limpo}{ext}")
            nomes_busca.append(f"{limpo.replace(' ', '')}{ext}")
            nomes_busca.append(f"{limpo.replace(' ', '-')}{ext}")
    nomes_busca.extend(nomes_padrao)

    vistos = set()
    for pasta in diretorios:
        if not pasta.exists():
            continue
        for nome_arquivo in nomes_busca:
            caminho = pasta / nome_arquivo
            chave = str(caminho).lower()
            if chave not in vistos and caminho.is_file():
                vistos.add(chave)
                candidatos.append(caminho)
    return candidatos


def carregar_fonte(
    nomes_preferidos: Sequence[str],
    tamanho: int,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Carrega a primeira fonte TrueType disponível com fallback seguro."""
    tamanho_seguro = max(12, int(tamanho))
    for caminho in _candidatos_fonte_sistema(nomes_preferidos):
        try:
            return ImageFont.truetype(str(caminho), size=tamanho_seguro)
        except OSError:
            continue
    return ImageFont.load_default()


def _encontrar_ffmpeg() -> str:
    """Localiza o binário do FFmpeg no PATH ou caminhos padrão do macOS/Homebrew."""
    encontrado = shutil.which("ffmpeg")
    if encontrado:
        return encontrado
    for candidato in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"):
        if os.path.isfile(candidato) and os.access(candidato, os.X_OK):
            return candidato
    raise RuntimeError("FFmpeg não encontrado no PATH do sistema.")


def extrair_frame_video(
    video_path: Path | str,
    timestamp_seg: float = 1.0,
    output_image_path: Optional[Path | str] = None,
) -> Image.Image:
    """Extrai um frame específico do vídeo usando FFmpeg e retorna uma imagem PIL RGB."""
    caminho_video = Path(video_path)
    if not caminho_video.exists():
        raise FileNotFoundError(f"Vídeo não encontrado para extração de frame: {caminho_video}")

    ffmpeg_bin = _encontrar_ffmpeg()
    ts = max(0.0, float(timestamp_seg))
    tentativas = [ts, 0.5, 0.0]

    temp_dir: Optional[tempfile.TemporaryDirectory[str]] = None
    if output_image_path:
        destino = Path(output_image_path)
        destino.parent.mkdir(parents=True, exist_ok=True)
    else:
        temp_dir = tempfile.TemporaryDirectory(prefix="gms_frame_")
        destino = Path(temp_dir.name) / "frame.png"

    try:
        ultimo_erro = ""
        for ponto in tentativas:
            if destino.exists():
                destino.unlink()
            cmd = [
                ffmpeg_bin,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-ss",
                f"{ponto:.3f}",
                "-i",
                str(caminho_video),
                "-frames:v",
                "1",
                str(destino),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode == 0 and destino.exists() and destino.stat().st_size > 0:
                with Image.open(destino) as img:
                    return img.convert("RGB")
            ultimo_erro = proc.stderr.strip() or f"exit code {proc.returncode}"
        raise RuntimeError(f"Falha ao extrair frame de {caminho_video}: {ultimo_erro}")
    finally:
        if temp_dir is not None:
            temp_dir.cleanup()


def _redimensionar_cover(imagem: Image.Image, largura: int, altura: int) -> Image.Image:
    """Redimensiona e recorta a imagem no modo cover mantendo proporção sem distorcer."""
    orig_w, orig_h = imagem.size
    escala = max(largura / orig_w, altura / orig_h)
    novo_w = max(largura, int(round(orig_w * escala)))
    novo_h = max(altura, int(round(orig_h * escala)))
    redim = imagem.resize((novo_w, novo_h), Image.Resampling.LANCZOS)
    left = (novo_w - largura) // 2
    top = (novo_h - altura) // 2
    return redim.crop((left, top, left + largura, top + altura))


def _aplicar_vinheta_e_gradiente(imagem_rgba: Image.Image) -> Image.Image:
    """Aplica gradiente escuro sutil no topo e na base para melhorar contraste de leitura."""
    w, h = imagem_rgba.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # Gradiente superior (para badge)
    topo_h = int(h * 0.22)
    for y in range(topo_h):
        alpha = int(145 * (1.0 - y / max(1, topo_h)))
        draw.line([(0, y), (w, y)], fill=(5, 8, 15, alpha))

    # Gradiente inferior (para headline)
    base_inicio = int(h * 0.56)
    base_h = h - base_inicio
    for idx in range(base_h):
        alpha = int(215 * (idx / max(1, base_h)))
        y = base_inicio + idx
        draw.line([(0, y), (w, y)], fill=(5, 8, 15, alpha))

    return Image.alpha_composite(imagem_rgba, overlay)


def renderizar_badge_canal(
    canal_cfg: Dict[str, Any],
    largura_referencia: int = 1280,
    escala: float = 1.0,
) -> Image.Image:
    """Renderiza o selo/badge visual do canal em PNG RGBA pronto para overlay em thumb ou vídeo."""
    badge_cfg = canal_cfg.get("badge", {})
    typo_cfg = canal_cfg.get("typography", {})
    palette = canal_cfg.get("palette", {})

    texto = str(badge_cfg.get("text") or canal_cfg.get("badge_text") or canal_cfg.get("name", "CANAL")).upper()
    cor_bg = str(badge_cfg.get("bg_color") or palette.get("badge_bg", "#FF4655"))
    cor_borda = str(badge_cfg.get("border_color") or palette.get("secondary", "#FFB800"))
    cor_texto = str(badge_cfg.get("text_color") or palette.get("badge_text", "#FFFFFF"))
    opacidade = float(badge_cfg.get("opacity", 0.94))
    alpha_bg = int(round(max(0.2, min(1.0, opacidade)) * 255))

    font_size = max(18, int(round(largura_referencia * 0.028 * escala)))
    fontes_pref = [typo_cfg.get("badge_font", "")] + list(typo_cfg.get("fallback_fonts", []))
    fonte = carregar_fonte(fontes_pref, font_size)

    tmp = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    tmp_draw = ImageDraw.Draw(tmp)
    bbox = tmp_draw.textbbox((0, 0), texto, font=fonte)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]

    pad_x = max(20, int(font_size * 0.75))
    pad_y = max(10, int(font_size * 0.42))
    border_w = max(3, int(round(font_size * 0.11)))
    shadow_offset = max(4, int(round(font_size * 0.14)))
    accent_bar_w = max(8, int(round(font_size * 0.26)))

    pill_w = text_w + pad_x * 2 + accent_bar_w + 10
    pill_h = text_h + pad_y * 2
    canvas_w = pill_w + shadow_offset * 2
    canvas_h = pill_h + shadow_offset * 2
    radius = max(10, pill_h // 4)

    # Sombra suave
    sombra = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    sombra_draw = ImageDraw.Draw(sombra)
    sombra_draw.rounded_rectangle(
        (shadow_offset, shadow_offset, shadow_offset + pill_w, shadow_offset + pill_h),
        radius=radius,
        fill=(0, 0, 0, 145),
    )
    sombra = sombra.filter(ImageFilter.GaussianBlur(radius=3))

    badge = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(badge)
    draw.rounded_rectangle(
        (0, 0, pill_w, pill_h),
        radius=radius,
        fill=_hex_para_rgba(cor_bg, alpha_bg),
        outline=_hex_para_rgba(cor_borda, 255),
        width=border_w,
    )

    # Faixa lateral de destaque (identidade gamer)
    barra_x0 = border_w + 8
    barra_y0 = border_w + 6
    barra_y1 = pill_h - border_w - 6
    draw.rounded_rectangle(
        (barra_x0, barra_y0, barra_x0 + accent_bar_w, barra_y1),
        radius=max(3, accent_bar_w // 2),
        fill=_hex_para_rgba(cor_borda, 255),
    )

    text_x = barra_x0 + accent_bar_w + 12 - bbox[0]
    text_y = (pill_h - text_h) // 2 - bbox[1]
    draw.text(
        (text_x, text_y),
        texto,
        font=fonte,
        fill=_hex_para_rgba(cor_texto, 255),
    )

    return Image.alpha_composite(sombra, badge)


def _quebrar_linhas_texto(
    draw: ImageDraw.ImageDraw,
    texto: str,
    fonte: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    largura_max: int,
    max_linhas: int = 3,
) -> List[str]:
    """Quebra texto em múltiplas linhas respeitando largura máxima."""
    palavras = texto.split()
    if not palavras:
        return []

    linhas: List[str] = []
    atual: List[str] = []
    for palavra in palavras:
        candidato = " ".join(atual + [palavra])
        bbox = draw.textbbox((0, 0), candidato, font=fonte)
        if bbox[2] - bbox[0] <= largura_max or not atual:
            atual.append(palavra)
        else:
            linhas.append(" ".join(atual))
            atual = [palavra]
            if len(linhas) >= max_linhas - 1:
                break
    if atual:
        linhas.append(" ".join(atual))

    # Se sobraram palavras além de max_linhas, anexa na última linha
    consumidas = sum(len(l.split()) for l in linhas)
    if consumidas < len(palavras) and linhas:
        restante = " ".join(palavras[consumidas:])
        linhas[-1] = f"{linhas[-1]} {restante}".strip()

    return linhas[:max_linhas]


def _preparar_headline(texto: str, rules: Dict[str, Any]) -> str:
    """Normaliza headline da thumbnail seguindo regras de caixa alta e limite de palavras."""
    limpo = " ".join(str(texto or "").split())
    if not limpo:
        return ""
    max_words = int(rules.get("max_words", 5))
    palavras = limpo.split()
    if max_words > 0 and len(palavras) > max_words:
        limpo = " ".join(palavras[:max_words])
    if rules.get("uppercase_headline", True):
        limpo = limpo.upper()
    return limpo


def gerar_thumbnail(
    video_path: Path | str,
    canal_id: str,
    output_path: Path | str,
    aspect_ratio: str = "16:9",
    timestamp_seg: float = 1.0,
    texto_principal: str = "",
    subtexto: str = "",
    config_path: Optional[Path] = None,
) -> Path:
    """Extrai frame do vídeo e renderiza uma thumbnail 16:9 ou 9:16 com a identidade do canal."""
    config = carregar_config_canais(config_path)
    canais = config.get("channels", {})
    if canal_id not in canais:
        raise ValueError(f"Canal '{canal_id}' não encontrado em config/channels.json.")

    canal_cfg = canais[canal_id]
    rules = canal_cfg.get("thumbnail_rules", {})
    palette = canal_cfg.get("palette", {})
    typo = canal_cfg.get("typography", {})
    plataformas = config.get("platforms", {})

    if aspect_ratio == "9:16":
        thumb_dim = plataformas.get("tiktok", {}).get("thumbnail_size", {"width": 1080, "height": 1920})
    elif aspect_ratio == "16:9":
        thumb_dim = plataformas.get("youtube_horizontal", {}).get("thumbnail_size", {"width": 1280, "height": 720})
    else:
        raise ValueError(f"Proporção não suportada para thumbnail: {aspect_ratio}. Use '16:9' ou '9:16'.")

    largura = int(thumb_dim.get("width", 1280 if aspect_ratio == "16:9" else 1080))
    altura = int(thumb_dim.get("height", 720 if aspect_ratio == "16:9" else 1920))

    # 1. Extrai e ajusta frame
    frame = extrair_frame_video(video_path, timestamp_seg=timestamp_seg)
    canvas_rgb = _redimensionar_cover(frame, largura, altura)

    contrast_boost = float(rules.get("contrast_boost", 1.15))
    saturation_boost = float(rules.get("saturation_boost", 1.18))
    canvas_rgb = ImageEnhance.Contrast(canvas_rgb).enhance(contrast_boost)
    canvas_rgb = ImageEnhance.Color(canvas_rgb).enhance(saturation_boost)
    canvas = _aplicar_vinheta_e_gradiente(canvas_rgb.convert("RGBA"))

    draw = ImageDraw.Draw(canvas)
    safe_margin_pct = float(rules.get("safe_margin_pct", 0.06))
    margin_x = int(largura * safe_margin_pct)
    margin_y = int(altura * safe_margin_pct)

    # 2. Moldura do canal
    border_px = max(6, int(rules.get("border_thickness_px", 14)))
    border_color = _hex_para_rgba(str(rules.get("border_color") or palette.get("primary", "#FF4655")), 255)
    for offset in range(border_px):
        draw.rectangle(
            (offset, offset, largura - 1 - offset, altura - 1 - offset),
            outline=border_color,
        )

    # 3. Selo/Badge do canal
    if rules.get("include_channel_badge", True):
        badge_escala = 1.25 if aspect_ratio == "9:16" else 1.05
        badge_img = renderizar_badge_canal(canal_cfg, largura_referencia=largura, escala=badge_escala)
        if aspect_ratio == "9:16":
            bx = (largura - badge_img.width) // 2
            by = margin_y + border_px
        else:
            bx = margin_x + border_px
            by = margin_y + border_px
        canvas.alpha_composite(badge_img, (bx, by))

    # 4. Texto principal de alto contraste com contorno
    headline = _preparar_headline(texto_principal or canal_cfg.get("tagline", ""), rules)
    fontes_headline = [typo.get("headline_font", "")] + list(typo.get("fallback_fonts", []))
    cor_headline = _hex_para_rgba(str(rules.get("headline_color") or palette.get("secondary", "#FFB800")), 255)
    cor_stroke = _hex_para_rgba(str(rules.get("headline_stroke_color") or palette.get("text_stroke", "#0A0E14")), 255)
    stroke_w = max(4, int(rules.get("headline_stroke_width", 8)))

    largura_util = largura - (margin_x + border_px) * 2
    tamanho_base = int(largura * (0.115 if aspect_ratio == "9:16" else 0.088))
    fonte_headline = carregar_fonte(fontes_headline, tamanho_base)
    linhas = _quebrar_linhas_texto(draw, headline, fonte_headline, largura_util, max_linhas=3)

    # Ajusta fonte para baixo caso alguma linha ainda passe da largura útil
    while tamanho_base > 34 and linhas:
        maior_w = max(draw.textbbox((0, 0), linha, font=fonte_headline, stroke_width=stroke_w)[2] for linha in linhas)
        if maior_w <= largura_util:
            break
        tamanho_base -= 6
        fonte_headline = carregar_fonte(fontes_headline, tamanho_base)
        linhas = _quebrar_linhas_texto(draw, headline, fonte_headline, largura_util, max_linhas=3)

    subtexto_limpo = " ".join(str(subtexto or "").split()).upper()
    fonte_sub = carregar_fonte(fontes_headline, max(24, int(tamanho_base * 0.44)))

    espacamento = int(tamanho_base * 0.16)
    alturas_linhas: List[int] = []
    for linha in linhas:
        bb = draw.textbbox((0, 0), linha, font=fonte_headline, stroke_width=stroke_w)
        alturas_linhas.append(bb[3] - bb[1])

    bloco_h = sum(alturas_linhas) + espacamento * max(0, len(linhas) - 1)
    sub_h = 0
    if subtexto_limpo:
        sbb = draw.textbbox((0, 0), subtexto_limpo, font=fonte_sub, stroke_width=max(2, stroke_w // 2))
        sub_h = (sbb[3] - sbb[1]) + 24

    y_atual = altura - margin_y - border_px - bloco_h - sub_h - 10
    for idx, linha in enumerate(linhas):
        bb = draw.textbbox((0, 0), linha, font=fonte_headline, stroke_width=stroke_w)
        lw = bb[2] - bb[0]
        x = (largura - lw) // 2 - bb[0]
        # Sombra projetada
        draw.text(
            (x + 6, y_atual + 6),
            linha,
            font=fonte_headline,
            fill=(0, 0, 0, 180),
            stroke_width=stroke_w,
            stroke_fill=(0, 0, 0, 180),
        )
        draw.text(
            (x, y_atual),
            linha,
            font=fonte_headline,
            fill=cor_headline,
            stroke_width=stroke_w,
            stroke_fill=cor_stroke,
        )
        y_atual += alturas_linhas[idx] + espacamento

    if subtexto_limpo:
        sbb = draw.textbbox((0, 0), subtexto_limpo, font=fonte_sub, stroke_width=max(2, stroke_w // 2))
        sw = sbb[2] - sbb[0]
        sh = sbb[3] - sbb[1]
        pad_sx, pad_sy = 18, 8
        rx0 = max(margin_x + border_px, (largura - sw) // 2 - pad_sx)
        ry0 = y_atual + 4
        rx1 = min(largura - margin_x - border_px, rx0 + sw + pad_sx * 2)
        ry1 = ry0 + sh + pad_sy * 2
        draw.rounded_rectangle(
            (rx0, ry0, rx1, ry1),
            radius=10,
            fill=_hex_para_rgba(str(palette.get("background", "#0F1923")), 220),
            outline=border_color,
            width=3,
        )
        draw.text(
            ((rx0 + rx1 - sw) // 2 - sbb[0], (ry0 + ry1 - sh) // 2 - sbb[1]),
            subtexto_limpo,
            font=fonte_sub,
            fill=_hex_para_rgba(str(palette.get("text_primary", "#FFFFFF")), 255),
        )

    destino = Path(output_path)
    destino.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(str(destino), format="PNG", optimize=True)
    return destino


class ThumbnailGenerator:
    """Orquestra a geração de thumbnails 16:9 e 9:16 para clipes aprovados."""

    def __init__(
        self,
        config_path: Optional[Path] = None,
        logger_db: Optional[Any] = None,
    ) -> None:
        self.config_path = Path(config_path) if config_path else resolver_raiz_projeto() / "config" / "channels.json"
        self.config = carregar_config_canais(self.config_path)
        self.logger_db = logger_db

    def gerar(
        self,
        video_path: Path | str,
        canal_id: str,
        output_path: Path | str,
        aspect_ratio: str = "16:9",
        timestamp_seg: float = 1.0,
        texto_principal: str = "",
        subtexto: str = "",
    ) -> Path:
        """Gera uma thumbnail individual e registra auditoria se `logger_db` estiver configurado."""
        caminho_gerado = gerar_thumbnail(
            video_path=video_path,
            canal_id=canal_id,
            output_path=output_path,
            aspect_ratio=aspect_ratio,
            timestamp_seg=timestamp_seg,
            texto_principal=texto_principal,
            subtexto=subtexto,
            config_path=self.config_path,
        )
        if self.logger_db is not None and hasattr(self.logger_db, "registrar_execucao"):
            self.logger_db.registrar_execucao(
                modulo="thumbnails",
                acao=f"gerar_thumbnail_{aspect_ratio}",
                status="CONCLUIDO",
                origem=str(video_path),
                destino=str(caminho_gerado),
                detalhes={
                    "canal_id": canal_id,
                    "aspect_ratio": aspect_ratio,
                    "timestamp_seg": timestamp_seg,
                    "texto_principal": texto_principal,
                },
            )
        return caminho_gerado

    def gerar_thumbs_clipe(
        self,
        clipe: Dict[str, Any],
        output_dir: Path | str,
        stem: Optional[str] = None,
        aspect_ratios: Iterable[str] = ("16:9", "9:16"),
    ) -> Dict[str, Path]:
        """Gera thumbnails 16:9 e/ou 9:16 a partir de um item do manifesto `triagem.json`."""
        video_path = Path(clipe["arquivo_caminho"])
        canal_id = str(clipe.get("canal_id") or "")
        thumb_info = clipe.get("thumbnail") or {}
        corte = clipe.get("corte") or {}
        metadados = clipe.get("metadados_post") or {}

        ts = float(
            thumb_info.get("timestamp_seg")
            if thumb_info.get("timestamp_seg") is not None
            else clipe.get("thumbnail_frame_sec")
            if clipe.get("thumbnail_frame_sec") is not None
            else corte.get("inicio_seg", 1.0)
        )
        texto = str(
            thumb_info.get("texto_principal")
            or metadados.get("titulo_curto")
            or metadados.get("titulo_youtube")
            or clipe.get("resumo_jogada")
            or ""
        )
        subtexto = str(thumb_info.get("subtexto") or "")

        pasta = Path(output_dir)
        pasta.mkdir(parents=True, exist_ok=True)
        base_stem = stem or str(clipe.get("clip_id") or video_path.stem)

        resultados: Dict[str, Path] = {}
        for ratio in aspect_ratios:
            sufixo = ratio.replace(":", "x")
            caminho = pasta / f"{base_stem}_thumb_{sufixo}.png"
            resultados[ratio] = self.gerar(
                video_path=video_path,
                canal_id=canal_id,
                output_path=caminho,
                aspect_ratio=ratio,
                timestamp_seg=ts,
                texto_principal=texto,
                subtexto=subtexto,
            )
        return resultados
