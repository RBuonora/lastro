# Buonora CP — crédito privado por grupo econômico

Coleta diária de dados de crédito privado e consulta por empresa, com CRI/CRA atribuídos ao **devedor**, não à securitizadora.

## Na nuvem (Supabase + GitHub Actions)

- A base fica no **Supabase** (Postgres). O job lê a conexão do segredo `DATABASE_URL` do repositório.
- O **GitHub Actions** roda `rodar_diario.py` todo dia útil às 19h30 e também quando você muda `mapa_risco.csv` ou sobe arquivos em `dados/b3/`. Para rodar na hora: aba **Actions › Lastro - carga diaria › Run workflow**.
- Se a carga falhar, o job fica vermelho e o GitHub manda e-mail.
- A lista de CRI/CRA sem devedor sai como anexo (`mapa_pendentes`) em cada execução.
- Para consultar a base da nuvem no seu PC: defina `DATABASE_URL` no terminal e use os mesmos comandos abaixo.

## Instalar no seu PC (uma vez)

```
cd lastro-backend
python -m venv .venv
.venv\Scripts\activate          # Windows  (Mac/Linux: source .venv/bin/activate)
pip install -r requirements.txt
```

## Rodar

1. **CVM, ofertas públicas** (baixa sozinho):
   `python -m lastro.cvm_ofertas --colunas`  ← na 1ª vez, para conferir o cabeçalho real
   `python -m lastro.cvm_ofertas`
2. **B3, negócio a negócio**: os termos de uso do Boletim proíbem coleta automatizada. Então este passo não é automático: o arquivo vem de uma exportação sua ou, de preferência, de um feed licenciado da B3. Salve o arquivo em `dados/b3/` (CSV ou XLSX, qualquer nome).
   `python -m lastro.b3_negocios`
3. **Mapa de risco**: `python -m lastro.mapa_risco` gera `dados/mapa_pendentes.csv` com os CRI/CRA negociados que ainda não têm devedor. Preencha devedor/CNPJ/grupo, cole as linhas em `mapa_risco.csv` e rode de novo.
4. **Consultar**: `python -m lastro.consulta "nome ou CNPJ"`  (ou `--json`)
5. **API para o site**: `uvicorn api:app --reload` e depois abra http://127.0.0.1:8000/docs

Tudo de uma vez (para agendar às ~20h): `python rodar_diario.py`

Teste: `python -m pytest tests`

## Como os dados se ligam

| Papel | Chave do risco | De onde vem |
|---|---|---|
| Debênture / NC | emissor = devedor | CVM (CNPJ) + B3 (nome do emissor) |
| CRI / CRA | `mapa_risco.csv` → devedor | você / ANBIMA Data / termo de securitização |

## Próximos passos
- B3: ver com a BCP se já existe acesso licenciado a dados de balcão (Datawise/Market Data) para alimentar `negocios`.
- Taxa ANBIMA: checar os termos do ANBIMA Data antes de automatizar; a via oficial é o ANBIMA Feed (API paga). A tabela `precos_anbima` já existe.
- Ratings: plugar o scraper da Fitch + S&P/Moody's Local.
- Perfil da empresa (tabela `empresas`): resumo + segmentos a partir do Formulário de Referência, e concorrentes.
- Ligar o site (`index.html`) na API no lugar dos dados de exemplo.
