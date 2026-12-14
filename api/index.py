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

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response  # noqa: E402
from fastapi.responses import HTMLResponse, JSONResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from lastro.consulta import buscar, empresa, grupo  # noqa: E402
from lastro.db import conectar  # noqa: E402

app = FastAPI(title="Buonora CP", docs_url=None, redoc_url=None)
r = APIRouter()
COOKIE, VALIDADE = "buonoracp", 30 * 24 * 3600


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


@r.post("/login")
def login(dados: Login, response: Response):
    if not hmac.compare_digest(dados.senha.encode(), _senha().encode()):
        time.sleep(1)
        raise HTTPException(401, "senha incorreta")
    ts = str(int(time.time()))
    response.set_cookie(COOKIE, f"{ts}.{_assinar(ts)}", max_age=VALIDADE, httponly=True, secure=True, samesite="lax")
    return {"ok": True}


@r.post("/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE)
    return {"ok": True}


@r.get("/saude")
def saude():
    """Sem login: só diz se a base responde (sem dados)."""
    try:
        con = conectar(ddl=False)
        r = con.execute("SELECT (SELECT COUNT(*) FROM ofertas) AS ofertas, (SELECT COUNT(DISTINCT grupo) FROM entidades) AS grupos").fetchone()
        con.close()
        return {"ok": True, "senha_configurada": bool(os.environ.get("LASTRO_SENHA")), **dict(r)}
    except Exception as e:
        return {"ok": False, "erro": type(e).__name__, "senha_configurada": bool(os.environ.get("LASTRO_SENHA"))}


@r.get("/eu", dependencies=[Depends(autenticado)])
def eu():
    return {"ok": True}


@r.get("/buscar", dependencies=[Depends(autenticado)])
def api_buscar(q: str, con=Depends(db)):
    return buscar(con, q)


@r.get("/grupo/{nome}", dependencies=[Depends(autenticado)])
def api_grupo(nome: str, con=Depends(db)):
    return grupo(con, nome)


@r.get("/empresa", dependencies=[Depends(autenticado)])
def api_empresa(q: str, con=Depends(db)):
    return empresa(con, q)


@r.get("/destaques", dependencies=[Depends(autenticado)])
def destaques(con=Depends(db)):
    """Grupos com mais volume emitido nos últimos 24 meses (tela inicial)."""
    rows = con.execute("""
        SELECT e.grupo, COUNT(*) AS ofertas, SUM(o.volume) AS volume, MAX(o.data) AS ultima
        FROM ofertas o JOIN entidades e
          ON e.nome_n = CASE WHEN o.tipo IN ('CRI','CRA','OUTROS TITULOS DE SECURITIZACA') THEN o.devedor_n ELSE o.emissor_n END
        WHERE o.tipo IN ('DEB','NC','NOTAS PROMISSORIAS','CRI','CRA','OUTROS TITULOS DE SECURITIZACA')
          AND o.data >= ?
          AND UPPER(COALESCE(o.status,'')) NOT IN ('REGISTRO CADUCADO','OFERTA REVOGADA','REQUERIMENTO EXPIRADO')
        GROUP BY e.grupo ORDER BY SUM(o.volume) DESC LIMIT 18""",
        (time.strftime("%Y-%m-%d", time.localtime(time.time() - 730 * 86400)),))
    return [dict(r) for r in rows]


PAGINA = Path(__file__).resolve().parent.parent / "index.html"


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def pagina():
    return HTMLResponse(PAGINA.read_text(encoding="utf-8"), headers={"Cache-Control": "no-cache", "X-Robots-Tag": "noindex"})


# A Vercel entrega tudo como /api/index; o caminho original vem em ?__rota= (vercel.json).
from urllib.parse import parse_qsl, urlencode  # noqa: E402


class RotaVercel:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].rstrip("/") == "/api/index":
            qs = parse_qsl(scope.get("query_string", b"").decode(), keep_blank_values=True)
            rota = next((v for k, v in qs if k == "__rota"), None)
            if rota is not None:
                scope = dict(scope, path="/api/" + rota.lstrip("/"), raw_path=("/api/" + rota.lstrip("/")).encode(),
                             query_string=urlencode([(k, v) for k, v in qs if k != "__rota"]).encode())
        await self.app(scope, receive, send)


app.add_middleware(RotaVercel)
app.include_router(r, prefix="/api")
app.include_router(r)


@app.exception_handler(Exception)
async def erro_interno(request: Request, exc: Exception):
    """Para quem está logado, mostra o tipo do erro e onde ocorreu (ferramenta interna); para os demais, nada."""
    import traceback
    print("ERRO", request.url.path, repr(exc))
    traceback.print_exc()
    corpo = {"detail": "erro interno"}
    try:
        autenticado(request)
        tb = traceback.extract_tb(exc.__traceback__)
        raiz = str(Path(__file__).resolve().parent.parent)
        nossos = [f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in tb if f.filename.startswith(raiz)]
        corpo.update(tipo=type(exc).__name__, msg=str(exc)[:300], onde=nossos[-3:])
    except Exception:
        pass
    return JSONResponse(corpo, status_code=500)


@app.exception_handler(404)
async def nao_achou(request: Request, exc):
    return JSONResponse({"detail": "Not Found", "path": request.url.path}, status_code=404)
