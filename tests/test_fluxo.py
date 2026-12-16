"""Teste ponta a ponta com arquivos sintéticos no layout CVM/B3 (empresas fictícias)."""
import io
import os
import zipfile

import pytest

from lastro import b3_negocios, consulta, cvm_ofertas, grupos, mapa_risco
from lastro.db import conectar

CVM = """Numero_Requerimento;Tipo_Oferta;Valor_Mobiliario;CNPJ_Emissor;Nome_Emissor;Serie;Data_Encerramento;Valor_Total;Status_Requerimento
1001;Primária;Debêntures;12.345.678/0001-90;CERRADO AGRO S.A.;1;2025-03-10;300.000.000,00;Encerrada
1002;Primária;Certificados de Recebíveis do Agronegócio;99.888.777/0001-66;HORIZONTE SECURITIZADORA S.A.;1;2026-10-15;400.000.000,00;Encerrada
1003;Primária;Debêntures;34.567.890/0001-12;ALVORADA ENERGIA S.A.;1;2026-09-15;1.200.000.000,00;Encerrada
1004;Primária;Debêntures;12.345.999/0001-10;CERRADO AGRO TRADING LTDA;1;2026-05-10;150.000.000,00;Encerrada
1005;Primária;Debêntures;55.555.555/0001-55;CERRADO AGRO-INSUMOS DO SUL LTDA;1;2026-05-10;50.000.000,00;Encerrada
"""

B3 = """Negócio a Negócio - Renda Fixa - 12/12/2026
Instrumento Financeiro;Emissor;Código IF;Quantidade Negociada;Preço Negócio;Volume Financeiro (R$);Taxa Negócio;Origem Negócio;Horário Negócio;Data Negócio;Cód. Identificador do Negócio;Código Isin;Data Liquidação;Situação do Negócio
DEB;CERRADO AGRO S.A.;CRAG13;100;998,70;99.870,00;2,15;Negociação - Tela;10:32:11;12/12/2026;N1;BRCRAGDBS001;12/12/2026;Confirmado
CRA;HORIZONTE SECURITIZADORA S.A.;CRA0260012K;250;1.012,44;253.110,00;7,70;Pré-Registro - Voice;14:05:40;12/12/2026;N2;BRHZSCCRA001;12/12/2026;Confirmado
CRA;HORIZONTE SECURITIZADORA S.A.;CRA0260012K;50;1.013,10;50.655,00;7,66;Pré-Registro - Voice;11:00:00;11/12/2026;N3;BRHZSCCRA001;11/12/2026;Confirmado
CRA;HORIZONTE SECURITIZADORA S.A.;CRA0260099Z;10;1.000,00;10.000,00;8,10;Registro;09:00:00;12/12/2026;N4;;12/12/2026;Confirmado
DEB;ALVORADA ENERGIA S.A.;ALVR18;30;968,30;29.049,00;6,45;Negociação - Tela;15:10:00;12/12/2026;N5;;12/12/2026;Cancelado
"""

CVM160 = """Numero_Requerimento;Data_Encerramento;Status_Requerimento;Valor_Mobiliario;CNPJ_Emissor;Nome_Emissor;Nome_Lider;Emissao;Valor_Total_Registrado;Descricao_lastro;Identificacao_devedores_coobrigados;Titulo_incentivado
2001;2026-11-20;Encerrado;Certificados de Recebíveis do Agronegócio;99.888.777/0001-66;HORIZONTE SECURITIZADORA S.A.;Banco X;12;250.000.000,00;CPR-F;Devedora: CERRADO AGRO S.A., inscrita no CNPJ sob o nº 12.345.678/0001-90. Avalista: Fulano;S
2002;2026-11-21;Encerrado;Certificados de Recebíveis Imobiliários;99.888.777/0001-66;HORIZONTE SECURITIZADORA S.A.;Banco X;13;80.000.000,00;CCI;Pulverizado;N
"""

MAPA = """codigo_if;tipo;veiculo;devedor;cnpj_devedor;grupo;lastro;fonte
CRA0260012K;CRA;Horizonte Securitizadora S.A.;Cerrado Agro S.A.;12.345.678/0001-90;Grupo Cerrado;CDCA;termo
"""


PG = os.environ.get("TEST_PG_URL")


@pytest.fixture(params=["sqlite"] + (["postgres"] if PG else []))
def con(request, tmp_path):
    if request.param == "sqlite":
        return conectar(tmp_path / "t.db")
    c = conectar(url=PG)
    for t in ("ofertas", "negocios", "mapa_risco", "empresas", "precos_anbima"):
        c.execute(f"DELETE FROM {t}")
    c.commit()
    return c


def test_fluxo(con, tmp_path, monkeypatch):
    monkeypatch.setattr(mapa_risco, "PEND", tmp_path / "pend.csv")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("oferta_distribuicao.csv", CVM.encode("latin-1"))
        z.writestr("oferta_resolucao_160.csv", CVM160.encode("latin-1"))
    for nome, df in cvm_ofertas.ler_zip(buf.getvalue()).items():
        cvm_ofertas.gravar(con, cvm_ofertas.padronizar(df, nome)[0], nome)
    for nome, df in cvm_ofertas.ler_zip(buf.getvalue()).items():   # 2ª carga não duplica
        cvm_ofertas.gravar(con, cvm_ofertas.padronizar(df, nome)[0], nome)
    total = con.execute("SELECT COUNT(*) AS n FROM ofertas").fetchone()
    assert (total["n"] if con.pg else total[0]) == 7

    (tmp_path / "b3").mkdir()
    (tmp_path / "b3" / "negocios_20261212.csv").write_text(B3, encoding="latin-1")
    assert b3_negocios.importar_pasta(tmp_path / "b3", con) == 5

    (tmp_path / "mapa.csv").write_text(MAPA, encoding="utf-8")
    assert mapa_risco.importar(con, tmp_path / "mapa.csv") == 1

    regras = tmp_path / "grupos.csv"
    regras.write_text("grupo;contem\nCERRADO SUL;CERRADO AGRO INSUMOS DO SUL\n", encoding="utf-8")
    grupos.reconstruir(con, regras)

    r = consulta.empresa(con, "Cerrado")
    assert r["grupo"] == "CERRADO"
    nomes = {e["nome"] for e in r["entidades"]}
    assert nomes == {"CERRADO AGRO S.A.", "CERRADO AGRO TRADING LTDA", "Cerrado Agro S.A."} or len(nomes) == 2  # S.A. + Trading
    assert not any("SUL" in n for n in nomes)                    # regra manual separou o homônimo
    cods = {p["codigo_if"]: p for p in r["papeis"]}
    assert set(cods) == {"CRAG13", "CRA0260012K"}                # debênture + CRA pelo devedor
    assert cods["CRA0260012K"]["veiculo"].startswith("Horizonte")
    assert cods["CRA0260012K"]["ultimo_negocio"]["taxa"] == 7.70
    assert all(o["situacao"] in ("vigente", "a_confirmar") for o in r["ofertas_cvm"])   # recentes, sem vencimento na CVM
    from lastro.consulta import situacao
    assert situacao({"vencimento": "2020-01-01"}, "2026-12-14") == "vencida"
    assert situacao({"vencimento": "2030-01-01"}, "2026-12-14") == "vigente"
    assert situacao({"data": "2010-01-01"}, "2026-12-14") == "antiga"
    assert situacao({"status": "Registro Caducado", "vencimento": "2030-01-01"}, "2026-12-14") == "nao_ocorreu"
    tipos = sorted(o["tipo"] for o in r["ofertas_cvm"])
    assert tipos == ["CRA", "DEB", "DEB"]                        # 2 debêntures (S.A. + Trading) + CRA via securitizadora
    cra = next(o for o in r["ofertas_cvm"] if o["tipo"] == "CRA")
    assert cra["lei_12431"] is True                                # Titulo_incentivado = S
    assert cra["cnpj_devedor"] == "12345678000190" and cra["emissor"].startswith("HORIZONTE")

    assert consulta.empresa(con, "Cerrado Agro Trading")["grupo"] == "CERRADO"   # qualquer razão social leva ao grupo
    assert consulta.empresa(con, "12.345.999/0001-10")["grupo"] == "CERRADO"     # CNPJ também
    assert consulta.empresa(con, "Cerrado Sul")["grupo"] == "CERRADO SUL"

    s = consulta.empresa(con, "Horizonte Securitizadora")
    assert s["aviso"] and s["aviso"]["grupos_devedores"][0]["grupo"] == "CERRADO"
    assert s["papeis"] == []

    alv = consulta.empresa(con, "Alvorada")
    assert alv["papeis"][0]["ultimo_negocio"] is None           # negócio cancelado não conta

    pend = mapa_risco.pendentes(con)
    assert list(pend.codigo_if) == ["CRA0260099Z"]

    b = consulta.buscar(con, "cerr")
    assert b[0]["tipo"] == "grupo" and b[0]["grupo"] == "CERRADO"
    assert any(x["tipo"] == "securitizadora" for x in consulta.buscar(con, "horizonte"))


def _zip(path, nome_csv, linhas):
    import zipfile
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(nome_csv, "\n".join(";".join(f'"{c}"' for c in l) for l in linhas).encode("latin-1"))


def test_receita_perfis(con, tmp_path, monkeypatch):
    from lastro import perfis, receita
    con.execute("DELETE FROM cnpj_info"); con.execute("DELETE FROM grupo_perfil"); con.execute("DELETE FROM meta"); con.commit()
    linhas = [("cerrado agro s.a.", "CERRADO AGRO", "12345678000190", "CERRADO", "auto", "emissor", 3, 1e9),
              ("cerrado holding", "CERRADO HOLDING", "12345678000270", "CERRADO", "auto", "emissor", 1, 5e9),
              ("planalto graos", "PLANALTO GRAOS", "22222222000122", "PLANALTO", "auto", "emissor", 2, 8e8),
              ("vale verde", "VALE VERDE", "33333333000133", "VALE VERDE", "auto", "emissor", 1, 3e8),
              ("outra coisa", "OUTRA COISA", "44444444000144", "OUTRA", "auto", "emissor", 1, 9e8)]
    con.execute("DELETE FROM entidades"); con.commit()
    from lastro.db import upsert
    upsert(con, "entidades", ["nome_n", "nome", "cnpj", "grupo", "origem", "papeis", "n", "vol"], linhas)
    fonte = tmp_path / "2026-11"; fonte.mkdir()
    _zip(fonte / "Cnaes.zip", "F.CNAECSV", [("0115600", "Cultivo de soja"), ("4683400", "Comércio atacadista de defensivos"), ("6462000", "Holdings de instituições não-financeiras"), ("1011201", "Frigorífico")])
    _zip(fonte / "Municipios.zip", "F.MUNICCSV", [("9701", "BRASILIA"), ("7107", "SAO PAULO")])
    est = lambda c, cnae, uf, mun, ab: (c[:8], c[8:12], c[12:], "1", "FANTASIA", "02", "", "", "", "", ab, cnae, "", "", "", "", "", "", "", uf, mun)
    _zip(fonte / "Estabelecimentos0.zip", "E0", [est("12345678000190", "0115600", "DF", "9701", "20050110"),
                                                 est("12345678000270", "6462000", "SP", "7107", "19990301"),
                                                 est("99999999000199", "0115600", "SP", "7107", "20200101")])
    _zip(fonte / "Estabelecimentos1.zip", "E1", [est("22222222000122", "0115600", "GO", "9701", "20100101"),
                                                 est("33333333000133", "0115600", "MT", "9701", "20120101"),
                                                 est("44444444000144", "1011201", "SP", "7107", "20000101")])
    _zip(fonte / "Empresas0.zip", "M0", [("12345678", "CERRADO AGRO S.A.", "2054", "10", "1.000.000,00", "05", ""),
                                         ("22222222", "PLANALTO GRAOS LTDA", "2062", "49", "50000,00", "03", "")])
    assert receita.rodar(con, fonte=str(fonte)) == 5               # 99999999 não é nosso: ignorado
    assert receita.rodar(con, fonte=str(fonte)) == 0               # mesmo mês: não recarrega
    i = con.execute("SELECT * FROM cnpj_info WHERE cnpj='12345678000190'").fetchone()
    assert i["cnae_desc"] == "Cultivo de soja" and i["municipio"] == "BRASILIA" and i["porte"] == "Demais" and i["capital_social"] == 1000000.0

    monkeypatch.setattr(perfis, "RAIZ", tmp_path)
    (tmp_path / "concorrentes.csv").write_text("grupo;concorrente\nCERRADO;OUTRA\nCERRADO;-VALE VERDE\n", encoding="utf-8")
    monkeypatch.setattr(perfis, "atualizar_resumos", lambda con, limite=0, **k: (0, 0))
    perfis.rodar(con)
    p = con.execute("SELECT * FROM grupo_perfil WHERE grupo='CERRADO'").fetchone()
    assert p["cnae"] == "0115600" and p["abertura"] == "1999-03-01"   # holding não define setor; abertura mais antiga
    cs = perfis.concorrentes(con, "CERRADO")
    assert [c["grupo"] for c in cs] == ["OUTRA", "PLANALTO"]           # manual primeiro; VALE VERDE removido
    assert cs[1]["nivel"] == "mesma atividade"

    v = dict(titulo="Rede D'Or São Luiz", resumo="A Rede D'Or São Luiz é uma empresa brasileira de hospitais.")
    assert perfis.casa("REDE D OR SAO LUIZ", "REDE D OR", v)
    assert not perfis.casa("REDE D OR SAO LUIZ", "REDE D OR", dict(titulo="Rede Globo", resumo="A Rede Globo é uma empresa de mídia."))
    assert not perfis.casa("VALE", "VALE S.A.", dict(titulo="Vale do Paraíba", resumo="O Vale do Paraíba é uma região."))


def test_api_roda_so_com_dependencias_da_vercel():
    """A Vercel instala só requirements.txt (fastapi, psycopg): a API não pode importar requests/pandas."""
    import subprocess, sys, textwrap
    from pathlib import Path
    raiz = Path(__file__).resolve().parent.parent
    codigo = textwrap.dedent(f"""
        import builtins, sys
        real = builtins.__import__
        def falso(name, globals=None, locals=None, fromlist=(), level=0):
            if level == 0 and name.split('.')[0] in ('requests', 'pandas', 'openpyxl'):
                raise ImportError('fora da Vercel: ' + name)
            return real(name, globals, locals, fromlist, level)
        builtins.__import__ = falso
        sys.path.insert(0, {str(raiz)!r})
        import api.index, lastro.consulta, lastro.perfis
        from lastro.consulta import grupo, empresa, buscar
        print('ok')
    """)
    r = subprocess.run([sys.executable, "-c", codigo], capture_output=True, text=True)
    assert r.returncode == 0 and "ok" in r.stdout, r.stderr[-800:]


def test_wikipedia_nao_associa_verbete_errado():
    from lastro.perfis import pontuar
    ruins = [("RAIA", "Claudia Raia", "Maria Claudia Motta Raia é uma atriz, bailarina e produtora teatral brasileira."),
             ("COCAL", "Cocal do Sul", "Cocal do Sul é um município brasileiro do Estado de Santa Catarina."),
             ("OI EM RECUPERACAO JUDICIAL", "Recuperação judicial", "No Brasil, a recuperação judicial é um processo pelo qual um empresário..."),
             ("LOG", "Varig Log", "A Varig Logística S/A foi uma empresa aérea brasileira."),
             ("CENTRAIS ELETRICAS BRASILEIRAS", "Centrais Elétricas de Santa Catarina", "A CELESC é a maior empresa de energia do estado, no Brasil."),
             ("INVEST", "Banco Invest", "Banco Invest é uma instituição financeira portuguesa."),
             ("ALL", "All Media Network", "All Media Guide é uma base de dados online dos Estados Unidos."),
             ("VIVO", "Vivo (empresa de tecnologia)", "A Vivo Mobile (conhecida como Jovi no Brasil) é uma empresa com sede em Dongguan, Guangdong, China."),
             ("TELEFONICA", "Telefónica", "Telefónica é uma empresa espanhola de telecomunicações. Atua no Brasil."),
             ("RUMO", "Grupo Rumo", "O Grupo Rumo é um grupo musical brasileiro surgido em 1974."),
             ("TOP", "Top TV", "TOP TV é uma rede de televisão aberta comercial brasileira.")]
    bons = [("RUMO", "Rumo Logística", "A Rumo é a maior operadora privada de ferrovias de carga do país, no Brasil."),
            ("LOCALIZA", "Localiza", "Localiza é uma empresa brasileira de aluguel de veículos."),
            ("ENERGISA", "Grupo Energisa", "O Grupo Energisa é uma holding de capital aberto, no Brasil."),
            ("BRADESCO", "Bradesco", "Bradesco é um banco brasileiro."),
            ("SANEAMENTO BASICO ESTADO SAO PAULO", "Companhia de Saneamento Básico do Estado de São Paulo",
             "A Companhia de Saneamento Básico do Estado de São Paulo (Sabesp) é uma empresa brasileira de saneamento.")]
    for g, t, r in ruins:
        assert pontuar(g, g, dict(titulo=t, resumo=r)) == 0, g
    for g, t, r in bons:
        assert pontuar(g, g, dict(titulo=t, resumo=r)) > 0, g



def test_wikipedia_prefere_o_grupo_a_subsidiaria():
    from lastro.perfis import pontuar
    grupo = dict(titulo="Cemig", resumo="A Cemig é uma empresa brasileira de energia elétrica.")
    sub = dict(titulo="Cemig Telecom", resumo="A CEMIG Telecom foi uma concessionária de telecomunicações do Brasil.")
    assert pontuar("CEMIG", "CEMIG", grupo) > pontuar("CEMIG", "CEMIG", sub) > 0
    assert pontuar("TIM", "TIM", dict(titulo="TIM Brasil", resumo="TIM Brasil é uma empresa de telefonia do Brasil.")) == 3



def test_wikipedia_aceita_sigla_entre_parenteses():
    from lastro.perfis import pontuar
    v = dict(titulo="Companhia Energética de Minas Gerais",
             resumo="A Companhia Energética de Minas Gerais (Cemig) é uma empresa brasileira de energia elétrica.")
    sub = dict(titulo="Cemig Telecom", resumo="A CEMIG Telecom foi uma concessionária de telecomunicações do Brasil.")
    assert pontuar("CEMIG", "CEMIG", v) > pontuar("CEMIG", "CEMIG", sub) > 0
