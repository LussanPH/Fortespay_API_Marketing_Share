from fastapi import FastAPI, UploadFile, File, Form, Depends, Header, HTTPException
from fastapi.responses import StreamingResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from sqlalchemy import text
from functions import limpar_detalhamento_empresas, extrair_df_dados, update_somaoffice, update_somaoffice_tempo, update_somaoffice_tempo_totais, data_referencia
import db
import pandas as pd
import numpy as np
import os
import itertools
import json
import secrets
from datetime import timedelta
from contextlib import asynccontextmanager
from pyngrok import ngrok
from dotenv import load_dotenv
import logging

load_dotenv()

logger = logging.getLogger(__name__)


app = FastAPI()

origins = os.getenv("CORS_ORIGINS", "http://localhost:5173")

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins.split(","),
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],
)

# Os CSVs são texto repetitivo e encolhem bastante: é isso que reduz a transferência no Render.
app.add_middleware(GZipMiddleware, minimum_size=1000)

# CSV no padrão do Excel pt-BR: separador ";", decimal "," e UTF-8 com BOM (senão os acentos quebram).
CSV_SEP = ";"
CSV_DECIMAL = ","
BOM = "\ufeff"


def exigir_chave(x_api_key : str | None = Header(None)):
    # A API lê e grava dados sigilosos no banco: sem chave configurada no servidor, nada funciona (falha fechada).
    esperada = os.getenv("API_KEY")

    if not esperada:
        raise HTTPException(status_code=503, detail="API_KEY não configurada no servidor.")

    if not x_api_key or not secrets.compare_digest(x_api_key.encode(), esperada.encode()):
        raise HTTPException(status_code=401, detail="Chave de acesso inválida.")


def ler_planilha(upload : UploadFile, sheet_name = 0, **kwargs):
    # Os arquivos gerados pela API voltam como .csv; os exports externos continuam .xlsx.
    if (upload.filename or "").lower().endswith(".csv"):
        return pd.read_csv(upload.file, sep=CSV_SEP, decimal=CSV_DECIMAL, encoding="utf-8-sig", **kwargs)

    return pd.read_excel(upload.file, sheet_name=sheet_name, engine="calamine", **kwargs)


def ler_confirmacao(valor : str | None):
    """CNPJs que o usuário confirmou como excluídos: uma lista JSON, ex.: ["01298675000121", ...]."""
    if not valor:
        return set()

    try:
        lista = json.loads(valor)
    except json.JSONDecodeError:
        lista = None

    if not isinstance(lista, list) or not all(isinstance(cnpj, str) for cnpj in lista):
        raise db.ErroDeEntrada("confirmar_exclusoes deve ser uma lista JSON de CNPJs.")

    return set(lista)


def arquivos_da_carga(**uploads):
    return [{"campo": campo, "nome": upload.filename} for campo, upload in uploads.items() if upload is not None]


def sem_fuso(df : pd.DataFrame):
    # Datas com fuso viram horário de São Paulo sem fuso (o Excel não lida com fuso).
    df = df.copy()

    for coluna in df.columns:
        if isinstance(df[coluna].dtype, pd.DatetimeTZDtype):
            df[coluna] = df[coluna].dt.tz_convert("America/Sao_Paulo").dt.tz_localize(None)

    return df


def falha(e : Exception):
    # Erro de entrada vira 422 com a mensagem; qualquer outro vira 500 sem detalhes (a mensagem do banco pode trazer dados).
    if isinstance(e, HTTPException):
        return e

    if isinstance(e, db.ErroDeEntrada):
        return HTTPException(status_code=422, detail=str(e))

    logger.exception("Erro ao processar dados")

    return HTTPException(status_code=500, detail=f"Erro ao processar dados: {type(e).__name__}")


@app.post("/somaoffice_update", dependencies=[Depends(exigir_chave)])
async def somaoffice_update(detalhamento_empresas_somaoffice : UploadFile = File(...),
                            nectar_crm : UploadFile = File(...),
                            fortes_ag : UploadFile = File(...),
                            unidades_municipios : UploadFile | None = File(None),
                            confirmar_exclusoes : str | None = Form(None)):

    try:
        confirmadas = ler_confirmacao(confirmar_exclusoes)

        df_somaoffice = ler_planilha(detalhamento_empresas_somaoffice, dtype={'CNPJ':str})
        df_base_crm = ler_planilha(nectar_crm, dtype={'CNPJ':str})
        df_base_ag = ler_planilha(fortes_ag, dtype={'CNPJ':str})

        # A tabela de unidades fica no banco; só é reenviada quando muda.
        df_unidades_novas = None

        if unidades_municipios is not None:
            df_unidades_novas = db.preparar_unidades(ler_planilha(unidades_municipios, sheet_name='Unidades'))

        df_somaoffice = limpar_detalhamento_empresas(df_somaoffice)

        df_dados = extrair_df_dados(df_somaoffice, df_base_ag, df_base_crm)

        # CNPJ é a chave no banco: linhas sem CNPJ válido ficam de fora e voltam listadas na resposta.
        df_dados, ignorados = db.separar_cnpj_valido(df_dados)

        with db.transacao() as conn:
            df_somaoffice_passado = db.ler_somaoffice(conn)
            ja_excluidos = db.ler_cnpjs_excluidos(conn)
            df_unidades_municipios = df_unidades_novas if df_unidades_novas is not None else db.ler_unidades(conn)

            df_somaoffice_atualizado, df_excluidos = update_somaoffice(df_dados, df_somaoffice_passado, df_unidades_municipios)

            # Quem já estava marcado como excluído não pede confirmação de novo.
            sumidos = set(df_excluidos['CNPJ'])
            novos_excluidos = sumidos - ja_excluidos

            if novos_excluidos and confirmadas != novos_excluidos:
                # Nada foi gravado. O usuário confere a lista e reenvia os mesmos arquivos com a confirmação.
                lista = df_excluidos.loc[df_excluidos['CNPJ'].isin(novos_excluidos), ['CNPJ', 'nome_empresa', 'grupo_empresarial']]
                lista = lista.rename(columns={'CNPJ':'cnpj'}).sort_values('cnpj')

                return JSONResponse(status_code=409, content={
                    "mensagem": "Clientes deixaram de ser rastreados. Confirme para registrá-los como excluídos.",
                    "excluidos": db.registros(lista),
                    "ignorados": ignorados[:50],
                })

            reativados = set(df_dados['CNPJ']) & ja_excluidos

            carga_id = db.registrar_carga(conn, "somaoffice_update", arquivos_da_carga(
                detalhamento_empresas_somaoffice=detalhamento_empresas_somaoffice, nectar_crm=nectar_crm,
                fortes_ag=fortes_ag, unidades_municipios=unidades_municipios))

            if df_unidades_novas is not None:
                db.gravar_unidades(conn, df_unidades_novas)

            inseridos, alterados = db.gravar_somaoffice(conn, df_somaoffice_atualizado, sumidos, carga_id)

            resultado = {
                "inseridos": inseridos,
                "atualizados": len(alterados - novos_excluidos - reativados),
                "excluidos": len(novos_excluidos),
                "reativados": len(reativados),
                "total": len(df_somaoffice_atualizado),
                "ignorados": ignorados[:50],
                "total_ignorados": len(ignorados),
            }

            db.finalizar_carga(conn, carga_id, resultado)

        return {"carga_id": carga_id, **resultado}


    except Exception as e:
        raise falha(e)


@app.post('/somaoffice_tempo', dependencies=[Depends(exigir_chave)])
async def somaoffice_tempo(detalhamento_empresas : UploadFile = File(...),
                           somaoffice_totais : UploadFile = File(...)):

    try:
        df_somaoffice = ler_planilha(detalhamento_empresas, dtype={'cnpj':str})
        df_somaoffice_totais = ler_planilha(somaoffice_totais)

        df_somaoffice_limpo = limpar_detalhamento_empresas(df_somaoffice)

        # Uma única data para processar e gravar: virar a meia-noite no meio da requisição não pode separar as duas.
        referencia = data_referencia()
        hoje = referencia + timedelta(days=1)

        with db.transacao() as conn:
            df_somaoffice_tempo = db.ler_tempo(conn)
            df_tempo_totais = db.ler_tempo_totais(conn)

            _, _, df_somaoffice_tempo = update_somaoffice_tempo(df_somaoffice_limpo, df_somaoffice_tempo, hoje)

            df_tempo_totais = update_somaoffice_tempo_totais(df_somaoffice_totais, df_tempo_totais, hoje)

            carga_id = db.registrar_carga(conn, "somaoffice_tempo", arquivos_da_carga(
                detalhamento_empresas=detalhamento_empresas, somaoffice_totais=somaoffice_totais))

            resultado = {
                "referencia": referencia.isoformat(),
                "linhas_tempo": db.gravar_tempo(conn, df_somaoffice_tempo, referencia.month, referencia.year),
                "linhas_totais": db.gravar_tempo_totais(conn, df_tempo_totais, referencia.year),
            }

            db.finalizar_carga(conn, carga_id, resultado)

        return {"carga_id": carga_id, **resultado}


    except Exception as e:
        raise falha(e)


@app.get("/exportar", dependencies=[Depends(exigir_chave)])
def exportar():
    # Lista os arquivos disponíveis. Cada um é baixado separado em /exportar/{arquivo}, para a resposta ficar pequena.
    try:
        with db.leitura() as conn:
            return [{"arquivo": arquivo, "linhas": db.contar_linhas_view(conn, view)}
                    for arquivo, view in db.ARQUIVOS_EXPORTACAO.items()]


    except Exception as e:
        raise falha(e)


def gerar_csv(view : str):
    # Lê a view em blocos e emite cada um já em CSV: a memória não cresce com o tamanho da tabela.
    with db.leitura() as conn:
        primeira = True

        for parte in db.ler_view_em_partes(conn, view):
            csv = sem_fuso(parte).to_csv(sep=CSV_SEP, decimal=CSV_DECIMAL, index=False, header=primeira, lineterminator="\n")

            yield (BOM + csv if primeira else csv).encode("utf-8")

            primeira = False

        if primeira:
            # View vazia: só o cabeçalho.
            vazia = pd.read_sql(text(f"select * from {db.SCHEMA}.{view} limit 0"), conn)

            yield (BOM + vazia.to_csv(sep=CSV_SEP, index=False, lineterminator="\n")).encode("utf-8")


@app.get("/exportar/{arquivo}", dependencies=[Depends(exigir_chave)])
def exportar_arquivo(arquivo : str):
    view = db.ARQUIVOS_EXPORTACAO.get(arquivo)

    if view is None:
        raise HTTPException(status_code=404, detail=f"Arquivo desconhecido. Disponíveis: {', '.join(db.ARQUIVOS_EXPORTACAO)}.")

    try:
        partes = gerar_csv(view)

        # Puxa o primeiro bloco antes de responder: se o banco falhar, ainda dá para devolver um erro de verdade (500).
        primeiro = next(partes)

        return StreamingResponse(
            itertools.chain([primeiro], partes),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition":f'attachment; filename="{arquivo}"'}
        )


    except Exception as e:
        raise falha(e)
