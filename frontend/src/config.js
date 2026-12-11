// Tipos de planilha que o usuário pode soltar na tela.
export const TIPOS = {
  detalhamento: 'Detalhamento de Empresas',
  nectar_crm: 'Nectar CRM',
  fortes_ag: 'Fortes AG',
  unidades_municipios: 'Unidades e Municípios',
  somaoffice_totais: 'Somaoffice Totais',
}

// Texto de ajuda dos arquivos opcionais, mostrado no card do endpoint (ver "opcionais" em ENDPOINTS).
// "ausente": o arquivo não está na tela. "presente": ele está e será enviado junto.
export const DICAS_OPCIONAIS = {
  unidades_municipios: {
    ausente: 'Opcional: Unidades e Municípios. Envie só quando a lista de cidades e unidades mudar. Vai junto com os outros arquivos.',
    presente: 'Incluirá Unidades e Municípios: a lista atual do banco será substituída por este arquivo.',
  },
}

// Endpoints da API. Em "campos": nome do campo do formulário -> tipo de planilha (obrigatórias).
// Em "opcionais": mesmo formato, enviadas só se o arquivo estiver na tela.
// O tipo "detalhamento" é reaproveitado nos dois endpoints. O histórico fica no banco, não é mais enviado.
export const ENDPOINTS = [
  {
    path: '/somaoffice_update',
    titulo: 'Base de clientes',
    campos: {
      detalhamento_empresas_somaoffice: 'detalhamento',
      nectar_crm: 'nectar_crm',
      fortes_ag: 'fortes_ag',
    },
    opcionais: {
      unidades_municipios: 'unidades_municipios', // só quando a lista de unidades mudou
    },
  },
  {
    path: '/somaoffice_tempo',
    titulo: 'Planilha de tempo',
    campos: {
      detalhamento_empresas: 'detalhamento',
      somaoffice_totais: 'somaoffice_totais',
    },
  },
]

// Palavras do nome do arquivo usadas na detecção automática (testadas nesta ordem).
const REGRAS = [
  ['detalhamento', [/detalhamento/]],
  ['somaoffice_totais', [/totais?/]],
  ['unidades_municipios', [/unidade/, /municipio/]],
  ['nectar_crm', [/nectar/, /crm/]],
  ['fortes_ag', [/fortes/, /(^|[^a-z])ag([^a-z]|$)/]],
]

// Devolve o tipo detectado pelo nome ou '' se não reconhecer.
export function detectarTipo(nomeArquivo) {
  const nome = nomeArquivo
    .replace(/\.(xlsx|csv)$/i, '')
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()

  for (const [tipo, regras] of REGRAS) {
    if (regras.some((regra) => regra.test(nome))) return tipo
  }
  return ''
}
