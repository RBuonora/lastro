"""Funções comuns: normalização de nomes/CNPJ e leitura tolerante de CSV."""
import csv
import io
import re
import unicodedata

SUFIXOS = r"\b(S\.?\s?A\.?|SA|LTDA\.?|EIRELI|CIA\.?|COMPANHIA|HOLDING|PARTICIPACOES|PARTICIPAÇÕES)\b"


def so_digitos(s):
    return re.sub(r"\D", "", str(s or ""))


def cnpj_fmt(s):
    d = so_digitos(s).zfill(14)
    return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}" if len(d) == 14 else str(s or "")


def norm_nome(s):
    """'Cerrado Agro S.A.' -> 'CERRADO AGRO' (para casar nomes entre CVM, B3 e ANBIMA)."""
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().upper()
    s = re.sub(SUFIXOS, " ", s)
    s = re.sub(r"[^A-Z0-9 ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def norm_col(c):
    c = unicodedata.normalize("NFKD", str(c)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "_", c).strip("_")


def achar_col(cols, *padroes, obrigatorio=True):
    """Devolve a primeira coluna cujo nome normalizado bate com algum regex, na ordem dos padrões."""
    nc = {c: norm_col(c) for c in cols}
    for p in padroes:
        for c, n in nc.items():
            if re.search(p, n):
                return c
    if obrigatorio:
        raise KeyError(f"Coluna não encontrada para {padroes}. Colunas: {list(cols)}")
    return None


def num_br(v):
    """'1.234.567,89' -> 1234567.89 ; '1234.5' -> 1234.5 ; '' -> None"""
    if v is None:
        return None
    s = str(v).strip()
    if not s or s.lower() in ("nan", "none", "-"):
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def ler_texto(b: bytes):
    for enc in ("utf-8-sig", "latin-1"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("latin-1", "replace")


def sniff_sep(txt):
    amostra = "\n".join(txt.splitlines()[:20])
    try:
        return csv.Sniffer().sniff(amostra, delimiters=";,\t|").delimiter
    except csv.Error:
        return ";"


RE_CNPJ = re.compile(r"\d{2}\.?\d{3}\.?\d{3}\s*/\s*\d{4}\s*-?\s*\d{2}")
GENERICO = re.compile(r"PULVERIZ|^N/?A$|^NAO SE APLICA|^SAO OS|^SIGNIFICA|^TODOS OS|^OS DEVEDORES|^LOCATARIOS|^CONFORME|^\(CONFORME|^DIVERSOS|^ADQUIRENTES|^CLIENTES|^COOPERADOS|^PRODUTORES RURAIS")
CORTE = re.compile(r",|\(|\s+inscrit|\s+CNPJ|\s+sociedade|\s+com sede|garantidor|fiador|avalista|coobrigad|cedente|\s+-\s|\s+–\s|;|\.\s+[A-Z]|\s+/\s", re.I)


def parse_devedor(txt):
    """Texto livre da CVM -> (nome, cnpj, tipo). tipo: 'corporativo' | 'pulverizado' | None."""
    t = re.sub(r"\s+", " ", txt).strip() if isinstance(txt, str) else ""
    if not t:
        return None, None, None
    if GENERICO.search(norm_nome(t)[:40] if not t.upper().startswith("N/A") else "N/A") or len(norm_nome(t)) < 3:
        return None, None, "pulverizado"
    m = re.search(r"Devedor[ae]?s?\s*:\s*", t, re.I)
    if m:
        seg = t[m.end():]
    else:
        m = re.search(r"[\(\-–]\s*Devedor", t, re.I)
        seg = t[:m.start()] if m else t
    seg = re.sub(r"^\s*(a\s+|o\s+)?(devedor[ae]?s?|cedente[s]?|emitente)\b(\s+principa(l|is))?[\s:.-]*", "", seg, flags=re.I)
    seg = re.sub(r"^\s*(é|e|sendo|será|sera)\s+(a|o)\s+", "", seg, flags=re.I)
    nome = CORTE.split(seg, maxsplit=1)[0].strip(" .-:")
    if re.search(r"S\.?A$|LTDA$|S/A$", nome, re.I) is None and re.match(r".{3,}?\b(S\.A|LTDA|S/A)\b\.?", seg, re.I):
        nome = re.match(r".{3,}?\b(S\.A|LTDA|S/A)\b\.?", seg, re.I).group(0)
    c = RE_CNPJ.search(seg[:300]) or RE_CNPJ.search(t[:300])
    cnpj = so_digitos(c.group(0)) if c else None
    if GENERICO.search(norm_nome(nome)[:40]) or len(norm_nome(nome)) < 4 or norm_nome(nome).split()[0] in ("O", "A", "OS", "AS", "NAO", "NA", "NAN"):
        return None, None, "pulverizado"
    return (nome[:140] or None), cnpj, ("identificado" if nome else None)


AGENCIAS = [(r"fitch", "Fitch"), (r"s\s*&\s*p|standard\s*&?\s*poor", "S&P"), (r"moody", "Moody's"), (r"liberum", "Liberum"),
            (r"austin", "Austin Rating"), (r"\bsr\b|sr rating", "SR Rating"), (r"lf rating", "LF Rating"), (r"riskbank", "RiskBank")]


def agencia_rating(txt):
    """'Fitch Ratings Brasil Ltda.' -> 'Fitch'; 'N/A', 'Não há', 'Em definição' -> None."""
    if not isinstance(txt, str) or not txt.strip():
        return None
    t = txt.lower()
    achadas = [nome for pad, nome in AGENCIAS if re.search(pad, t)]
    return " / ".join(dict.fromkeys(achadas)) or None
