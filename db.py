"""Acesso ao Postgres (Supabase): leitura e gravação dos dados que antes ficavam nas planilhas.

As leituras devolvem DataFrames com os mesmos nomes de colunas das planilhas antigas, então as funções de
functions.py continuam funcionando sem mudança. As gravações só tocam no que a atualização muda.
"""
import json
import os
import re
from contextlib import contextmanager
from functools import lru_cache

import numpy as np
import pandas as pd
from sqlalchemy import create_engine, text

SCHEMA = "marketing_share"

# Evita duas atualizações simultâneas lerem o mesmo estado e uma sobrescrever a outra.
LOCK_ID = 7_301_001

# CNPJ válido: 14 caracteres. Desde 2026 a Receita emite CNPJs com letras, por isso A-Z.
CNPJ_VALIDO = r"[0-9A-Z]{14}"

# Nome na planilha -> coluna no banco.
COLS_SOMAOFFICE = {
    'CNPJ': 'cnpj', 'Funil': 'funil', 'grupo_empresarial': 'grupo_empresarial', 'nome_empresa': 'nome_empresa',
    'Município': 'municipio', 'Nome Representante': 'nome_representante', 'UF': 'uf', 'Cliente Fortes?': 'cliente_fortes',
}

COLS_UNIDADES = {'CIDADE': 'cidade', 'UF': 'uf', 'UNIDADE': 'unidade'}

COLS_TEMPO = {
    'Grupo': 'grupo', 'nome_empresa': 'nome_empresa', 'cnpj': 'cnpj', 'Empresas': 'empresas', 'Prim cashin': 'prim_cashin',
    'Faturamento': 'faturamento', 'Emp. Cash-in': 'emp_cash_in', 'Fat. /Empresa': 'fat_empresa', 'Contas Cad.': 'contas_cad',
    'C. Cash-in': 'c_cash_in', 'Fat./conta': 'fat_conta', 'Novas contas': 'novas_contas', 'Volume Cash-in': 'volume_cash_in',
    'Cliente SE': 'cliente_se', 'Vol SE': 'vol_se', 'Inadimp.': 'inadimp', 'Custos Onboard.': 'custos_onboard',
    'Mês': 'mes', 'Ano': 'ano',
}

COLS_TOTAIS = {
    'Data': 'data', 'Faturamento': 'faturamento', 'Empresas Cash-in': 'empresas_cash_in', 'Fat./Empresa': 'fat_empresa',
    'Contas Cad': 'contas_cad', 'Contas Cashin': 'contas_cashin', 'Contas Cashin 60d': 'contas_cashin_60d',
    'Fat./conta': 'fat_conta', 'Novas Contas': 'novas_contas', 'Volume Cash-in': 'volume_cash_in', 'Contas SE': 'contas_se',
    'Vol SE': 'vol_se', 'Inadimplencia': 'inadimplencia', 'Custos Onboarding': 'custos_onboarding',
}

# Colunas numéricas (double precision). O histórico das planilhas guarda algumas como texto: "R$ 1.060".
METRICAS_TEMPO = [c for c in COLS_TEMPO if c not in ('Grupo', 'nome_empresa', 'cnpj', 'Empresas', 'Prim cashin', 'Mês', 'Ano')]
METRICAS_TOTAIS = [c for c in COLS_TOTAIS if c != 'Data']

# Arquivo baixado em GET /exportar/{arquivo} -> view de onde ele sai (um .csv por aba das planilhas antigas).
ARQUIVOS_EXPORTACAO = {
    'somaoffice_passado.csv': 'vw_somaoffice_passado',
    'export.csv': 'vw_somaoffice_tempo',
    'somaoffice_tempo_empresas.csv': 'vw_somaoffice_tempo_empresas',
    'somaoffice_tempo_grupos.csv': 'vw_somaoffice_tempo_grupos',
    'somaoffice_tempo_total.csv': 'vw_somaoffice_tempo_total',
}


class ErroDeEntrada(ValueError):
    """Problema nos arquivos enviados (e não no servidor): a API responde 422."""


@lru_cache(maxsize=1)
def get_engine():
    url = os.getenv("DATABASE_URL")

    if not url:
        raise RuntimeError("DATABASE_URL não configurada.")

    # O Supabase entrega postgresql://; o SQLAlchemy precisa do driver no esquema.
    url = re.sub(r"^postgres(ql)?://", "postgresql+psycopg://", url)

    # prepare_threshold=None: o pooler do Supabase em modo transaction não aceita prepared statements.
    return create_engine(url, pool_pre_ping=True, pool_size=2, max_overflow=2, connect_args={"prepare_threshold": None})


@contextmanager
def transacao():
    """Conexão dentro de uma transação, com trava global de escrita. Se algo falhar, nada é gravado."""
    with get_engine().begin() as conn:
        conn.execute(text("select pg_advisory_xact_lock(:k)"), {"k": LOCK_ID})

        yield conn


@contextmanager
def leitura():
    with get_engine().connect() as conn:
        yield conn


# ---------------------------------------------------------------------------
# Conversões
# ---------------------------------------------------------------------------

def para_numero(valor):
    """Número de uma célula: aceita número, vazio e texto no padrão pt-BR ("R$ 1.060", "R$ 66,71")."""
    if valor is None or valor is pd.NA or valor is pd.NaT:
        return np.nan

    if isinstance(valor, (int, float, np.integer, np.floating)) and not isinstance(valor, bool):
        return float(valor)

    s = str(valor).replace("R$", "").replace(" ", "").replace(" ", "")

    if s == "":
        return np.nan

    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")

    try:
        return float(s)
    except ValueError:
        raise ErroDeEntrada(f"Valor numérico inválido: {valor!r}")


def para_data(serie : pd.Series):
    if pd.api.types.is_datetime64_any_dtype(serie):
        return serie

    try:
        return pd.to_datetime(serie, format="ISO8601")
    except (ValueError, TypeError):
        convertida = pd.to_datetime(serie, dayfirst=True, errors="coerce")

        perdidas = convertida.isna() & serie.notna()

        if perdidas.any():
            raise ErroDeEntrada(f"{int(perdidas.sum())} data(s) inválida(s), por exemplo: {serie[perdidas].head(3).tolist()}")

        return convertida


def separar_cnpj_valido(df : pd.DataFrame):
    """Separa as linhas com CNPJ de 14 caracteres das demais (CNPJ vazio, "Total" etc.).

    CNPJ é a chave da tabela, então linhas sem ele não podem ser gravadas. Devolve o DataFrame só com as válidas
    (CNPJ sem espaços e em maiúsculas) e a lista das ignoradas, para a API mostrar ao usuário.
    """
    cnpj = df['CNPJ'].astype("string").str.strip().str.upper()

    valido = cnpj.str.fullmatch(CNPJ_VALIDO).fillna(False).astype(bool)

    validos = df[valido].copy()
    validos['CNPJ'] = cnpj[valido].astype(str)

    nomes = df['nome_empresa'] if 'nome_empresa' in df.columns else pd.Series(None, index=df.index)

    ignorados = [{"cnpj": None if pd.isna(c) else str(c), "nome_empresa": None if pd.isna(n) else str(n)}
                 for c, n in zip(df.loc[~valido, 'CNPJ'], nomes[~valido])]

    return validos.reset_index(drop=True), ignorados


def registros(df : pd.DataFrame):
    """DataFrame -> lista de dicts com tipos nativos do Python e None no lugar de NaN/NaT (o psycopg não adapta numpy)."""
    dados = df.astype(object).where(df.notna(), None).to_dict("records")

    # pd.Timestamp -> datetime do Python. Feito depois do to_dict porque, numa coluna, o pandas reconverteria para Timestamp.
    for coluna in df.select_dtypes(include=["datetime", "datetimetz"]).columns:
        for linha in dados:
            if linha[coluna] is not None:
                linha[coluna] = linha[coluna].to_pydatetime()

    return dados


def inserir(conn, destino : str, df : pd.DataFrame, mapa : dict[str, str]):
    if df.empty:
        return

    colunas = list(mapa.values())

    dados = registros(df.rename(columns=mapa)[colunas])

    sql = f"insert into {destino} ({', '.join(colunas)}) values ({', '.join(':' + c for c in colunas)})"

    conn.execute(text(sql), dados)


# ---------------------------------------------------------------------------
# Leitura (DataFrames com os nomes de colunas das planilhas)
# ---------------------------------------------------------------------------

def _ler(conn, tabela : str, mapa : dict[str, str], ordem : str):
    colunas = ", ".join(f'{coluna} as "{nome}"' for nome, coluna in mapa.items())

    return pd.read_sql(text(f"select {colunas} from {SCHEMA}.{tabela} order by {ordem}"), conn)


def ler_somaoffice(conn):
    return _ler(conn, "somaoffice", COLS_SOMAOFFICE, "cnpj")


def ler_cnpjs_excluidos(conn):
    linhas = conn.execute(text(f"select cnpj from {SCHEMA}.somaoffice where excluido_em is not null")).all()

    return {linha.cnpj for linha in linhas}


def ler_unidades(conn):
    return _ler(conn, "unidades_municipios", COLS_UNIDADES, "uf, cidade")


def ler_tempo(conn):
    df = _ler(conn, "somaoffice_tempo", COLS_TEMPO, "id")

    # Coluna antiga, sempre vazia, que update_somaoffice_tempo ainda descarta.
    df['Grupo Empresarial'] = np.nan

    return df


def ler_tempo_totais(conn):
    df = _ler(conn, "tempo_totais", COLS_TOTAIS, "data")

    # O banco devolve date (object); update_somaoffice_tempo_totais espera datetime.
    df['Data'] = pd.to_datetime(df['Data'])

    return df


def ler_view_em_partes(conn, nome : str, tamanho : int = 20_000):
    """Lê a view em blocos de `tamanho` linhas, com cursor no servidor: a view nunca fica inteira na memória."""
    streaming = conn.execution_options(stream_results=True)

    return pd.read_sql(text(f"select * from {SCHEMA}.{nome}"), streaming, chunksize=tamanho)


def contar_linhas_view(conn, nome : str):
    return conn.execute(text(f"select count(*) from {SCHEMA}.{nome}")).scalar_one()


def contar_linhas(conn):
    tabelas = ("somaoffice", "unidades_municipios", "somaoffice_tempo", "tempo_totais", "cargas")

    return {t: conn.execute(text(f"select count(*) from {SCHEMA}.{t}")).scalar_one() for t in tabelas}


# ---------------------------------------------------------------------------
# Gravação (sempre dentro de transacao())
# ---------------------------------------------------------------------------

def registrar_carga(conn, tipo : str, arquivos : list[dict]):
    sql = f"insert into {SCHEMA}.cargas (tipo, arquivos) values (:tipo, cast(:arquivos as jsonb)) returning id"

    return conn.execute(text(sql), {"tipo": tipo, "arquivos": json.dumps(arquivos, ensure_ascii=False)}).scalar_one()


def finalizar_carga(conn, carga_id : int, resumo : dict):
    sql = f"update {SCHEMA}.cargas set resumo = cast(:resumo as jsonb) where id = :id"

    conn.execute(text(sql), {"id": carga_id, "resumo": json.dumps(resumo, ensure_ascii=False, default=str)})


_CRIAR_STG = """
create temp table _stg_somaoffice (
    cnpj text, funil text, grupo_empresarial text, nome_empresa text, municipio text,
    nome_representante text, uf text, cliente_fortes smallint, excluir boolean
) on commit drop
"""

# Só reescreve a linha se algo mudou. Quem sumiu do Somaoffice ganha excluido_em (mantendo a data da primeira vez);
# quem voltou a aparecer tem excluido_em e carga_exclusao limpos.
_UPSERT = f"""
insert into {SCHEMA}.somaoffice as t
    (cnpj, funil, grupo_empresarial, nome_empresa, municipio, nome_representante, uf, cliente_fortes, excluido_em, carga_exclusao)
select cnpj, funil, grupo_empresarial, nome_empresa, municipio, nome_representante, uf, cliente_fortes,
       case when excluir then now() end,
       case when excluir then cast(:carga as bigint) end
from _stg_somaoffice
on conflict (cnpj) do update set
    funil              = excluded.funil,
    grupo_empresarial  = excluded.grupo_empresarial,
    nome_empresa       = excluded.nome_empresa,
    municipio          = excluded.municipio,
    nome_representante = excluded.nome_representante,
    uf                 = excluded.uf,
    cliente_fortes     = excluded.cliente_fortes,
    excluido_em        = case when excluded.excluido_em is null then null else coalesce(t.excluido_em, excluded.excluido_em) end,
    carga_exclusao     = case when excluded.excluido_em is null then null else coalesce(t.carga_exclusao, excluded.carga_exclusao) end,
    atualizado_em      = now()
where (t.funil, t.grupo_empresarial, t.nome_empresa, t.municipio, t.nome_representante, t.uf, t.cliente_fortes,
       t.excluido_em is not null)
      is distinct from
      (excluded.funil, excluded.grupo_empresarial, excluded.nome_empresa, excluded.municipio, excluded.nome_representante,
       excluded.uf, excluded.cliente_fortes, excluded.excluido_em is not null)
returning cnpj, (xmax = 0) as inserido
"""


def gravar_somaoffice(conn, df : pd.DataFrame, excluidos : set[str], carga_id : int):
    """Upsert por CNPJ. Devolve (quantidade inserida, CNPJs que já existiam e foram alterados)."""
    stg = df.rename(columns=COLS_SOMAOFFICE)[list(COLS_SOMAOFFICE.values())].drop_duplicates('cnpj').copy()
    stg['excluir'] = stg['cnpj'].isin(excluidos)

    conn.execute(text(_CRIAR_STG))

    colunas = list(stg.columns)
    conn.execute(text(f"insert into _stg_somaoffice ({', '.join(colunas)}) values ({', '.join(':' + c for c in colunas)})"),
                 registros(stg))

    linhas = conn.execute(text(_UPSERT), {"carga": carga_id}).all()

    inseridos = sum(1 for linha in linhas if linha.inserido)
    alterados = {linha.cnpj for linha in linhas if not linha.inserido}

    return inseridos, alterados


def preparar_unidades(df : pd.DataFrame):
    """Valida a planilha de unidades e devolve só as colunas do banco."""
    faltando = [c for c in COLS_UNIDADES if c not in df.columns]

    if faltando:
        raise ErroDeEntrada(f"A planilha de unidades precisa das colunas {list(COLS_UNIDADES)}; faltando: {faltando}.")

    # Linha sem cidade ou UF nunca casa com nenhum cliente.
    df = df[list(COLS_UNIDADES)].dropna(subset=['CIDADE', 'UF'])

    repetidas = df[df.duplicated(['CIDADE', 'UF'], keep=False)]

    if not repetidas.empty:
        raise ErroDeEntrada(f"Unidades repetidas para a mesma cidade e UF: {repetidas[['CIDADE', 'UF']].drop_duplicates().head(5).values.tolist()}")

    return df.reset_index(drop=True)


def gravar_unidades(conn, df : pd.DataFrame):
    """Substitui a tabela inteira pela planilha enviada."""
    df = preparar_unidades(df)

    conn.execute(text(f"delete from {SCHEMA}.unidades_municipios"))

    inserir(conn, f"{SCHEMA}.unidades_municipios", df, COLS_UNIDADES)

    return len(df)


def tipar_tempo(df : pd.DataFrame):
    """Converte as colunas da aba Export para os tipos do banco (o histórico pode trazer números em texto)."""
    df = df[list(COLS_TEMPO)].copy()

    for coluna in METRICAS_TEMPO:
        df[coluna] = df[coluna].map(para_numero).astype(float)

    df['Prim cashin'] = para_data(df['Prim cashin'])

    for coluna in ('Empresas', 'Mês', 'Ano'):
        df[coluna] = pd.to_numeric(df[coluna]).astype("Int64")

    return df


def gravar_tempo(conn, df : pd.DataFrame, mes : int, ano : int):
    """Troca as linhas do mês/ano de referência pelas novas. O resto do histórico não é tocado."""
    novas = df[(df['Mês'] == mes) & (df['Ano'] == ano)]

    conn.execute(text(f"delete from {SCHEMA}.somaoffice_tempo where mes = :mes and ano = :ano"), {"mes": mes, "ano": ano})

    inserir(conn, f"{SCHEMA}.somaoffice_tempo", tipar_tempo(novas), COLS_TEMPO)

    return len(novas)


def tipar_totais(df : pd.DataFrame):
    df = df[list(COLS_TOTAIS)].copy()

    for coluna in METRICAS_TOTAIS:
        df[coluna] = df[coluna].map(para_numero).astype(float)

    df['Data'] = para_data(df['Data']).dt.date

    return df


def gravar_tempo_totais(conn, df : pd.DataFrame, ano : int):
    """Troca os meses do ano de referência (e posteriores) pelos novos. Anos anteriores não são tocados."""
    primeiro_dia = pd.Timestamp(year=ano, month=1, day=1)

    novas = df[pd.to_datetime(df['Data']) >= primeiro_dia]

    conn.execute(text(f"delete from {SCHEMA}.tempo_totais where data >= :dia"), {"dia": primeiro_dia.date()})

    inserir(conn, f"{SCHEMA}.tempo_totais", tipar_totais(novas), COLS_TOTAIS)

    return len(novas)
