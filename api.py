"""API local para o site.  uvicorn api:app --reload   →  http://127.0.0.1:8000/docs"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from lastro.consulta import buscar, empresa, grupo
from lastro.db import conectar

app = FastAPI(title="Lastro — crédito privado")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET"], allow_headers=["*"])


@app.get("/buscar")
def api_buscar(q: str):
    return buscar(conectar(), q)


@app.get("/empresa")
def api_empresa(q: str):
    return empresa(conectar(), q)


@app.get("/grupo/{nome}")
def api_grupo(nome: str):
    return grupo(conectar(), nome)


@app.get("/papel/{codigo}")
def api_papel(codigo: str):
    con = conectar()
    m = con.execute("SELECT * FROM mapa_risco WHERE codigo_if=?", (codigo.upper(),)).fetchone()
    neg = [dict(r) for r in con.execute("SELECT * FROM negocios WHERE codigo_if=? ORDER BY data DESC, hora DESC LIMIT 50", (codigo.upper(),))]
    return dict(codigo_if=codigo.upper(), risco=dict(m) if m else None, negocios=neg)
