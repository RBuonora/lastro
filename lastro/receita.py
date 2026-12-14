"""Coletor Receita Federal — Dados Abertos do CNPJ (licença CC-BY, atualização mensal).

Fonte oficial (link do dados.gov.br): https://arquivos.receitafederal.gov.br/index.php/s/YggdBLfdninEJX9
Baixa, por WebDAV público, a pasta do mês mais recente e guarda em `cnpj_info` só os CNPJs
que aparecem na nossa base (emissores e devedores): CNAE principal, sede, abertura, porte, capital.
Não guarda sócios nem endereço.

    python -m lastro.receita            # roda se houver mês novo
    python -m lastro.receita --forcar
"""
import argparse
import csv
import io
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

import requests

from .db import conectar, upsert
from .util import so_digitos

TOKEN = "YggdBLfdninEJX9"
WEBDAV = "https://arquivos.receitafederal.gov.br/public.php/webdav/"
UA = {"User-Agent": "BuonoraCP/1.0 (uso interno; github.com/RBuonora)"}
PORTE = {"00": "Não informado", "01": "Microempresa", "03": "Empresa de pequeno porte", "05": "Demais"}
SITUACAO = {"01": "Nula", "02": "Ativa", "03": "Suspensa", "04": "Inapta", "08": "Baixada"}


def _sess():
    s = requests.Session()
    s.auth = (TOKEN, "")
    s.headers.update(UA)
    return s


def listar(s, pasta=""):
    r = s.request("PROPFIND", WEBDAV + pasta, headers={"Depth": "1"}, timeout=60)
    r.raise_for_status()
    nomes = re.findall(r"<d:href>([^<]+)</d:href>", r.text)
    return [n.rstrip("/").split("/")[-1] for n in nomes][1:]


def mes_mais_recente(s):
    meses = sorted(m for m in listar(s) if re.fullmatch(r"\d{4}-\d{2}", m))
    if not meses:
        raise RuntimeError("Nenhuma pasta AAAA-MM no compartilhamento da Receita")
    return meses[-1]


def baixar(s, caminho, destino):
    with s.get(WEBDAV + caminho, stream=True, timeout=600) as r:
        r.raise_for_status()
        with open(destino, "wb") as f:
            shutil.copyfileobj(r.raw, f, length=1 << 20)
    return destino


def _linhas(zip_path):
    with zipfile.ZipFile(zip_path) as z:
        for nome in z.namelist():
            with z.open(nome) as fh:
                yield from io.TextIOWrapper(fh, encoding="latin-1", newline="")


def tabela_codigos(zip_path):
    """Cnaes.zip / Municipios.zip -> {codigo: descricao}"""
    return {r[0]: r[1] for r in csv.reader(_linhas(zip_path), delimiter=";") if len(r) >= 2}


def filtrar_estabelecimentos(zip_path, alvo):
    """alvo: set de CNPJs (14 dígitos). Rápido: só faz parse da linha se a raiz bater."""
    raizes = {c[:8] for c in alvo}
    for ln in _linhas(zip_path):
        if ln[1:9] not in raizes:
            continue
        r = next(csv.reader([ln], delimiter=";"))
        cnpj = r[0] + r[1] + r[2]
        if cnpj in alvo:
            yield dict(cnpj=cnpj, nome_fantasia=r[4] or None, situacao=SITUACAO.get(r[5], r[5]),
                       abertura=(f"{r[10][:4]}-{r[10][4:6]}-{r[10][6:8]}" if len(r[10]) == 8 else None),
                       cnae=r[11] or None, uf=r[19] or None, municipio_cod=r[20] or None)


def filtrar_empresas(zip_path, raizes):
    for ln in _linhas(zip_path):
        if ln[1:9] not in raizes:
            continue
        r = next(csv.reader([ln], delimiter=";"))
        cap = r[4].replace(".", "").replace(",", ".") if len(r) > 4 else ""
        yield r[0], dict(razao_social=r[1], porte=PORTE.get(r[5], r[5]) if len(r) > 5 else None,
                         capital_social=float(cap) if re.fullmatch(r"\d+(\.\d+)?", cap) else None)


def cnpjs_alvo(con):
    q = """SELECT DISTINCT cnpj FROM entidades WHERE cnpj IS NOT NULL
           UNION SELECT DISTINCT cnpj_emissor FROM ofertas WHERE cnpj_emissor IS NOT NULL AND tipo IN ('DEB','NC','NOTAS PROMISSORIAS')
           UNION SELECT DISTINCT cnpj_devedor FROM ofertas WHERE cnpj_devedor IS NOT NULL"""
    return {so_digitos(r["cnpj"]).zfill(14) for r in con.execute(q) if r["cnpj"] and len(so_digitos(r["cnpj"])) >= 12}


def rodar(con=None, forcar=False, fonte=None):
    """fonte: pasta local com os zips (testes). Sem fonte: baixa da Receita."""
    con = con or conectar()
    s = None if fonte else _sess()
    mes = Path(fonte).name if fonte else mes_mais_recente(s)
    feito = con.execute("SELECT valor FROM meta WHERE chave='receita_mes'").fetchone()
    feito = feito["valor"] if feito else None
    if feito == mes and not forcar:
        print(f"Receita: {mes} já carregado")
        return 0
    alvo = cnpjs_alvo(con)
    print(f"Receita {mes}: procurando {len(alvo)} CNPJs")
    tmp = Path(tempfile.mkdtemp())
    pegar = (lambda n: Path(fonte) / n) if fonte else (lambda n: baixar(s, f"{mes}/{n}", tmp / n))
    arquivos = [n for n in (listar(s, mes) if s else [p.name for p in Path(fonte).iterdir()])]
    cnaes = tabela_codigos(pegar("Cnaes.zip"))
    munis = tabela_codigos(pegar("Municipios.zip"))
    achados = {}
    for n in sorted(a for a in arquivos if a.startswith("Estabelecimentos") and a.endswith(".zip")):
        p = pegar(n)
        for d in filtrar_estabelecimentos(p, alvo):
            achados[d["cnpj"]] = d
        if not fonte:
            p.unlink()
        print(f"  {n}: {len(achados)} achados até agora", flush=True)
    raizes = {c[:8] for c in achados}
    emp = {}
    for n in sorted(a for a in arquivos if a.startswith("Empresas") and a.endswith(".zip")):
        p = pegar(n)
        emp.update(dict(filtrar_empresas(p, raizes)))
        if not fonte:
            p.unlink()
    linhas = []
    for c, d in achados.items():
        e = emp.get(c[:8], {})
        linhas.append((c, e.get("razao_social"), d["nome_fantasia"], d["situacao"], d["abertura"], d["cnae"],
                       cnaes.get(d["cnae"] or "", None), d["uf"], munis.get(d["municipio_cod"] or "", None),
                       e.get("porte"), e.get("capital_social"), mes))
    cols = ["cnpj", "razao_social", "nome_fantasia", "situacao", "abertura", "cnae", "cnae_desc", "uf", "municipio",
            "porte", "capital_social", "mes_ref"]
    upsert(con, "cnpj_info", cols, linhas)
    upsert(con, "meta", ["chave", "valor"], [("receita_mes", mes)])
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"Receita {mes}: {len(linhas)} de {len(alvo)} CNPJs gravados")
    return len(linhas)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--forcar", action="store_true")
    ap.add_argument("--fonte", help="pasta local com os zips (teste)")
    a = ap.parse_args()
    sys.exit(0 if rodar(forcar=a.forcar, fonte=a.fonte) is not None else 1)
