"""Importação única das planilhas atuais (Google Sheets exportadas como .xlsx ou .csv) para o Postgres.

Antes: aplique o schema.sql e configure a DATABASE_URL no .env.

Exemplo (primeiro com --dry-run: faz tudo e desfaz no final, só para ver os avisos e as contagens):
    uv run python migrar_planilhas.py --dry-run \
        --passado Somaoffice_Passado.xlsx --unidades Unidades.xlsx --tempo Somaoffice_Tempo.xlsx
"""
import argparse
import sys

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import text

import db


class _DesfazerTudo(Exception):
    """Usada no --dry-run para sair da transação sem gravar."""


def ler(caminho : str, aba = 0, **kwargs):
    # Mesmos formatos aceitos pela API: .xlsx dos exports e .csv no padrão do Excel pt-BR.
    if caminho.lower().endswith(".csv"):
        return pd.read_csv(caminho, sep=";", decimal=",", encoding="utf-8-sig", **kwargs)

    return pd.read_excel(caminho, sheet_name=aba, engine="calamine", **kwargs)


def conferir_colunas(df : pd.DataFrame, esperadas, nome : str, ignorar = (), aceitar_extras : bool = False):
    faltando = [c for c in esperadas if c not in df.columns]

    if faltando:
        sys.exit(f"[{nome}] faltam colunas: {faltando}. Colunas encontradas: {list(df.columns)}")

    extras = [c for c in df.columns if c not in esperadas and c not in ignorar]

    if extras and not aceitar_extras:
        sys.exit(f"[{nome}] colunas que não existem no banco: {extras}. Elas seriam perdidas; "
                 f"confira e use --ignorar-colunas-extras se for isso mesmo.")


def preparar_passado(df : pd.DataFrame, aceitar_extras : bool):
    conferir_colunas(df, db.COLS_SOMAOFFICE, "Somaoffice_Passado", aceitar_extras=aceitar_extras)

    df = df[list(db.COLS_SOMAOFFICE)]

    df, ignorados = db.separar_cnpj_valido(df)

    if ignorados:
        print(f"  AVISO: {len(ignorados)} linha(s) sem CNPJ válido de 14 caracteres NÃO serão migradas, por exemplo:")
        for linha in ignorados[:10]:
            print(f"    {linha}")

    repetidos = int(df['CNPJ'].duplicated().sum())

    if repetidos:
        print(f"  AVISO: {repetidos} CNPJ(s) repetido(s); fica a primeira linha de cada um.")
        df = df.drop_duplicates('CNPJ')

    df['Cliente Fortes?'] = pd.to_numeric(df['Cliente Fortes?'], errors='raise')

    return df


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--passado", help="Somaoffice_Passado (.xlsx ou .csv)")
    parser.add_argument("--unidades", help="Planilha de unidades e municípios (aba 'Unidades')")
    parser.add_argument("--tempo", help="Planilha de tempo (aba 'Export' e, se não houver --tempo-total, também 'Somaoffice_Tempo_Total')")
    parser.add_argument("--tempo-total", help="Somaoffice_Tempo_Total, se estiver em outro arquivo")
    parser.add_argument("--substituir", action="store_true", help="Apaga os dados que já estão no banco antes de importar")
    parser.add_argument("--ignorar-colunas-extras", action="store_true", help="Segue mesmo se as planilhas tiverem colunas desconhecidas")
    parser.add_argument("--dry-run", action="store_true", help="Faz tudo e desfaz no final")
    args = parser.parse_args()

    if not any([args.passado, args.unidades, args.tempo, args.tempo_total]):
        parser.error("informe ao menos um arquivo para importar")

    load_dotenv()

    # Lê e valida tudo antes de abrir a transação.
    passado = unidades = tempo = totais = None

    if args.passado:
        print(f"Lendo {args.passado}...")
        passado = preparar_passado(ler(args.passado, 0, dtype={'CNPJ': str}), args.ignorar_colunas_extras)

    if args.unidades:
        print(f"Lendo {args.unidades}...")
        unidades = ler(args.unidades, 'Unidades')

    if args.tempo:
        print(f"Lendo {args.tempo} (aba Export)...")
        tempo = ler(args.tempo, 'Export', dtype={'cnpj': str})
        # 'Grupo Empresarial' é uma coluna antiga, sempre vazia, que a API já descartava.
        conferir_colunas(tempo, db.COLS_TEMPO, "Export", ignorar=('Grupo Empresarial',), aceitar_extras=args.ignorar_colunas_extras)
        tempo = db.tipar_tempo(tempo)

    arquivo_totais = args.tempo_total or args.tempo

    if arquivo_totais:
        print(f"Lendo {arquivo_totais} (aba Somaoffice_Tempo_Total)...")
        totais = ler(arquivo_totais, 'Somaoffice_Tempo_Total')
        conferir_colunas(totais, db.COLS_TOTAIS, "Somaoffice_Tempo_Total", aceitar_extras=args.ignorar_colunas_extras)
        totais = db.tipar_totais(totais)

    try:
        with db.transacao() as conn:
            antes = db.contar_linhas(conn)
            print(f"\nNo banco antes: {antes}")

            tabelas = {"somaoffice": passado, "unidades_municipios": unidades, "somaoffice_tempo": tempo, "tempo_totais": totais}
            ocupadas = [t for t, df in tabelas.items() if df is not None and antes[t] > 0]

            if ocupadas and not args.substituir:
                sys.exit(f"As tabelas {ocupadas} já têm dados. Use --substituir para apagá-los e importar de novo.")

            carga_id = db.registrar_carga(conn, "migracao", [{"arquivo": a} for a in (args.passado, args.unidades, args.tempo, args.tempo_total) if a])

            for tabela in ocupadas:
                conn.execute(text(f"delete from {db.SCHEMA}.{tabela}"))

            if passado is not None:
                db.inserir(conn, f"{db.SCHEMA}.somaoffice", passado, db.COLS_SOMAOFFICE)

            if unidades is not None:
                db.gravar_unidades(conn, unidades)

            if tempo is not None:
                db.inserir(conn, f"{db.SCHEMA}.somaoffice_tempo", tempo, db.COLS_TEMPO)

            if totais is not None:
                db.inserir(conn, f"{db.SCHEMA}.tempo_totais", totais, db.COLS_TOTAIS)

            depois = db.contar_linhas(conn)
            db.finalizar_carga(conn, carga_id, {"antes": antes, "depois": depois})
            print(f"No banco depois: {depois}")

            if args.dry_run:
                raise _DesfazerTudo()

    except _DesfazerTudo:
        print("\n--dry-run: nada foi gravado.")
        return

    print("\nImportação concluída.")


if __name__ == "__main__":
    main()
