"""API do site (Vercel). Rotas em /api/*. Acesso com senha única da mesa (variável LASTRO_SENHA).

Variáveis na Vercel: DATABASE_URL (a mesma do GitHub) e LASTRO_SENHA.
"""
import hashlib
import hmac
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import Depends, FastAPI, HTTPException, Request, Response  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from lastro.consulta import buscar, empresa, grupo  # noqa: E402
from lastro.db import conectar  # noqa: E402

app = FastAPI(title="Lastro", docs_url=None, redoc_url=None)
COOKIE, VALIDADE = "lastro", 30 * 24 * 3600


def _senha():
    s = os.environ.get("LASTRO_SENHA", "")
    if not s:
        raise HTTPException(503, "LASTRO_SENHA não configurada na Vercel")
    return s


def _assinar(ts: str) -> str:
    return hmac.new(_senha().encode(), ts.encode(), hashlib.sha256).hexdigest()


def autenticado(request: Request):
    c = request.cookies.get(COOKIE, "")
    ts, _, sig = c.partition(".")
    if not ts.isdigit() or not hmac.compare_digest(sig, _assinar(ts)) or time.time() - int(ts) > VALIDADE:
        raise HTTPException(401, "login necessário")


def db():
    con = conectar(ddl=False)
    try:
        yield con
    finally:
        con.close()


class Login(BaseModel):
    senha: str


@app.post("/api/login")
def login(dados: Login, response: Response):
    if not hmac.compare_digest(dados.senha.encode(), _senha().encode()):
        time.sleep(1)
        raise HTTPException(401, "senha incorreta")
    ts = str(int(time.time()))
    response.set_cookie(COOKIE, f"{ts}.{_assinar(ts)}", max_age=VALIDADE, httponly=True, secure=True, samesite="lax")
    return {"ok": True}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE)
    return {"ok": True}


@app.get("/api/saude")
def saude():
    """Sem login: só diz se a base responde (sem dados)."""
    try:
        con = conectar(ddl=False)
        r = con.execute("SELECT (SELECT COUNT(*) FROM ofertas) AS ofertas, (SELECT COUNT(DISTINCT grupo) FROM entidades) AS grupos").fetchone()
        con.close()
        return {"ok": True, "senha_configurada": bool(os.environ.get("LASTRO_SENHA")), **dict(r)}
    except Exception as e:
        return {"ok": False, "erro": type(e).__name__, "senha_configurada": bool(os.environ.get("LASTRO_SENHA"))}


@app.get("/api/eu", dependencies=[Depends(autenticado)])
def eu():
    return {"ok": True}


@app.get("/api/buscar", dependencies=[Depends(autenticado)])
def api_buscar(q: str, con=Depends(db)):
    return buscar(con, q)


@app.get("/api/grupo/{nome}", dependencies=[Depends(autenticado)])
def api_grupo(nome: str, con=Depends(db)):
    return grupo(con, nome)


@app.get("/api/empresa", dependencies=[Depends(autenticado)])
def api_empresa(q: str, con=Depends(db)):
    return empresa(con, q)


@app.get("/api/destaques", dependencies=[Depends(autenticado)])
def destaques(con=Depends(db)):
    """Grupos com mais volume emitido nos últimos 24 meses (tela inicial)."""
    rows = con.execute("""
        SELECT e.grupo, COUNT(*) AS ofertas, SUM(o.volume) AS volume, MAX(o.data) AS ultima
        FROM ofertas o JOIN entidades e
          ON e.nome_n = CASE WHEN o.tipo IN ('CRI','CRA','OUTROS TITULOS DE SECURITIZACA') THEN o.devedor_n ELSE o.emissor_n END
        WHERE o.tipo IN ('DEB','NC','NOTAS PROMISSORIAS','CRI','CRA','OUTROS TITULOS DE SECURITIZACA')
          AND o.data >= ?
        GROUP BY e.grupo ORDER BY SUM(o.volume) DESC LIMIT 18""",
        (time.strftime("%Y-%m-%d", time.localtime(time.time() - 730 * 86400)),))
    return [dict(r) for r in rows]
