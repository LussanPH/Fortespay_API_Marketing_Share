# Fortespay API

API em FastAPI que mantém a base de marketing share da Fortespay a partir dos dados exportados do **Somaoffice**. O histórico fica num banco **Postgres (Supabase)**: você envia só os exports novos e a API lê o estado anterior do banco, aplica as regras e grava o resultado. O Power BI lê direto do banco.

## Como os dados fluem

```
exports (Somaoffice, Nectar, Fortes AG)  ──►  API  ──►  Postgres (schema marketing_share)  ──►  Power BI / GET /exportar
```

- Cada atualização roda numa **única transação**: se qualquer passo falhar, nada é gravado.
- Duas atualizações ao mesmo tempo são serializadas (trava no banco), então uma não sobrescreve a outra.
- Cada carga gravada fica registrada na tabela `cargas` (tipo, data, arquivos e resumo).

## Endpoints

| Método | Rota                 | Para que serve                                                                    |
| ------ | -------------------- | --------------------------------------------------------------------------------- |
| POST   | `/somaoffice_update` | Atualiza a base de clientes (tabela `somaoffice`)                                 |
| POST   | `/somaoffice_tempo`  | Atualiza a evolução no tempo (tabelas `somaoffice_tempo` e `tempo_totais`)        |
| GET    | `/exportar`          | Lista os `.csv` disponíveis com os dados atuais (um por aba das planilhas antigas) |
| GET    | `/exportar/{arquivo}` | Baixa um desses `.csv` (streaming, com gzip)                                     |

**Todos exigem o header `X-API-Key`** com o valor da variável `API_KEY` do servidor. Sem chave configurada o servidor responde 503; com chave errada, 401.

Os exports externos podem ser `.xlsx` ou `.csv` (padrão do Excel pt-BR: `;` como separador, `,` como decimal, UTF-8 com BOM). A API escolhe o leitor pela extensão.

---

### `POST /somaoffice_update`

**Arquivos de entrada** (`multipart/form-data`)

| Campo                              | Conteúdo                                                                                           |
| ---------------------------------- | -------------------------------------------------------------------------------------------------- |
| `detalhamento_empresas_somaoffice` | Exportação atual do Somaoffice (Detalhamento de Empresas)                                          |
| `nectar_crm`                       | Base do CRM Nectar                                                                                 |
| `fortes_ag`                        | Base da Fortes AG                                                                                  |
| `unidades_municipios` *(opcional)* | Planilha com a aba `Unidades` (colunas `CIDADE`, `UF`, `UNIDADE`). Só envie quando a lista mudar: ela **substitui** a tabela do banco |
| `confirmar_exclusoes` *(opcional)* | Lista JSON de CNPJs, ex.: `["01298675000121"]`. Veja "Exclusões" abaixo                            |

**O que ele faz**

1. Limpa o detalhamento exportado do Somaoffice.
2. Cruza Somaoffice, CRM e Fortes AG pelo CNPJ para montar a base atual.
3. Compara a base atual com a que está no banco.
   - Atualiza os campos dos clientes existentes (funil, grupo empresarial, nome da empresa, município, representante, UF, cliente Fortes) com os valores novos que não estejam vazios, e acrescenta os clientes novos.
   - Cliente que **não aparece mais** no Somaoffice não é apagado: é marcado como excluído (`excluido_em`) e mantém os dados que tinha. Se voltar a aparecer, a marca sai sozinha.
4. Quando o representante está vazio, preenche com a unidade correspondente ao município/UF.
5. Repassa a indicação do grupo: só a matriz do grupo costuma estar no Nectar, então as demais empresas ficam com o nome da unidade do município (ex.: `RECIFE`) ou vazias, embora o grupo inteiro tenha sido indicado pela unidade da matriz (ex.: `UNF RECIFE`). Se as empresas do grupo que têm indicação (UNF/UNR/FLL ou `MATRIZ`) apontam para uma única unidade, as que estão vazias ou com a unidade do município recebem essa indicação. Valores `MATRIZ` e `Não se aplica` nunca são sobrescritos. Grupos sem nenhuma indicação, ou com indicações diferentes entre si, não mudam e ficam para revisão manual.

**Exclusões: a confirmação**

Se a carga faria clientes serem marcados como excluídos, a API **não grava nada** e responde **409** com a lista. Confira a lista (pode ser um export incompleto!) e, se estiver certo, reenvie os **mesmos arquivos** acrescentando `confirmar_exclusoes` com exatamente esses CNPJs. Se a lista recalculada for diferente da confirmada, a API responde 409 de novo. Quem já estava marcado como excluído não pede confirmação outra vez.

**CNPJs inválidos**

CNPJ é a chave da tabela (14 caracteres, números e letras maiúsculas). Linhas sem CNPJ válido (vazio, `Total` etc.) **não são gravadas** e voltam listadas em `ignorados`.

**Respostas**

| Status | Quando                                | Corpo (JSON)                                                                                              |
| ------ | ------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| 200    | Atualização gravada                   | `carga_id`, `inseridos`, `atualizados`, `excluidos`, `reativados`, `total`, `ignorados`, `total_ignorados` |
| 409    | Há exclusões sem confirmação          | `mensagem`, `excluidos` (lista com `cnpj`, `nome_empresa`, `grupo_empresarial`) e `ignorados`. Nada foi gravado |
| 401/503| Chave ausente, errada ou não configurada | JSON com `detail`                                                                                      |
| 422    | Arquivo com problema (ex.: colunas faltando) | JSON com `detail`                                                                                  |
| 500    | Qualquer outro erro                   | JSON com `detail` (só o tipo do erro; o detalhe fica no log do servidor)                                  |

**Exemplo**

```bash
curl -X POST http://localhost:8000/somaoffice_update \
  -H "X-API-Key: $API_KEY" \
  -F detalhamento_empresas_somaoffice=@Detalhamento_Empresas.xlsx \
  -F nectar_crm=@nectar_crm.xlsx \
  -F fortes_ag=@fortes_ag.xlsx
```

---

### `POST /somaoffice_tempo`

Atualiza diariamente a evolução no tempo com os dados mais recentes do Somaoffice.

**Arquivos de entrada**

| Campo                   | Conteúdo                                                              |
| ----------------------- | --------------------------------------------------------------------- |
| `detalhamento_empresas` | Exportação atual do Somaoffice (Detalhamento de Empresas)             |
| `somaoffice_totais`     | Exportação com os totais mensais (coluna `Date - Mês`, com o nome do mês) |

**O que ele faz**

1. Marca todas as empresas do detalhamento (com ou sem primeiro cash-in) com o mês e o ano da data de referência: **ontem**, pois o Somaoffice exporta em d-1 (em 01/12 os dados entram como novembro; dezembro só a partir de 02/12). O "hoje" é o de Brasília.
2. Troca no banco as linhas do mês/ano de referência pelas novas. Rodar várias vezes no mesmo mês substitui o mês, sem duplicar. O resto do histórico não é tocado.
3. Nos totais, converte o nome do mês em data e substitui os registros do ano de referência, preservando os anos anteriores.

As visões por empresa e por grupo (`Somaoffice_Tempo_Empresas` e `Somaoffice_Tempo_Grupos`) não são mais geradas: são views do banco, sempre atualizadas.

**Resposta**

| Status | Quando                | Corpo (JSON)                                          |
| ------ | --------------------- | ----------------------------------------------------- |
| 200    | Atualização gravada   | `carga_id`, `referencia`, `linhas_tempo`, `linhas_totais` |
| 401/503/422/500 | Veja acima   | JSON com `detail`                                     |

**Exemplo**

```bash
curl -X POST http://localhost:8000/somaoffice_tempo \
  -H "X-API-Key: $API_KEY" \
  -F detalhamento_empresas=@Detalhamento_Empresas.xlsx \
  -F somaoffice_totais=@Somaoffice_Totais.xlsx
```

---

### `GET /exportar` e `GET /exportar/{arquivo}`

Para quem ainda trabalha em planilha. Cada aba das planilhas antigas é um `.csv` baixado numa requisição separada, para não estourar o limite de transferência do Render:

- `GET /exportar` devolve a lista JSON `[{"arquivo": "export.csv", "linhas": 1234}, ...]`.
- `GET /exportar/{arquivo}` baixa um deles: `somaoffice_passado.csv` (com a coluna `excluido_em`), `export.csv`, `somaoffice_tempo_empresas.csv`, `somaoffice_tempo_grupos.csv` ou `somaoffice_tempo_total.csv`. Arquivo desconhecido responde 404.

Os nomes de colunas são os das planilhas antigas. O formato é o do Excel pt-BR (`;` como separador, `,` como decimal, UTF-8 com BOM), o mesmo aceito nos uploads. O servidor lê o banco em blocos e envia em streaming; com `Accept-Encoding: gzip` (o navegador e o `curl --compressed` enviam) a resposta vai comprimida.

---

## Banco de dados

Tudo fica no schema `marketing_share` (fora do `public`, para não aparecer na Data API do Supabase). Veja [schema.sql](schema.sql).

| Objeto | O que é |
| ------ | ------- |
| `somaoffice` | Uma linha por CNPJ (era a `Somaoffice_Passado`). `excluido_em` e `carga_exclusao` marcam quem saiu do Somaoffice |
| `unidades_municipios` | A aba `Unidades` |
| `somaoffice_tempo` | A aba `Export`: uma foto por mês |
| `tempo_totais` | A aba `Somaoffice_Tempo_Total`: uma linha por mês |
| `cargas` | Histórico das atualizações gravadas |
| `vw_somaoffice_passado`, `vw_somaoffice_excluidos`, `vw_somaoffice_tempo`, `vw_somaoffice_tempo_empresas`, `vw_somaoffice_tempo_grupos`, `vw_somaoffice_tempo_total` | Views com os nomes de colunas das planilhas antigas. **É daqui que o Power BI lê** |

Os valores numéricos são `double precision`, como já eram nas planilhas.

### Configurar o banco (uma vez)

1. Crie o projeto no Supabase (região **São Paulo**, plano pago para ter backups) e ative MFA para todos os membros da organização.
2. No SQL Editor, rode o conteúdo de [schema.sql](schema.sql). Depois defina a senha do usuário do Power BI (não vai no arquivo):
   ```sql
   alter role powerbi_leitura with login password '<senha-forte>';
   ```
3. Em *Project Settings → API*, **desligue a Data API** (a API da Fortespay e o Power BI conectam direto no Postgres).
4. Em *Database → Network Restrictions*, libere só o IP do servidor da API (e o do gateway do Power BI, se houver). Exija SSL.
5. Copie `.env.example` para `.env` e preencha `DATABASE_URL` (usuário `postgres`, `sslmode=require`) e `API_KEY`. Nunca versione o `.env`.
6. Rode o *Security Advisor* do painel e confirme que não há tabela exposta.

### Importar as planilhas atuais (uma vez)

Exporte do Google Sheets as planilhas atuais (`.xlsx`) e rode primeiro com `--dry-run`, que faz tudo e desfaz no final, só mostrando avisos e contagens:

```bash
uv run python migrar_planilhas.py --dry-run \
  --passado Somaoffice_Passado.xlsx \
  --unidades Unidades.xlsx \
  --tempo Somaoffice_Tempo.xlsx        # abas Export e Somaoffice_Tempo_Total

uv run python migrar_planilhas.py ...  # o mesmo comando, sem --dry-run
```

O script converte textos como `R$ 1.060` em número, avisa sobre linhas sem CNPJ válido e recusa rodar sobre tabelas que já têm dados (use `--substituir` para apagá-las). Na primeira atualização depois da migração, clientes que já estavam parados na planilha (e que o Somaoffice não traz mais) aparecem **uma vez** na lista de exclusões para você confirmar.

### Power BI

Conecte em *PostgreSQL* com o host do Supabase, banco `postgres`, usuário `powerbi_leitura` e escolha as views `vw_*` do schema `marketing_share`. Esse usuário só enxerga as views.

## Como rodar

Requer Python 3.13+ e [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run uvicorn main_fastapi:app --reload
```

A API sobe em `http://localhost:8000`. A documentação interativa (Swagger) fica em `http://localhost:8000/docs`; para testar um endpoint por lá, preencha o campo `x-api-key` dele.

## Frontend

Em [frontend/](frontend/) há um site em React (Vite) para usar a API sem `curl`. Digite a chave de acesso (ela fica só na sessão da aba), solte os `.xlsx` e `.csv` de uma vez, o site identifica cada arquivo pelo nome (dá para corrigir o tipo num seletor) e envia para os endpoints que estiverem completos. O `Detalhamento_Empresas` é reaproveitado nos dois. A planilha de **Unidades e Municípios** é opcional: o card do `/somaoffice_update` avisa disso, ela vai junto com os outros três arquivos e **substitui a lista inteira** no banco, então envie só quando a lista mudar. Quando a API pede confirmação de exclusões, o site mostra a lista e um botão para confirmar. O link **Baixar dados atuais** chama o `/exportar`.

**Rodar localmente** (em dois terminais):

```bash
# 1. API
uv run uvicorn main_fastapi:app --reload

# 2. Frontend (http://localhost:5173)
cd frontend
npm install
npm run dev
```

Em desenvolvimento o Vite repassa as chamadas para a API em `localhost:8000`, então não precisa configurar nada.

**Deploy (Vercel para o site, Render para a API):**

| Onde   | Configuração                                                                                                   |
| ------ | -------------------------------------------------------------------------------------------------------------- |
| Vercel | Importar este repositório com **Root Directory** = `frontend`. Variável `VITE_API_URL` = endereço da API no Render (ex.: `https://sua-api.onrender.com`, sem barra no final). Mudou a URL da API? Faça um novo deploy. **Não** coloque a chave de acesso aqui: tudo que está no site é público. |
| Render | Variáveis `DATABASE_URL`, `API_KEY` e `CORS_ORIGINS` (endereço do site, vários separados por vírgula e **sem espaços**, ex.: `https://seu-site.vercel.app,http://localhost:5173`). Opcional: em *Build Filters → Ignored Paths*, `frontend/**`. |

Sem `CORS_ORIGINS`, a API só aceita chamadas de `http://localhost:5173`.

## Estrutura do projeto

| Arquivo               | Conteúdo                                                                         |
| --------------------- | -------------------------------------------------------------------------------- |
| `main_fastapi.py`     | Endpoints, CORS, chave de acesso, leitura dos uploads e exportação               |
| `functions.py`        | Regras de negócio: limpeza, cruzamento das bases, atualização e detecção dos clientes excluídos |
| `db.py`               | Conexão com o Postgres, leitura e gravação transacional, conversão de valores    |
| `schema.sql`          | Tabelas, views e usuário de leitura do Power BI                                  |
| `migrar_planilhas.py` | Importação única das planilhas atuais para o banco                               |
| `.env.example`        | Modelo das variáveis de ambiente                                                 |
| `frontend/`           | Site em React (Vite) para enviar as planilhas                                    |
| `pyproject.toml`      | Dependências e versão do Python                                                  |
| `uv.lock`             | Versões travadas das dependências                                                |
| `LICENSE`             | Licença do projeto                                                               |

## Observações

- Os CNPJs são lidos como texto para não perder zeros à esquerda.
- As planilhas (`.xlsx` e `.csv`) não ficam no repositório: você envia os exports a cada chamada, e o histórico vem do banco.
