"""Perfil de cada grupo: setor (CNAE), sede, abertura, porte e resumo (Wikipédia), + concorrentes.

- Setor: CNAE principal da razão social de maior volume do grupo que tenha cadastro na Receita.
  Holdings (CNAE 6461/6462/6463) só são usadas se o grupo não tiver outra empresa operacional.
- Resumo: verbete da Wikipédia em português (CC BY-SA), só quando o verbete é de fato da empresa.
  Ajuste manual em resumos.csv (grupo;titulo_wikipedia ou "-" para não mostrar).
- Concorrentes: grupos com a mesma subclasse CNAE; completa com a mesma classe e depois o mesmo grupo CNAE.
  Ajuste manual em concorrentes.csv (grupo;concorrente ou -concorrente para tirar).

    python -m lastro.perfis
"""
import io
import re
import time
from datetime import date
from pathlib import Path

from .db import conectar, upsert
from .util import ler_texto, norm_nome, sniff_sep

RAIZ = Path(__file__).resolve().parent.parent
HOLDING = ("6461", "6462", "6463")
UA = {"User-Agent": "BuonoraCP/1.0 (ferramenta interna de credito; github.com/RBuonora)"}
WIKI_API = "https://pt.wikipedia.org/w/api.php"
WIKI_SUM = "https://pt.wikipedia.org/api/rest_v1/page/summary/"
PALAVRAS_EMPRESA = re.compile(r"\b(empresa|companhia|grupo|holding|concession[aá]ria|banco|incorporadora|construtora|fabricante|"
                              r"rede|operadora|multinacional|varejista|distribuidora|produtora|cooperativa|s\.a\.|"
                              r"transmissora|geradora|frigor[ií]fico|locadora|seguradora|operador|conglomerado|ind[uú]stria)\b", re.I)


def _csv(nome):
    p = RAIZ / nome
    if not p.exists():
        return []
    txt = ler_texto(p.read_bytes())
    sep = sniff_sep(txt)
    linhas = [l.split(sep) for l in txt.splitlines()[1:] if l.strip()]
    return [[c.strip() for c in l] for l in linhas if len(l) >= 2]


def calcular_setores(con):
    rows = [dict(r) for r in con.execute("""
        SELECT e.grupo, e.vol, i.* FROM entidades e JOIN cnpj_info i ON i.cnpj = e.cnpj
        WHERE e.cnpj IS NOT NULL ORDER BY e.grupo, e.vol DESC""")]
    por_grupo = {}
    for r in rows:
        por_grupo.setdefault(r["grupo"], []).append(r)
    antigos = {r["grupo"]: dict(r) for r in con.execute("SELECT grupo, resumo, resumo_titulo, resumo_url, resumo_data FROM grupo_perfil")}
    linhas = []
    for g, ents in por_grupo.items():
        oper = [e for e in ents if not (e["cnae"] or "").startswith(HOLDING)]
        ref = (oper or ents)[0]
        abert = min((e["abertura"] for e in ents if e["abertura"]), default=None)
        a = antigos.get(g, {})
        linhas.append((g, ref["cnpj"], ref["cnae"], ref["cnae_desc"], ref["uf"], ref["municipio"], abert, ref["porte"],
                       ref["capital_social"], a.get("resumo"), a.get("resumo_titulo"), a.get("resumo_url"), a.get("resumo_data")))
    cols = ["grupo", "cnpj_ref", "cnae", "cnae_desc", "uf", "municipio", "abertura", "porte", "capital_social",
            "resumo", "resumo_titulo", "resumo_url", "resumo_data"]
    upsert(con, "grupo_perfil", cols, linhas)
    return len(linhas)


# ---------- Wikipédia ----------
def _get(url, **params):
    import requests  # só o job usa; a API do site (Vercel) não precisa
    for tentativa in range(3):
        r = requests.get(url, params=params or None, headers=UA, timeout=20)
        if r.status_code == 429:
            time.sleep(5 * (tentativa + 1))
            continue
        return r
    return r


def verbete(titulo):
    from urllib.parse import quote
    r = _get(WIKI_SUM + quote(titulo.replace(" ", "_"), safe=""))
    if r.status_code != 200:
        return None
    j = r.json()
    if j.get("type") != "standard" or not j.get("extract"):
        return None
    return dict(titulo=j.get("title"), resumo=j["extract"], url=j.get("content_urls", {}).get("desktop", {}).get("page"))


DEFINE_EMPRESA = re.compile(
    r"\b(é|foi|era|são)\s+(uma?|o|a|os|as)\s+(\S+\s+){0,2}?(empresa|companhia|banco|holding|rede|concession[aá]ria|"
    r"operadora|incorporadora|construtora|fabricante|distribuidora|cooperativa|seguradora|varejista|organiza[cç][aã]o|"
    r"conglomerado|multinacional|trading|locadora|frigor[ií]fico|ind[uú]stria|grupo|sociedade|institui[cç][aã]o financeira|"
    r"transmissora|geradora|produtora de|fornecedora|administradora|gestora|empresas)\b", re.I)
ESTRANGEIRA = re.compile(r"\b(espanhol\w*|chin[eê]s\w*|norte-american\w*|american[ao]s?|estadunidense\w*|portugu[eê]s\w*|"
                         r"franc[eê]s\w*|italian\w*|alem[aã]\w*|japones\w*|mexican\w*|argentin\w*|chilen\w*|holandes\w*|"
                         r"neerlandes\w*|brit[aâ]nic\w*|ingles[ae]s?|China|Estados Unidos|Espanha|Portugal|Fran[cç]a|It[aá]lia|"
                         r"Alemanha|Jap[aã]o|M[eé]xico|Holanda|Pa[ií]ses Baixos)\b", re.I)
ARTE = re.compile(r"\b(musical|m[uú]sica|banda|cantor\w*|[aá]lbum|can[cç][aã]o|pagode|rock|samba|teatr\w*|novela|telenovela|"
                  r"televis[aã]o|emissora|r[aá]dio|filme|s[eé]rie|time de futebol|clube de futebol|escola de samba)\b", re.I)
NAO_EMPRESA = re.compile(r"\b(é|foi)\s+(um|uma)\s+(munic[ií]pio|cidade|bairro|distrito|regi[aã]o|atriz|ator|cantor|cantora|"
                         r"pol[ií]tico|jogador|processo|termo|conceito|rio|base de dados|programa|filme|livro|álbum)\b", re.I)
VAZIAS = {"DE", "DO", "DA", "DOS", "DAS", "E", "EM", "GRUPO", "EMPRESA", "RECUPERACAO", "JUDICIAL"}


def _toks(txt):
    return [t for t in norm_nome(re.sub(r"\(.*?\)", " ", txt)).split() if t not in VAZIAS]


def pontuar(grupo, nome_ref, v):
    """0 = não serve; 2 = título idêntico ao grupo; 1 = serve."""
    g = _toks(grupo)[:4]
    if not g:
        return 0
    if len(g) == 1 and re.search(r"\(\s*" + re.escape(g[0]) + r"\s*\)", _ascii(v["resumo"][:250])) and _sigla_ok(v):
        return 2.5
    tit = _toks(v["titulo"])
    while tit and tit[0] in ("BANCO", "COMPANHIA", "CIA") and tit[0] not in g:
        tit = tit[1:]
    if not tit or tit[0] != g[0] or not all(t in tit for t in g):
        return 0
    txt = v["resumo"][:400]
    primeira = re.split(r"(?<=[.!?])\s", txt, maxsplit=1)[0]
    if NAO_EMPRESA.search(primeira) or ARTE.search(primeira) or not DEFINE_EMPRESA.search(primeira):
        return 0
    if not re.search(r"brasil", txt, re.I):
        return 0
    if ESTRANGEIRA.search(primeira) and not re.search(r"brasileir", primeira, re.I):
        return 0
    if tit == g or (len(tit) == len(g) + 1 and tit[:len(g)] == g and tit[-1] in ("BRASIL", "SA", "S", "EMPRESA")):
        return 3
    return 2 - min(len(tit) - len(g), 9) / 10      # título com menos palavras extras = mais provável ser o grupo


def _ascii(t):
    import unicodedata
    return unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().upper()


def _sigla_ok(v):
    txt = v["resumo"][:400]
    primeira = re.split(r"(?<=[.!?])\s", txt, maxsplit=1)[0]
    return (DEFINE_EMPRESA.search(primeira) and not NAO_EMPRESA.search(primeira) and not ARTE.search(primeira)
            and re.search(r"brasil", txt, re.I) and not (ESTRANGEIRA.search(primeira) and not re.search(r"brasileir", primeira, re.I)))


def casa(grupo, nome_ref, v):
    return pontuar(grupo, nome_ref, v) > 0



def por_titulos(titulos):
    """Consulta direta por títulos exatos (segue redirecionamentos), numa chamada só."""
    r = _get(WIKI_API, action="query", format="json", titles="|".join(titulos[:20]), prop="extracts|pageprops",
             exintro=1, explaintext=1, exlimit=20, ppprop="disambiguation", redirects=1)
    if r.status_code != 200:
        return []
    out = []
    for p in r.json().get("query", {}).get("pages", {}).values():
        if "missing" in p or "disambiguation" in (p.get("pageprops") or {}) or not p.get("extract"):
            continue
        t = p["title"]
        out.append(dict(titulo=t, resumo=p["extract"].strip(), url="https://pt.wikipedia.org/wiki/" + t.replace(" ", "_")))
    return out


def candidatos(q, n=5):
    """Uma chamada só: busca + texto introdutório de cada resultado (sem uma requisição por verbete)."""
    r = _get(WIKI_API, action="query", format="json", generator="search", gsrsearch=q, gsrlimit=n, gsrnamespace=0,
             prop="extracts|pageprops", exintro=1, explaintext=1, exlimit=n, ppprop="disambiguation", redirects=1)
    if r.status_code != 200:
        return []
    pags = sorted(r.json().get("query", {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
    out = []
    for p in pags:
        if "disambiguation" in (p.get("pageprops") or {}) or not p.get("extract"):
            continue
        t = p["title"]
        out.append(dict(titulo=t, resumo=p["extract"].strip(), url="https://pt.wikipedia.org/wiki/" + t.replace(" ", "_")))
    return out


def buscar_wikipedia(grupo, nome_ref):
    termo = re.sub(r"\b(S\.?A\.?|S/A|LTDA\.?|EM RECUPERA[CÇ][AÃ]O JUDICIAL)\b", "", nome_ref or grupo, flags=re.I).strip(" .-")
    base = re.sub(r"\bEM RECUPERACAO JUDICIAL\b", "", grupo).strip()
    melhor, nota = None, 0
    nome = base.title()
    diretos = [nome, f"{nome} (empresa)", f"{nome} S.A.", f"{nome} S/A", f"Grupo {nome}", base, f"{base} (empresa)"]
    for v in por_titulos(diretos):
        p = pontuar(base, nome_ref, v)
        if p == 3:
            return v
        if p > nota:
            melhor, nota = v, p
    for q in (f"{nome} empresa", termo):
        for v in candidatos(q, n=8):
            p = pontuar(base, nome_ref, v)
            if p == 3:
                return v
            if p > nota:
                melhor, nota = v, p
    return melhor


def atualizar_resumos(con, limite=150, idade_dias=120, tempo_max=None):
    manual = {norm_nome(g): t for g, t in _csv("resumos.csv")}
    hoje = date.today().isoformat()
    corte = date.fromordinal(date.today().toordinal() - idade_dias).isoformat()
    alvos = [dict(r) for r in con.execute("""
        SELECT p.grupo, MAX(p.resumo_titulo) AS titulo, MAX(p.resumo_data) AS resumo_data, SUM(e.vol) AS vol,
               (SELECT e2.nome FROM entidades e2 WHERE e2.grupo = p.grupo ORDER BY e2.vol DESC LIMIT 1) AS nome_ref
        FROM grupo_perfil p JOIN entidades e ON e.grupo = p.grupo
        GROUP BY p.grupo ORDER BY SUM(e.vol) DESC""")]
    feitos = achados = 0
    inicio = time.time()
    for a in alvos:
        if tempo_max and time.time() - inicio > tempo_max:
            break
        g, t = a["grupo"], manual.get(a["grupo"])
        recente = (a["resumo_data"] or "") >= corte
        if recente and (t is None or (t == "-" and not a["titulo"]) or t == a["titulo"]):
            continue
        if feitos >= limite:
            break
        feitos += 1
        v = None if t == "-" else (verbete(t) if t else buscar_wikipedia(g, a["nome_ref"]))
        achados += bool(v)
        con.execute("UPDATE grupo_perfil SET resumo=?, resumo_titulo=?, resumo_url=?, resumo_data=? WHERE grupo=?",
                    (v and v["resumo"][:1500], v and v["titulo"], v and v["url"], hoje, g))
        con.commit()
        time.sleep(0.1)
    return feitos, achados


# ---------- Concorrentes ----------
def concorrentes(con, grupo, n=8):
    p = con.execute("SELECT cnae FROM grupo_perfil WHERE grupo=?", (grupo,)).fetchone()
    manual = _csv("concorrentes.csv")
    tirar = {norm_nome(c[1:]) for g, c in manual if norm_nome(g) == grupo and c.startswith("-")}
    por = [norm_nome(c) for g, c in manual if norm_nome(g) == grupo and not c.startswith("-")]
    out, vistos = [], {grupo} | tirar

    def add(rows, nivel):
        for r in rows:
            if r["grupo"] not in vistos and len(out) < n:
                vistos.add(r["grupo"])
                out.append(dict(r, nivel=nivel))

    base = """SELECT p.grupo, p.cnae, p.cnae_desc, p.uf, SUM(e.vol) AS volume, SUM(e.n) AS ofertas,
              (SELECT e2.nome FROM entidades e2 WHERE e2.grupo = p.grupo ORDER BY e2.vol DESC LIMIT 1) AS nome_ref
              FROM grupo_perfil p JOIN entidades e ON e.grupo = p.grupo WHERE {w} GROUP BY p.grupo, p.cnae, p.cnae_desc, p.uf
              ORDER BY SUM(e.vol) DESC LIMIT 30"""
    if por:
        add([dict(r) for r in con.execute(base.format(w=f"p.grupo IN ({','.join('?' * len(por))})"), por)], "manual")
    if p and p["cnae"]:
        c = p["cnae"]
        add([dict(r) for r in con.execute(base.format(w="p.cnae = ?"), (c,))], "mesma atividade")
        add([dict(r) for r in con.execute(base.format(w="p.cnae LIKE ?"), (c[:5] + "%",))], "atividade próxima")
        add([dict(r) for r in con.execute(base.format(w="p.cnae LIKE ?"), (c[:3] + "%",))], "mesmo segmento")
    return out


def rodar(con=None, limite_wiki=150, tempo_max=None):
    con = con or conectar()
    n = calcular_setores(con)
    f, a = atualizar_resumos(con, limite_wiki, tempo_max=tempo_max)
    print(f"perfis: {n} grupos com setor | wikipédia: {f} consultados, {a} com verbete")


if __name__ == "__main__":
    import sys
    rodar(tempo_max=int(sys.argv[1]) if len(sys.argv) > 1 else None)
