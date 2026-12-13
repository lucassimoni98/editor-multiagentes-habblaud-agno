"""Camada de logs e auditoria em SQLite com exportação automática para Excel.

Mantém as tabelas oficiais do Gaming Media Studio:
- execucoes
- clipes_analisados
- cortes_gerados
- heartbeats
- asks_aprovacao

A cada execução relevante (ou chamada explícita a `exportar_excel`), gera/sobrescreve
`data/studio_logs.xlsx` com uma aba por tabela do banco SQLite.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Generator, Iterable, List, Optional, Sequence, Tuple

import pandas as pd


def resolver_raiz_projeto() -> Path:
    """Resolve a raiz do projeto de forma segura (incluindo empacotamento PyInstaller)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def agora_iso() -> str:
    """Retorna timestamp UTC em formato ISO-8601."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _serializar_json(valor: Any) -> str:
    """Serializa objetos Python para string JSON segura."""
    if valor is None:
        return "{}"
    if isinstance(valor, str):
        return valor
    return json.dumps(valor, ensure_ascii=False)


def _deserializar_json(valor: Optional[str], padrao: Any = None) -> Any:
    """Converte string JSON para objeto Python, retornando `padrao` em caso de falha."""
    if not valor:
        return {} if padrao is None else padrao
    try:
        return json.loads(valor)
    except (TypeError, json.JSONDecodeError):
        return {} if padrao is None else padrao


TABELAS_SCHEMA: Dict[str, Tuple[str, List[str]]] = {
    "execucoes": (
        """
        CREATE TABLE IF NOT EXISTS execucoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            execucao_uid TEXT UNIQUE NOT NULL,
            modulo TEXT NOT NULL,
            acao TEXT NOT NULL,
            status TEXT NOT NULL,
            origem TEXT DEFAULT '',
            destino TEXT DEFAULT '',
            destinatario TEXT DEFAULT '',
            detalhes_json TEXT DEFAULT '{}',
            erro TEXT DEFAULT '',
            iniciado_em TEXT NOT NULL,
            finalizado_em TEXT DEFAULT ''
        )
        """,
        [
            "id",
            "execucao_uid",
            "modulo",
            "acao",
            "status",
            "origem",
            "destino",
            "destinatario",
            "detalhes_json",
            "erro",
            "iniciado_em",
            "finalizado_em",
        ],
    ),
    "clipes_analisados": (
        """
        CREATE TABLE IF NOT EXISTS clipes_analisados (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            clip_id TEXT UNIQUE NOT NULL,
            file_hash TEXT NOT NULL,
            arquivo_nome TEXT NOT NULL,
            arquivo_caminho TEXT NOT NULL,
            drive_file_id TEXT DEFAULT '',
            duracao_seg REAL DEFAULT 0.0,
            audio_rms_db REAL,
            tem_audio_valido INTEGER DEFAULT 1,
            status_triagem TEXT NOT NULL,
            motivo_descarte TEXT DEFAULT '',
            jogo TEXT DEFAULT '',
            canal_id TEXT DEFAULT '',
            score_zoeira INTEGER DEFAULT 0,
            resumo_jogada TEXT DEFAULT '',
            manifesto_json TEXT DEFAULT '{}',
            custo_estimado_usd REAL DEFAULT 0.0,
            analisado_em TEXT NOT NULL
        )
        """,
        [
            "id",
            "clip_id",
            "file_hash",
            "arquivo_nome",
            "arquivo_caminho",
            "drive_file_id",
            "duracao_seg",
            "audio_rms_db",
            "tem_audio_valido",
            "status_triagem",
            "motivo_descarte",
            "jogo",
            "canal_id",
            "score_zoeira",
            "resumo_jogada",
            "manifesto_json",
            "custo_estimado_usd",
            "analisado_em",
        ],
    ),
    "cortes_gerados": (
        """
        CREATE TABLE IF NOT EXISTS cortes_gerados (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            clip_id TEXT NOT NULL,
            canal_id TEXT NOT NULL,
            plataforma TEXT NOT NULL,
            formato TEXT NOT NULL,
            tipo_video TEXT DEFAULT 'individual',
            arquivo_video TEXT NOT NULL,
            arquivo_thumb TEXT DEFAULT '',
            arquivo_metadata TEXT DEFAULT '',
            titulo TEXT DEFAULT '',
            duracao_seg REAL DEFAULT 0.0,
            status TEXT DEFAULT 'PRONTO',
            criado_em TEXT NOT NULL
        )
        """,
        [
            "id",
            "clip_id",
            "canal_id",
            "plataforma",
            "formato",
            "tipo_video",
            "arquivo_video",
            "arquivo_thumb",
            "arquivo_metadata",
            "titulo",
            "duracao_seg",
            "status",
            "criado_em",
        ],
    ),
    "heartbeats": (
        """
        CREATE TABLE IF NOT EXISTS heartbeats (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ciclo_id TEXT UNIQUE NOT NULL,
            status TEXT NOT NULL,
            novos_clipes INTEGER DEFAULT 0,
            aprovados INTEGER DEFAULT 0,
            cortes_criados INTEGER DEFAULT 0,
            asks_pendentes INTEGER DEFAULT 0,
            custo_acumulado_usd REAL DEFAULT 0.0,
            mensagem TEXT DEFAULT '',
            executado_em TEXT NOT NULL
        )
        """,
        [
            "id",
            "ciclo_id",
            "status",
            "novos_clipes",
            "aprovados",
            "cortes_criados",
            "asks_pendentes",
            "custo_acumulado_usd",
            "mensagem",
            "executado_em",
        ],
    ),
    "asks_aprovacao": (
        """
        CREATE TABLE IF NOT EXISTS asks_aprovacao (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ask_uid TEXT UNIQUE NOT NULL,
            categoria TEXT NOT NULL,
            canal_id TEXT DEFAULT '',
            plataforma TEXT DEFAULT '',
            titulo TEXT NOT NULL,
            descricao TEXT DEFAULT '',
            custo_estimado_usd REAL DEFAULT 0.0,
            payload_json TEXT DEFAULT '{}',
            caminho_midia TEXT DEFAULT '',
            caminho_thumb TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'PENDENTE',
            criado_em TEXT NOT NULL,
            decidido_em TEXT DEFAULT '',
            decidido_por TEXT DEFAULT '',
            observacao TEXT DEFAULT ''
        )
        """,
        [
            "id",
            "ask_uid",
            "categoria",
            "canal_id",
            "plataforma",
            "titulo",
            "descricao",
            "custo_estimado_usd",
            "payload_json",
            "caminho_midia",
            "caminho_thumb",
            "status",
            "criado_em",
            "decidido_em",
            "decidido_por",
            "observacao",
        ],
    ),
}

INDICES_SQL: Sequence[str] = (
    "CREATE INDEX IF NOT EXISTS idx_clipes_file_hash ON clipes_analisados(file_hash)",
    "CREATE INDEX IF NOT EXISTS idx_clipes_drive_id ON clipes_analisados(drive_file_id)",
    "CREATE INDEX IF NOT EXISTS idx_clipes_status ON clipes_analisados(status_triagem)",
    "CREATE INDEX IF NOT EXISTS idx_cortes_clip_id ON cortes_gerados(clip_id)",
    "CREATE INDEX IF NOT EXISTS idx_cortes_canal ON cortes_gerados(canal_id)",
    "CREATE INDEX IF NOT EXISTS idx_asks_status ON asks_aprovacao(status)",
    "CREATE INDEX IF NOT EXISTS idx_asks_categoria ON asks_aprovacao(categoria)",
)


class StudioLoggerDB:
    """Gerencia o banco SQLite de auditoria e a exportação espelho em Excel."""

    def __init__(
        self,
        db_path: Optional[Path] = None,
        excel_path: Optional[Path] = None,
        auto_export: bool = True,
    ) -> None:
        raiz = resolver_raiz_projeto()
        self.db_path = Path(db_path) if db_path else raiz / "data" / "studio_logs.db"
        self.excel_path = (
            Path(excel_path) if excel_path else self.db_path.with_suffix(".xlsx")
        )
        self.auto_export = auto_export
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._inicializar_banco()

    @contextmanager
    def _conectar(self) -> Generator[sqlite3.Connection, None, None]:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _inicializar_banco(self) -> None:
        with self._conectar() as conn:
            cursor = conn.cursor()
            for ddl, _ in TABELAS_SCHEMA.values():
                cursor.execute(ddl)
            for idx_sql in INDICES_SQL:
                cursor.execute(idx_sql)

    def _maybe_export(self, exportar: Optional[bool] = None) -> None:
        deve_exportar = self.auto_export if exportar is None else exportar
        if deve_exportar:
            self.exportar_excel()

    # ------------------------------------------------------------------
    # Tabela: execucoes
    # ------------------------------------------------------------------
    def registrar_execucao(
        self,
        modulo: str,
        acao: str,
        status: str = "EM_ANDAMENTO",
        origem: str = "",
        destino: str = "",
        destinatario: str = "",
        detalhes: Optional[Dict[str, Any]] = None,
        erro: str = "",
        execucao_uid: Optional[str] = None,
        exportar: Optional[bool] = None,
    ) -> str:
        """Registra o início ou evento completo de uma execução e retorna `execucao_uid`."""
        uid = execucao_uid or f"exec_{uuid.uuid4().hex[:12]}"
        agora = agora_iso()
        finalizado_em = agora if status not in ("EM_ANDAMENTO", "INICIADO") else ""
        with self._conectar() as conn:
            conn.execute(
                """
                INSERT INTO execucoes (
                    execucao_uid, modulo, acao, status, origem, destino,
                    destinatario, detalhes_json, erro, iniciado_em, finalizado_em
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uid,
                    modulo,
                    acao,
                    status,
                    origem,
                    destino,
                    destinatario,
                    _serializar_json(detalhes),
                    erro,
                    agora,
                    finalizado_em,
                ),
            )
        self._maybe_export(exportar)
        return uid

    def finalizar_execucao(
        self,
        execucao_uid: str,
        status: str = "CONCLUIDO",
        detalhes: Optional[Dict[str, Any]] = None,
        erro: str = "",
        exportar: Optional[bool] = None,
    ) -> bool:
        """Atualiza status e timestamp final de uma execução previamente aberta."""
        with self._conectar() as conn:
            if detalhes is not None:
                cur = conn.execute(
                    """
                    UPDATE execucoes
                       SET status = ?, detalhes_json = ?, erro = ?, finalizado_em = ?
                     WHERE execucao_uid = ?
                    """,
                    (status, _serializar_json(detalhes), erro, agora_iso(), execucao_uid),
                )
            else:
                cur = conn.execute(
                    """
                    UPDATE execucoes
                       SET status = ?, erro = ?, finalizado_em = ?
                     WHERE execucao_uid = ?
                    """,
                    (status, erro, agora_iso(), execucao_uid),
                )
            atualizado = cur.rowcount > 0
        self._maybe_export(exportar)
        return atualizado

    # ------------------------------------------------------------------
    # Tabela: clipes_analisados
    # ------------------------------------------------------------------
    def clipe_ja_processado(
        self,
        file_hash: Optional[str] = None,
        drive_file_id: Optional[str] = None,
    ) -> bool:
        """Verifica se um clipe já foi analisado pelo hash SHA-256 ou ID do Google Drive."""
        clausulas: List[str] = []
        params: List[Any] = []
        if file_hash:
            clausulas.append("file_hash = ?")
            params.append(file_hash)
        if drive_file_id:
            clausulas.append("drive_file_id = ?")
            params.append(drive_file_id)
        if not clausulas:
            return False

        query = f"SELECT 1 FROM clipes_analisados WHERE {' OR '.join(clausulas)} LIMIT 1"
        with self._conectar() as conn:
            row = conn.execute(query, params).fetchone()
        return row is not None

    def registrar_clipe_analisado(
        self,
        dados: Dict[str, Any],
        exportar: Optional[bool] = None,
    ) -> str:
        """Insere ou atualiza um registro na tabela `clipes_analisados`."""
        clip_id = str(dados.get("clip_id") or f"clip_{uuid.uuid4().hex[:10]}")
        analisado_em = str(dados.get("analisado_em") or agora_iso())
        manifesto = dados.get("manifesto_json")
        if manifesto is None:
            manifesto = dados

        with self._conectar() as conn:
            conn.execute(
                """
                INSERT INTO clipes_analisados (
                    clip_id, file_hash, arquivo_nome, arquivo_caminho, drive_file_id,
                    duracao_seg, audio_rms_db, tem_audio_valido, status_triagem,
                    motivo_descarte, jogo, canal_id, score_zoeira, resumo_jogada,
                    manifesto_json, custo_estimado_usd, analisado_em
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(clip_id) DO UPDATE SET
                    file_hash = excluded.file_hash,
                    arquivo_nome = excluded.arquivo_nome,
                    arquivo_caminho = excluded.arquivo_caminho,
                    drive_file_id = excluded.drive_file_id,
                    duracao_seg = excluded.duracao_seg,
                    audio_rms_db = excluded.audio_rms_db,
                    tem_audio_valido = excluded.tem_audio_valido,
                    status_triagem = excluded.status_triagem,
                    motivo_descarte = excluded.motivo_descarte,
                    jogo = excluded.jogo,
                    canal_id = excluded.canal_id,
                    score_zoeira = excluded.score_zoeira,
                    resumo_jogada = excluded.resumo_jogada,
                    manifesto_json = excluded.manifesto_json,
                    custo_estimado_usd = excluded.custo_estimado_usd,
                    analisado_em = excluded.analisado_em
                """,
                (
                    clip_id,
                    str(dados.get("file_hash") or ""),
                    str(dados.get("arquivo_nome") or ""),
                    str(dados.get("arquivo_caminho") or ""),
                    str(dados.get("drive_file_id") or ""),
                    float(dados.get("duracao_seg") or 0.0),
                    dados.get("audio_rms_db"),
                    1 if dados.get("tem_audio_valido", True) else 0,
                    str(dados.get("status_triagem") or "DESCARTADO_SEM_QUERER"),
                    str(dados.get("motivo_descarte") or ""),
                    str(dados.get("jogo") or ""),
                    str(dados.get("canal_id") or ""),
                    int(dados.get("score_zoeira") or 0),
                    str(dados.get("resumo_jogada") or ""),
                    _serializar_json(manifesto),
                    float(dados.get("custo_estimado_usd") or 0.0),
                    analisado_em,
                ),
            )
        self._maybe_export(exportar)
        return clip_id

    def listar_clipes_analisados(
        self,
        status_triagem: Optional[str] = None,
        canal_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Lista clipes analisados com filtros opcionais."""
        clausulas: List[str] = []
        params: List[Any] = []
        if status_triagem:
            clausulas.append("status_triagem = ?")
            params.append(status_triagem)
        if canal_id:
            clausulas.append("canal_id = ?")
            params.append(canal_id)

        where = f"WHERE {' AND '.join(clausulas)}" if clausulas else ""
        query = f"SELECT * FROM clipes_analisados {where} ORDER BY id DESC"
        with self._conectar() as conn:
            rows = conn.execute(query, params).fetchall()
        resultado: List[Dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["tem_audio_valido"] = bool(item.get("tem_audio_valido"))
            item["manifesto"] = _deserializar_json(item.get("manifesto_json"), {})
            resultado.append(item)
        return resultado

    # ------------------------------------------------------------------
    # Tabela: cortes_gerados
    # ------------------------------------------------------------------
    def registrar_corte_gerado(
        self,
        dados: Dict[str, Any],
        exportar: Optional[bool] = None,
    ) -> int:
        """Registra um vídeo/corte ou compilado produzido pelo módulo de edição."""
        with self._conectar() as conn:
            cur = conn.execute(
                """
                INSERT INTO cortes_gerados (
                    clip_id, canal_id, plataforma, formato, tipo_video,
                    arquivo_video, arquivo_thumb, arquivo_metadata, titulo,
                    duracao_seg, status, criado_em
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(dados.get("clip_id") or ""),
                    str(dados.get("canal_id") or ""),
                    str(dados.get("plataforma") or ""),
                    str(dados.get("formato") or ""),
                    str(dados.get("tipo_video") or "individual"),
                    str(dados.get("arquivo_video") or ""),
                    str(dados.get("arquivo_thumb") or ""),
                    str(dados.get("arquivo_metadata") or ""),
                    str(dados.get("titulo") or ""),
                    float(dados.get("duracao_seg") or 0.0),
                    str(dados.get("status") or "PRONTO"),
                    str(dados.get("criado_em") or agora_iso()),
                ),
            )
            corte_id = int(cur.lastrowid)
        self._maybe_export(exportar)
        return corte_id

    def listar_cortes_gerados(
        self,
        canal_id: Optional[str] = None,
        clip_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Lista cortes gerados com filtros opcionais por canal ou clipe."""
        clausulas: List[str] = []
        params: List[Any] = []
        if canal_id:
            clausulas.append("canal_id = ?")
            params.append(canal_id)
        if clip_id:
            clausulas.append("clip_id = ?")
            params.append(clip_id)

        where = f"WHERE {' AND '.join(clausulas)}" if clausulas else ""
        query = f"SELECT * FROM cortes_gerados {where} ORDER BY id DESC"
        with self._conectar() as conn:
            rows = conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # Tabela: heartbeats
    # ------------------------------------------------------------------
    def registrar_heartbeat(
        self,
        dados: Dict[str, Any],
        exportar: Optional[bool] = None,
    ) -> str:
        """Registra um pulso de heartbeat do orquestrador autônomo."""
        ciclo_id = str(dados.get("ciclo_id") or f"hb_{uuid.uuid4().hex[:10]}")
        with self._conectar() as conn:
            conn.execute(
                """
                INSERT INTO heartbeats (
                    ciclo_id, status, novos_clipes, aprovados, cortes_criados,
                    asks_pendentes, custo_acumulado_usd, mensagem, executado_em
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ciclo_id,
                    str(dados.get("status") or "OK"),
                    int(dados.get("novos_clipes") or 0),
                    int(dados.get("aprovados") or 0),
                    int(dados.get("cortes_criados") or 0),
                    int(dados.get("asks_pendentes") or 0),
                    float(dados.get("custo_acumulado_usd") or 0.0),
                    str(dados.get("mensagem") or ""),
                    str(dados.get("executado_em") or agora_iso()),
                ),
            )
        self._maybe_export(exportar)
        return ciclo_id

    def listar_heartbeats(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Retorna os pulsos de heartbeat mais recentes."""
        with self._conectar() as conn:
            rows = conn.execute(
                "SELECT * FROM heartbeats ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # Tabela: asks_aprovacao
    # ------------------------------------------------------------------
    def criar_ask(
        self,
        dados: Dict[str, Any],
        exportar: Optional[bool] = None,
    ) -> str:
        """Cria um ASK de aprovação humana (status inicial `PENDENTE`)."""
        ask_uid = str(dados.get("ask_uid") or f"ask_{uuid.uuid4().hex[:10]}")
        with self._conectar() as conn:
            conn.execute(
                """
                INSERT INTO asks_aprovacao (
                    ask_uid, categoria, canal_id, plataforma, titulo, descricao,
                    custo_estimado_usd, payload_json, caminho_midia, caminho_thumb,
                    status, criado_em, decidido_em, decidido_por, observacao
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ask_uid,
                    str(dados.get("categoria") or "ACAO_CRITICA"),
                    str(dados.get("canal_id") or ""),
                    str(dados.get("plataforma") or ""),
                    str(dados.get("titulo") or "Aprovação necessária"),
                    str(dados.get("descricao") or ""),
                    float(dados.get("custo_estimado_usd") or 0.0),
                    _serializar_json(dados.get("payload") or dados.get("payload_json")),
                    str(dados.get("caminho_midia") or ""),
                    str(dados.get("caminho_thumb") or ""),
                    str(dados.get("status") or "PENDENTE"),
                    str(dados.get("criado_em") or agora_iso()),
                    str(dados.get("decidido_em") or ""),
                    str(dados.get("decidido_por") or ""),
                    str(dados.get("observacao") or ""),
                ),
            )
        self._maybe_export(exportar)
        return ask_uid

    def atualizar_status_ask(
        self,
        ask_uid: str,
        status: str,
        decidido_por: str = "usuario",
        observacao: str = "",
        exportar: Optional[bool] = None,
    ) -> bool:
        """Atualiza o status de um ASK (`APROVADO`, `REJEITADO`, `CANCELADO`, etc.)."""
        with self._conectar() as conn:
            cur = conn.execute(
                """
                UPDATE asks_aprovacao
                   SET status = ?, decidido_em = ?, decidido_por = ?, observacao = ?
                 WHERE ask_uid = ?
                """,
                (status, agora_iso(), decidido_por, observacao, ask_uid),
            )
            atualizado = cur.rowcount > 0
        self._maybe_export(exportar)
        return atualizado

    def obter_ask(self, ask_uid: str) -> Optional[Dict[str, Any]]:
        """Busca um ASK específico pelo `ask_uid`."""
        with self._conectar() as conn:
            row = conn.execute(
                "SELECT * FROM asks_aprovacao WHERE ask_uid = ?",
                (ask_uid,),
            ).fetchone()
        if not row:
            return None
        item = dict(row)
        item["payload"] = _deserializar_json(item.get("payload_json"), {})
        return item

    def listar_asks(
        self,
        status: Optional[str] = None,
        categoria: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Lista ASKs filtrados opcionalmente por status e/ou categoria."""
        clausulas: List[str] = []
        params: List[Any] = []
        if status:
            clausulas.append("status = ?")
            params.append(status)
        if categoria:
            clausulas.append("categoria = ?")
            params.append(categoria)

        where = f"WHERE {' AND '.join(clausulas)}" if clausulas else ""
        query = f"SELECT * FROM asks_aprovacao {where} ORDER BY id DESC"
        with self._conectar() as conn:
            rows = conn.execute(query, params).fetchall()
        resultado: List[Dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["payload"] = _deserializar_json(item.get("payload_json"), {})
            resultado.append(item)
        return resultado

    # ------------------------------------------------------------------
    # Métricas e Exportação Excel
    # ------------------------------------------------------------------
    def obter_custo_total_usd(self) -> float:
        """Soma o custo estimado de API registrado nos clipes analisados."""
        with self._conectar() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(custo_estimado_usd), 0.0) AS total FROM clipes_analisados"
            ).fetchone()
        return float(row["total"]) if row else 0.0

    def exportar_excel(self, excel_path: Optional[Path] = None) -> Path:
        """Exporta todas as tabelas do SQLite para um arquivo Excel (uma aba por tabela).

        O arquivo é sobrescrito a cada execução (imagem fiel do banco SQLite).
        """
        destino = Path(excel_path) if excel_path else self.excel_path
        destino.parent.mkdir(parents=True, exist_ok=True)
        # Escrita atômica via arquivo temporário para evitar corrupção se a UI estiver lendo
        temp_path = destino.with_name(f".{destino.stem}_tmp{destino.suffix}")

        with self._conectar() as conn:
            with pd.ExcelWriter(temp_path, engine="openpyxl") as writer:
                for nome_tabela, (_, colunas) in TABELAS_SCHEMA.items():
                    df = pd.read_sql_query(f"SELECT * FROM {nome_tabela}", conn)
                    if df.empty:
                        df = pd.DataFrame(columns=colunas)
                    df.to_excel(writer, sheet_name=nome_tabela[:31], index=False)

        temp_path.replace(destino)
        return destino
