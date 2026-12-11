-- Schema do Marketing Share no Postgres (Supabase).
-- Pode ser executado de novo sem efeito colateral (create ... if not exists / create or replace).
-- Execute como o dono do banco (no Supabase, o usuário "postgres"), que é o mesmo usuário da DATABASE_URL da API.
--
-- Tudo fica no schema "marketing_share", fora do "public", para não aparecer na Data API do Supabase.
-- Os dashboards (Power BI) leem só as views "vw_*", com nomes de colunas iguais aos das planilhas antigas.

create schema if not exists marketing_share;

-- Ninguém além do dono enxerga o schema. O Supabase cria as roles anon/authenticated; no Postgres puro elas não existem.
revoke all on schema marketing_share from public;
do $$
begin
    if exists (select 1 from pg_roles where rolname = 'anon') then
        revoke all on schema marketing_share from anon;
    end if;
    if exists (select 1 from pg_roles where rolname = 'authenticated') then
        revoke all on schema marketing_share from authenticated;
    end if;
end $$;


-- ---------------------------------------------------------------------------
-- Tabelas
-- ---------------------------------------------------------------------------

-- Uma linha por carga gravada com sucesso (histórico de quem atualizou o quê e quando).
create table if not exists marketing_share.cargas (
    id          bigint generated always as identity primary key,
    tipo        text        not null check (tipo in ('somaoffice_update', 'somaoffice_tempo', 'migracao')),
    criado_em   timestamptz not null default now(),
    arquivos    jsonb       not null default '[]'::jsonb,
    resumo      jsonb       not null default '{}'::jsonb
);

-- Equivale à planilha Somaoffice_Passado: uma linha por CNPJ.
-- Quem deixa de aparecer no Somaoffice não é apagado: ganha excluido_em (e a carga que detectou isso).
create table if not exists marketing_share.somaoffice (
    cnpj               text primary key check (cnpj ~ '^[0-9A-Z]{14}$'),
    funil              text,
    grupo_empresarial  text,
    nome_empresa       text,
    municipio          text,
    nome_representante text,
    uf                 text,
    cliente_fortes     smallint,
    excluido_em        timestamptz,
    carga_exclusao     bigint references marketing_share.cargas (id),
    atualizado_em      timestamptz not null default now()
);
create index if not exists somaoffice_grupo_idx on marketing_share.somaoffice (grupo_empresarial);

-- Equivale à aba Unidades da planilha de unidades e municípios.
create table if not exists marketing_share.unidades_municipios (
    cidade  text not null,
    uf      text not null,
    unidade text,
    primary key (cidade, uf)
);

-- Equivale à aba Export da planilha de tempo: uma foto por mês, com empresas e totais de grupo misturados.
-- Sem chave por CNPJ de propósito: as linhas de total de grupo têm cnpj nulo ou 'Total'.
create table if not exists marketing_share.somaoffice_tempo (
    id              bigint generated always as identity primary key,
    grupo           text,
    nome_empresa    text,
    cnpj            text,
    empresas        bigint,
    prim_cashin     timestamp,
    faturamento     double precision,
    emp_cash_in     double precision,
    fat_empresa     double precision,
    contas_cad      double precision,
    c_cash_in       double precision,
    fat_conta       double precision,
    novas_contas    double precision,
    volume_cash_in  double precision,
    cliente_se      double precision,
    vol_se          double precision,
    inadimp         double precision,
    custos_onboard  double precision,
    mes             smallint not null check (mes between 1 and 12),
    ano             smallint not null
);
create index if not exists somaoffice_tempo_ano_mes_idx on marketing_share.somaoffice_tempo (ano, mes);

-- Equivale à aba Somaoffice_Tempo_Total: uma linha por mês.
create table if not exists marketing_share.tempo_totais (
    data               date primary key,
    faturamento        double precision,
    empresas_cash_in   double precision,
    fat_empresa        double precision,
    contas_cad         double precision,
    contas_cashin      double precision,
    contas_cashin_60d  double precision,
    fat_conta          double precision,
    novas_contas       double precision,
    volume_cash_in     double precision,
    contas_se          double precision,
    vol_se             double precision,
    inadimplencia      double precision,
    custos_onboarding  double precision
);

-- Segunda camada de proteção: sem políticas, só o dono das tabelas (a API) consegue ler e gravar.
alter table marketing_share.cargas              enable row level security;
alter table marketing_share.somaoffice          enable row level security;
alter table marketing_share.unidades_municipios enable row level security;
alter table marketing_share.somaoffice_tempo    enable row level security;
alter table marketing_share.tempo_totais        enable row level security;


-- ---------------------------------------------------------------------------
-- Views para leitura (Power BI e exportação). Mantêm os nomes de colunas das planilhas antigas.
-- Rodam com os privilégios do dono, então o usuário de leitura não precisa de acesso às tabelas.
-- ---------------------------------------------------------------------------

create or replace view marketing_share.vw_somaoffice_passado as
select cnpj               as "CNPJ",
       funil              as "Funil",
       grupo_empresarial,
       nome_empresa,
       municipio          as "Município",
       nome_representante as "Nome Representante",
       uf                 as "UF",
       cliente_fortes     as "Cliente Fortes?",
       excluido_em
from marketing_share.somaoffice;

create or replace view marketing_share.vw_somaoffice_excluidos as
select cnpj               as "CNPJ",
       nome_empresa,
       grupo_empresarial,
       excluido_em,
       carga_exclusao
from marketing_share.somaoffice
where excluido_em is not null;

create or replace view marketing_share.vw_somaoffice_tempo as
select grupo              as "Grupo",
       nome_empresa,
       cnpj,
       empresas           as "Empresas",
       prim_cashin        as "Prim cashin",
       faturamento        as "Faturamento",
       emp_cash_in        as "Emp. Cash-in",
       fat_empresa        as "Fat. /Empresa",
       contas_cad         as "Contas Cad.",
       c_cash_in          as "C. Cash-in",
       fat_conta          as "Fat./conta",
       novas_contas       as "Novas contas",
       volume_cash_in     as "Volume Cash-in",
       cliente_se         as "Cliente SE",
       vol_se             as "Vol SE",
       inadimp            as "Inadimp.",
       custos_onboard     as "Custos Onboard.",
       mes                as "Mês",
       ano                as "Ano"
from marketing_share.somaoffice_tempo;

-- Mesmo filtro e mesmas colunas de update_somaoffice_tempo (aba Somaoffice_Tempo_Empresas).
create or replace view marketing_share.vw_somaoffice_tempo_empresas as
select nome_empresa,
       cnpj,
       faturamento        as "Faturamento",
       contas_cad         as "Contas Cad.",
       c_cash_in          as "C. Cash-in",
       novas_contas       as "Novas contas",
       volume_cash_in     as "Volume Cash-in",
       cliente_se         as "Cliente SE",
       vol_se             as "Vol SE",
       inadimp            as "Inadimp.",
       custos_onboard     as "Custos Onboard.",
       mes                as "Mês",
       ano                as "Ano"
from marketing_share.somaoffice_tempo
where cnpj is not null and cnpj <> 'Total';

-- Mesmo filtro e mesmas colunas de update_somaoffice_tempo (aba Somaoffice_Tempo_Grupos).
create or replace view marketing_share.vw_somaoffice_tempo_grupos as
select grupo              as "Grupo",
       faturamento        as "Faturamento",
       emp_cash_in        as "Emp. Cash-in",
       contas_cad         as "Contas Cad.",
       c_cash_in          as "C. Cash-in",
       novas_contas       as "Novas contas",
       volume_cash_in     as "Volume Cash-in",
       cliente_se         as "Cliente SE",
       vol_se             as "Vol SE",
       inadimp            as "Inadimp.",
       custos_onboard     as "Custos Onboard.",
       mes                as "Mês",
       ano                as "Ano"
from marketing_share.somaoffice_tempo
where nome_empresa = 'Total' and cnpj = 'Total';

create or replace view marketing_share.vw_somaoffice_tempo_total as
select data               as "Data",
       faturamento        as "Faturamento",
       empresas_cash_in   as "Empresas Cash-in",
       fat_empresa        as "Fat./Empresa",
       contas_cad         as "Contas Cad",
       contas_cashin      as "Contas Cashin",
       contas_cashin_60d  as "Contas Cashin 60d",
       fat_conta          as "Fat./conta",
       novas_contas       as "Novas Contas",
       volume_cash_in     as "Volume Cash-in",
       contas_se          as "Contas SE",
       vol_se             as "Vol SE",
       inadimplencia      as "Inadimplencia",
       custos_onboarding  as "Custos Onboarding"
from marketing_share.tempo_totais;


-- ---------------------------------------------------------------------------
-- Usuário só de leitura para o Power BI: enxerga apenas as views.
-- A senha NÃO vai neste arquivo. Depois de rodar o schema, defina-a uma vez, no SQL Editor:
--     alter role powerbi_leitura with login password '<senha-forte>';
-- ---------------------------------------------------------------------------

do $$
begin
    if not exists (select 1 from pg_roles where rolname = 'powerbi_leitura') then
        create role powerbi_leitura nologin;
    end if;
end $$;

grant usage on schema marketing_share to powerbi_leitura;
grant select on
    marketing_share.vw_somaoffice_passado,
    marketing_share.vw_somaoffice_excluidos,
    marketing_share.vw_somaoffice_tempo,
    marketing_share.vw_somaoffice_tempo_empresas,
    marketing_share.vw_somaoffice_tempo_grupos,
    marketing_share.vw_somaoffice_tempo_total
to powerbi_leitura;
