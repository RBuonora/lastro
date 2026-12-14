"""Consulta por GRUPO econômico.

- buscar(q): autocomplete de grupos (e papéis/securitizadoras).
- grupo(nome): todas as razões sociais do grupo e tudo que é risco delas:
  debêntures/NC/NP pelo emissor; CRI/CRA pelo DEVEDOR (CVM ou mapa_risco), nunca pela securitizadora.
- empresa(q): resolve um texto livre para o grupo e chama grupo().

    python -m lastro.consulta "Rumo"
"""
import argparse
import json
from datetime import date, timedelta

from .db import conectar
from .util import norm_nome, so_digitos

SECURIT = ("CRI", "CRA", "OUTROS TITULOS DE SECURITIZACA")
NAO_OCORREU = ("REGISTRO CADUCADO", "OFERTA REVOGADA", "REQUERIMENTO EXPIRADO")   # oferta que não aconteceu
JANELA_SEM_VENC = 10   # anos: sem vencimento informado e emitida há mais que isso -> provavelmente vencida


def situacao(o, hoje=None):
    """vigente | vencida | a_confirmar (sem vencimento, recente) | antiga (sem vencimento, velha) | nao_ocorreu"""
    hoje = hoje or date.today().isoformat()
    if (o.get("status") or "").upper() in NAO_OCORREU:
        return "nao_ocorreu"
    v = (o.get("vencimento") or "")[:10]
    if v:
        return "vencida" if v < hoje else "vigente"
    corte = (date.fromisoformat(hoje) - timedelta(days=365 * JANELA_SEM_VENC)).isoformat()
    return "a_confirmar" if (o.get("data") or "") >= corte else "antiga"


def incentivada(o):
    return str(o.get("incentivada") or "").strip().upper()[:1] == "S"
DIRETOS = ("DEB", "NC", "NOTAS PROMISSORIAS")


def _ph(xs):
    return ",".join("?" * len(xs))


def _dicts(cur):
    return [dict(r) for r in cur]


def buscar(con, q, limite=10):
    qn, qd, qu = norm_nome(q), so_digitos(q), q.strip().upper()
    out = []
    if qn:
        pref = f"% {qn}%"
        out += [dict(tipo="grupo", **r) for r in _dicts(con.execute(
            f"""SELECT grupo, COUNT(*) AS entidades, SUM(vol) AS volume, SUM(n) AS ofertas,
                       MAX(CASE WHEN (' '||grupo) LIKE ? THEN 1 ELSE 0 END) AS pelo_nome
                FROM entidades WHERE (' '||grupo) LIKE ? OR (' '||nome_n) LIKE ? {"OR cnpj LIKE ?" if len(qd) >= 8 else ""}
                GROUP BY grupo ORDER BY pelo_nome DESC, SUM(vol) DESC LIMIT ?""",
            (pref, pref, pref) + ((qd[:8] + "%",) if len(qd) >= 8 else ()) + (limite,)))]
    out += [dict(tipo="papel", codigo_if=r["codigo_if"], instrumento=r["tipo"]) for r in _dicts(con.execute(
        "SELECT DISTINCT codigo_if, tipo FROM negocios WHERE codigo_if LIKE ? LIMIT 5", (qu + "%",)))]
    if qn:
        out += [dict(tipo="securitizadora", nome=r["emissor"]) for r in _dicts(con.execute(
            "SELECT DISTINCT emissor FROM ofertas WHERE tipo IN ('CRI','CRA') AND (' '||emissor_n) LIKE ? LIMIT 3", (f"% {qn}%",)))]
    return out[:limite + 8]


def resolver(con, q):
    """Texto livre -> nome do grupo (grupo exato > razão social contendo a palavra > CNPJ)."""
    qn, qd = norm_nome(q), so_digitos(q)
    r = con.execute("SELECT grupo FROM entidades WHERE grupo = ? LIMIT 1", (qn,)).fetchone()
    if not r and len(qd) >= 8:
        r = con.execute("SELECT grupo FROM entidades WHERE cnpj LIKE ? LIMIT 1", (qd[:8] + "%",)).fetchone()
    if not r and qn:
        r = con.execute("SELECT grupo FROM entidades WHERE (' '||nome_n||' ') LIKE ? ORDER BY vol DESC LIMIT 1", (f"% {qn} %",)).fetchone()
    return (r["grupo"] if r else None)


def _ultimos(con, codigo, n=10):
    return _dicts(con.execute(
        """SELECT data, hora, quantidade, pu, taxa, volume, origem, situacao FROM negocios
           WHERE codigo_if=? AND COALESCE(situacao,'') NOT LIKE 'Cancelado%'
           ORDER BY data DESC, hora DESC LIMIT ?""", (codigo, n)))


def grupo(con, nome_grupo):
    ent = _dicts(con.execute("SELECT nome, nome_n, cnpj, papeis, n, vol, origem FROM entidades WHERE grupo=? ORDER BY vol DESC", (nome_grupo,)))
    if not ent:
        return dict(grupo=nome_grupo, entidades=[], ofertas_cvm=[], papeis=[])
    nomes = [e["nome_n"] for e in ent]
    ofertas = _dicts(con.execute(
        f"""SELECT tipo, emissor, cnpj_emissor, emissao, serie, data, vencimento, volume, indexador, juros,
                   especie, incentivada, lider, devedor, cnpj_devedor, lastro, garantias, devedor_texto, status, agencia_rating,
                   CASE WHEN tipo IN ({_ph(SECURIT)}) THEN devedor ELSE emissor END AS risco
            FROM ofertas
            WHERE (tipo IN ({_ph(DIRETOS)}) AND emissor_n IN ({_ph(nomes)}))
               OR (tipo IN ({_ph(SECURIT)}) AND devedor_n IN ({_ph(nomes)}))
            ORDER BY data DESC""", SECURIT + DIRETOS + tuple(nomes) + SECURIT + tuple(nomes)))
    hoje = date.today().isoformat()
    for o in ofertas:
        o["situacao"] = situacao(o, hoje)
        o["lei_12431"] = incentivada(o)
    ofertas = [o for o in ofertas if o["situacao"] != "nao_ocorreu"]
    papeis = {}
    for m in _dicts(con.execute(f"SELECT * FROM mapa_risco WHERE devedor_n IN ({_ph(nomes)})", nomes)):
        papeis[m["codigo_if"]] = dict(codigo_if=m["codigo_if"], tipo=m["tipo"], veiculo=m["veiculo"], risco=m["devedor"],
                                     lastro=m["lastro"], fonte_risco=m["fonte"] or "mapa")
    for r in _dicts(con.execute(f"SELECT DISTINCT codigo_if, tipo, emissor FROM negocios WHERE tipo NOT IN ('CRI','CRA') AND emissor_n IN ({_ph(nomes)})", nomes)):
        papeis.setdefault(r["codigo_if"], dict(codigo_if=r["codigo_if"], tipo=r["tipo"], veiculo=None, risco=r["emissor"],
                                               lastro=None, fonte_risco="emissor B3"))
    for p in papeis.values():
        p["negocios"] = _ultimos(con, p["codigo_if"])
        p["ultimo_negocio"] = p["negocios"][0] if p["negocios"] else None
    try:
        from .perfis import concorrentes
        conc = concorrentes(con, nome_grupo)
        perfil = con.execute("SELECT * FROM grupo_perfil WHERE grupo=?", (nome_grupo,)).fetchone()
    except Exception as e:  # perfil é complemento: nunca derruba a página do grupo
        print("perfil/concorrentes falhou:", repr(e))
        if con.pg:
            con.raw.rollback()
        conc, perfil = [], None
    cad = {r["cnpj"]: dict(r) for r in con.execute(
        f"SELECT cnpj, cnae, cnae_desc, uf, municipio, situacao FROM cnpj_info WHERE cnpj IN ({_ph(nomes)})",
        [e["cnpj"] or "" for e in ent] or [""])} if ent else {}
    for e in ent:
        e["cadastro"] = cad.get(e["cnpj"])
    ordem = {"DEB": 0, "NC": 1, "CRI": 2, "CRA": 3}
    return dict(grupo=nome_grupo, entidades=ent, ofertas_cvm=ofertas,
                perfil=dict(perfil) if perfil else None, concorrentes=conc,
                papeis=sorted(papeis.values(), key=lambda p: (ordem.get(p["tipo"], 9), p["codigo_if"])))


def empresa(con, q):
    g = resolver(con, q)
    res = grupo(con, g) if g else dict(grupo=None, entidades=[], ofertas_cvm=[], papeis=[])
    res["consulta"] = q
    res["aviso"] = None
    sec = con.execute("SELECT DISTINCT emissor FROM ofertas WHERE tipo IN ('CRI','CRA') AND (' '||emissor_n||' ') LIKE ? LIMIT 1",
                      (f"% {norm_nome(q)} %",)).fetchone()
    if sec and not res["entidades"]:
        devs = _dicts(con.execute(
            """SELECT e.grupo, COUNT(*) AS ofertas, SUM(o.volume) AS volume FROM ofertas o JOIN entidades e ON e.nome_n=o.devedor_n
               WHERE o.tipo IN ('CRI','CRA') AND o.emissor=? GROUP BY e.grupo ORDER BY SUM(o.volume) DESC LIMIT 20""", (sec["emissor"],)))
        res["aviso"] = dict(msg=f"'{sec['emissor']}' é securitizadora: o risco está nos devedores.", grupos_devedores=devs)
    return res


def _imprimir(r):
    if r.get("aviso"):
        print("⚠", r["aviso"]["msg"])
        for d in r["aviso"]["grupos_devedores"]:
            print(f"   - {d['grupo']}: {d['ofertas']} ofertas")
    print(f"\nGRUPO {r['grupo']} — {len(r['entidades'])} razões sociais")
    for e in r["entidades"]:
        print(f"   {e['nome'][:55]:<57}{e['cnpj'] or '':<16}{e['papeis']:<16}{(e['vol'] or 0)/1e6:>10,.0f} mi  [{e['origem']}]")
    print(f"\nOfertas na CVM: {len(r['ofertas_cvm'])}")
    for o in r["ofertas_cvm"][:25]:
        vol = f"R$ {o['volume']/1e6:,.0f} mi" if o["volume"] else ""
        via = f" via {o['emissor'][:28]}" if o["tipo"] in SECURIT else ""
        print(f"  {o['data'] or '':<12}{o['tipo'][:4]:<5}{(o['risco'] or '')[:40]:<42}{vol:>14}{via}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("q")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    res = empresa(conectar(), a.q)
    print(json.dumps(res, ensure_ascii=False, indent=2, default=str)) if a.json else _imprimir(res)
