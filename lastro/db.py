"""Base de dados: Postgres (Supabase) se DATABASE_URL estiver definida; senão SQLite local.

O resto do código escreve SQL com '?' e usa upsert(); este módulo traduz para cada banco.
"""
import os
import sqlite3
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "dados" / "lastro.db"

PK = {"receita_est": "cnpj", "receita_emp": "raiz", "entidades": "nome_n", "cnpj_info": "cnpj", "meta": "chave", "grupo_perfil": "grupo", "ofertas": "id", "negocios": "id_negocio", "mapa_risco": "codigo_if", "empresas": "cnpj", "precos_anbima": "codigo_if, data"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS ofertas (
  id TEXT PRIMARY KEY, arquivo TEXT, tipo TEXT,
  cnpj_emissor TEXT, emissor TEXT, emissor_n TEXT,
  serie TEXT, data TEXT, volume DOUBLE PRECISION,
  devedor TEXT, cnpj_devedor TEXT, status TEXT
);

CREATE INDEX IF NOT EXISTS ix_of_cnpj ON ofertas(cnpj_emissor);
CREATE INDEX IF NOT EXISTS ix_of_nome ON ofertas(emissor_n);
CREATE TABLE IF NOT EXISTS negocios (
  id_negocio TEXT PRIMARY KEY,
  tipo TEXT, emissor TEXT, emissor_n TEXT, codigo_if TEXT, isin TEXT,
  quantidade DOUBLE PRECISION, pu DOUBLE PRECISION, volume DOUBLE PRECISION, taxa DOUBLE PRECISION,
  origem TEXT, hora TEXT, data TEXT, liquidacao TEXT, situacao TEXT
);
CREATE INDEX IF NOT EXISTS ix_neg_cod ON negocios(codigo_if, data);
CREATE INDEX IF NOT EXISTS ix_neg_emi ON negocios(emissor_n);
CREATE TABLE IF NOT EXISTS mapa_risco (
  codigo_if TEXT PRIMARY KEY, tipo TEXT, veiculo TEXT,
  devedor TEXT, devedor_n TEXT, cnpj_devedor TEXT,
  grupo TEXT, lastro TEXT, fonte TEXT
);
CREATE TABLE IF NOT EXISTS empresas (
  cnpj TEXT PRIMARY KEY, nome TEXT, nome_n TEXT, setor TEXT,
  resumo TEXT, segmentos TEXT, concorrentes TEXT
);
CREATE TABLE IF NOT EXISTS entidades (       -- razão social -> grupo econômico
  nome_n TEXT PRIMARY KEY, nome TEXT, cnpj TEXT, grupo TEXT, origem TEXT,
  papeis TEXT, n DOUBLE PRECISION, vol DOUBLE PRECISION
);
CREATE INDEX IF NOT EXISTS ix_ent_grupo ON entidades(grupo);
CREATE TABLE IF NOT EXISTS cnpj_info (       -- Receita Federal (dados abertos CNPJ)
  cnpj TEXT PRIMARY KEY, razao_social TEXT, nome_fantasia TEXT, situacao TEXT, abertura TEXT,
  cnae TEXT, cnae_desc TEXT, uf TEXT, municipio TEXT, porte TEXT, capital_social DOUBLE PRECISION, mes_ref TEXT
);
CREATE INDEX IF NOT EXISTS ix_cnpj_cnae ON cnpj_info(cnae);
CREATE TABLE IF NOT EXISTS receita_est (cnpj TEXT PRIMARY KEY, mes TEXT, nome_fantasia TEXT, situacao TEXT,
  abertura TEXT, cnae TEXT, uf TEXT, municipio_cod TEXT);
CREATE TABLE IF NOT EXISTS receita_emp (raiz TEXT PRIMARY KEY, mes TEXT, razao_social TEXT, porte TEXT, capital_social DOUBLE PRECISION);
CREATE TABLE IF NOT EXISTS meta (chave TEXT PRIMARY KEY, valor TEXT);
CREATE TABLE IF NOT EXISTS grupo_perfil (     -- setor, sede e resumo por grupo
  grupo TEXT PRIMARY KEY, cnpj_ref TEXT, cnae TEXT, cnae_desc TEXT, uf TEXT, municipio TEXT, abertura TEXT,
  porte TEXT, capital_social DOUBLE PRECISION, resumo TEXT, resumo_titulo TEXT, resumo_url TEXT, resumo_data TEXT
);
CREATE INDEX IF NOT EXISTS ix_gp_cnae ON grupo_perfil(cnae);
CREATE TABLE IF NOT EXISTS precos_anbima (
  codigo_if TEXT, data TEXT, taxa_indicativa DOUBLE PRECISION, pu DOUBLE PRECISION,
  duration DOUBLE PRECISION, fonte TEXT, PRIMARY KEY (codigo_if, data)
);
"""


NOVAS_COLS = {"ofertas": ["emissao TEXT", "vencimento TEXT", "indexador TEXT", "juros TEXT", "especie TEXT",
                          "garantias TEXT", "lastro TEXT", "incentivada TEXT", "lider TEXT", "devedor_texto TEXT",
                          "devedor_n TEXT", "devedor_tipo TEXT"]}


def _migrar(con):
    for tab, cols in NOVAS_COLS.items():
        for c in cols:
            try:
                con.execute(f"ALTER TABLE {tab} ADD COLUMN {'IF NOT EXISTS ' if con.pg else ''}{c}")
                con.commit()
            except Exception:  # SQLite: coluna já existe
                if con.pg:
                    con.raw.rollback()
    con.execute("CREATE INDEX IF NOT EXISTS ix_of_dev ON ofertas(devedor_n)")
    con.execute("CREATE INDEX IF NOT EXISTS ix_of_cdev ON ofertas(cnpj_devedor)")
    con.commit()


class Con:
    """Embrulho fino: mesma interface (execute/executemany/commit) para SQLite e Postgres."""

    def __init__(self, raw, pg):
        self.raw, self.pg = raw, pg

    def _sql(self, sql):
        return sql.replace("%", "%%").replace("?", "%s") if self.pg else sql

    def execute(self, sql, params=()):
        if self.pg:
            cur = self.raw.cursor()
            cur.execute(self._sql(sql), params)
            return cur
        return self.raw.execute(sql, params)

    def executemany(self, sql, rows):
        rows = list(rows)
        if not rows:
            return
        if self.pg:
            with self.raw.cursor() as cur:
                cur.executemany(self._sql(sql), rows)
        else:
            self.raw.executemany(sql, rows)

    def commit(self):
        self.raw.commit()

    def close(self):
        self.raw.close()


def conectar(caminho=None, url=None, ddl=True):
    url = url if url is not None else (None if caminho else os.environ.get("DATABASE_URL"))
    if url:
        import psycopg
        from psycopg.rows import dict_row
        con = Con(psycopg.connect(url, row_factory=dict_row, prepare_threshold=None, connect_timeout=10), pg=True)
        if not ddl:
            return con
        for stmt in filter(str.strip, SCHEMA.split(";")):
            con.execute(stmt)
        con.commit()
        _migrar(con)
        return con
    caminho = caminho or DB
    Path(caminho).parent.mkdir(parents=True, exist_ok=True)
    raw = sqlite3.connect(caminho)
    raw.row_factory = sqlite3.Row
    raw.executescript(SCHEMA)
    con = Con(raw, pg=False)
    _migrar(con)
    return con


def upsert(con, tabela, cols, linhas):
    pk = PK[tabela]
    ph = ",".join("?" * len(cols))
    if con.pg:
        keys = {k.strip() for k in pk.split(",")}
        upd = ",".join(f"{c}=EXCLUDED.{c}" for c in cols if c not in keys) or None
        sql = f"INSERT INTO {tabela} ({','.join(cols)}) VALUES ({ph}) ON CONFLICT ({pk}) " + (f"DO UPDATE SET {upd}" if upd else "DO NOTHING")
    else:
        sql = f"INSERT OR REPLACE INTO {tabela} ({','.join(cols)}) VALUES ({ph})"
    con.executemany(sql, linhas)
    con.commit()
