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


def baixar(s, caminho, destino, tentativas=40):
    """Download com retomada (HTTP Range): o servidor da Receita derruba conexões longas."""
    import time
    total, feito = None, 0
    destino = Path(destino)
    for t in range(tentativas):
        try:
            h = {"Range": f"bytes={feito}-"} if feito else {}
            with s.get(WEBDAV + caminho, stream=True, timeout=(30, 300), headers=h) as r:
                if r.status_code == 416:
                    break
                r.raise_for_status()
                if total is None:
                    cr = r.headers.get("Content-Range", "")
                    total = int(cr.split("/")[-1]) if "/" in cr else int(r.headers.get("Content-Length", 0)) + feito
                if feito and r.status_code == 200:   # servidor ignorou o Range: recomeça
                    feito = 0
                with open(destino, "ab" if feito else "wb") as f:
                    for bloco in r.iter_content(1 << 20):
                        f.write(bloco)
                        feito += len(bloco)
            if total and feito >= total:
                break
        except (requests.RequestException, OSError) as e:
            print(f"  {caminho}: conexão caiu em {feito/1e6:,.0f} MB ({type(e).__name__}); retomando", flush=True)
            time.sleep(min(60, 5 * (t + 1)))
    if total and feito < total:
        raise RuntimeError(f"{caminho}: incompleto ({feito} de {total} bytes)")
    print(f"  {caminho}: {feito/1e6:,.0f} MB baixados", flush=True)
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


# ---------- modo paralelo (GitHub Actions: um job por arquivo) ----------
def planejar(forcar=False):
    """Imprime JSON {mes, arquivos} para a matriz; lista vazia se o mês já foi carregado."""
    import json
    con, s = conectar(), _sess()   # único passo que aplica migrações (rápido, sem download aberto)
    mes = mes_mais_recente(s)
    feito = con.execute("SELECT valor FROM meta WHERE chave='receita_mes'").fetchone()
    arqs = [] if (feito and feito["valor"] == mes and not forcar) else sorted(
        a for a in listar(s, mes) if re.match(r"(Estabelecimentos|Empresas)\d+\.zip$", a))
    print(json.dumps({"mes": mes, "arquivos": arqs}))


def processar_parte(mes, arquivo):
    s = _sess()
    con = conectar(ddl=False)
    chave = f"receita_parte:{mes}:{arquivo}"
    if con.execute("SELECT 1 FROM meta WHERE chave = ?", (chave,)).fetchone():
        print(f"{arquivo}: já processado em {mes}")
        con.close()
        return
    alvo = cnpjs_alvo(con)
    con.commit()
    con.close()                      # não segura conexão/transação durante o download (que é longo)
    tmp = Path(tempfile.mkdtemp())
    p = baixar(s, f"{mes}/{arquivo}", tmp / arquivo)
    if arquivo.startswith("Estabelecimentos"):
        rows = [(d["cnpj"], mes, d["nome_fantasia"], d["situacao"], d["abertura"], d["cnae"], d["uf"], d["municipio_cod"])
                for d in filtrar_estabelecimentos(p, alvo)]
        con = conectar(ddl=False)
        upsert(con, "receita_est", ["cnpj", "mes", "nome_fantasia", "situacao", "abertura", "cnae", "uf", "municipio_cod"], rows)
    else:
        rows = [(r, mes, e["razao_social"], e["porte"], e["capital_social"]) for r, e in filtrar_empresas(p, {c[:8] for c in alvo})]
        con = conectar(ddl=False)
        upsert(con, "receita_emp", ["raiz", "mes", "razao_social", "porte", "capital_social"], rows)
    upsert(con, "meta", ["chave", "valor"], [(chave, "ok")])
    con.close()
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"{arquivo}: {len(rows)} registros nossos")


def consolidar(mes):
    s = _sess()
    tmp = Path(tempfile.mkdtemp())
    cnaes = tabela_codigos(baixar(s, f"{mes}/Cnaes.zip", tmp / "Cnaes.zip"))
    munis = tabela_codigos(baixar(s, f"{mes}/Municipios.zip", tmp / "Municipios.zip"))
    con = conectar(ddl=False)
    emp = {r["raiz"]: dict(r) for r in con.execute("SELECT * FROM receita_emp WHERE mes=?", (mes,))}
    linhas = []
    for d in con.execute("SELECT * FROM receita_est WHERE mes=?", (mes,)):
        d, e = dict(d), emp.get(d["cnpj"][:8], {})
        linhas.append((d["cnpj"], e.get("razao_social"), d["nome_fantasia"], d["situacao"], d["abertura"], d["cnae"],
                       cnaes.get(d["cnae"] or ""), d["uf"], munis.get(d["municipio_cod"] or ""), e.get("porte"),
                       e.get("capital_social"), mes))
    upsert(con, "cnpj_info", ["cnpj", "razao_social", "nome_fantasia", "situacao", "abertura", "cnae", "cnae_desc", "uf",
                              "municipio", "porte", "capital_social", "mes_ref"], linhas)
    upsert(con, "meta", ["chave", "valor"], [("receita_mes", mes)])
    con.execute("DELETE FROM receita_est WHERE mes <> ?", (mes,))
    con.execute("DELETE FROM receita_emp WHERE mes <> ?", (mes,))
    con.execute("DELETE FROM meta WHERE chave LIKE 'receita_parte:%' AND chave NOT LIKE ?", (f"receita_parte:{mes}:%",))
    con.commit()
    print(f"Receita {mes}: {len(linhas)} CNPJs consolidados em cnpj_info")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--forcar", action="store_true")
    ap.add_argument("--fonte", help="pasta local com os zips (teste)")
    ap.add_argument("--planejar", action="store_true")
    ap.add_argument("--parte", nargs=2, metavar=("MES", "ARQUIVO"))
    ap.add_argument("--consolidar", metavar="MES")
    a = ap.parse_args()
    if a.planejar:
        planejar(a.forcar)
    elif a.parte:
        processar_parte(*a.parte)
    elif a.consolidar:
        consolidar(a.consolidar)
    else:
        sys.exit(0 if rodar(forcar=a.forcar, fonte=a.fonte) is not None else 1)
