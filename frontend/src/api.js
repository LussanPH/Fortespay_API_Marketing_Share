// Em produção, VITE_API_URL é o endereço da API no Render.
// Em desenvolvimento fica vazio e o proxy do Vite repassa para localhost:8000.
const BASE = (import.meta.env.VITE_API_URL || '').replace(/\/$/, '')

export const DOCS_URL = `${BASE}/docs`

// A chave de acesso não vai no código do site (qualquer pessoa leria no navegador): quem usa digita na tela.
// Fica só na sessão da aba e some quando ela fecha.
const CHAVE_STORAGE = 'fortespay_api_key'

export const chaveSalva = () => sessionStorage.getItem(CHAVE_STORAGE) || ''

export const salvarChave = (chave) =>
  chave ? sessionStorage.setItem(CHAVE_STORAGE, chave) : sessionStorage.removeItem(CHAVE_STORAGE)

function nomeDoArquivo(resposta, padrao) {
  const cabecalho = resposta.headers.get('content-disposition') || ''
  const achado = cabecalho.match(/filename="?([^";]+)"?/i)
  return achado ? achado[1] : padrao
}

function textoDoErro(detail) {
  if (!detail) return 'Erro desconhecido.'
  return typeof detail === 'string' ? detail : JSON.stringify(detail)
}

async function mensagemDeErro(resposta) {
  let detail
  try {
    detail = (await resposta.json()).detail
  } catch {
    detail = `Erro ${resposta.status} ao processar os dados.`
  }
  return textoDoErro(detail)
}

const ERRO_CONEXAO =
  'Não foi possível conectar à API. No plano gratuito do Render ela pode levar ~1 min para acordar; tente de novo.'

// Acorda a API (o plano gratuito do Render hiberna) e diz se ela respondeu.
export async function pingApi() {
  try {
    const resposta = await fetch(`${BASE}/openapi.json`)
    return resposta.ok
  } catch {
    return false
  }
}

// Envia as planilhas para um endpoint.
// Retorna { status: 'ok' | 'conflito' | 'erro', mensagem, resumo?, exclusoes? }
export async function enviar(path, formData, chave) {
  let resposta
  try {
    resposta = await fetch(`${BASE}${path}`, { method: 'POST', body: formData, headers: { 'X-API-Key': chave } })
  } catch {
    return { status: 'erro', mensagem: ERRO_CONEXAO }
  }

  if (resposta.ok) {
    return { status: 'ok', resumo: await resposta.json() }
  }

  // 409: nada foi gravado. A API lista os clientes que deixaram de aparecer e espera a confirmação do usuário.
  if (resposta.status === 409) {
    const corpo = await resposta.json()
    return { status: 'conflito', mensagem: corpo.mensagem, exclusoes: corpo.excluidos, ignorados: corpo.ignorados }
  }

  return { status: 'erro', mensagem: await mensagemDeErro(resposta) }
}

// Lista os .csv que a API consegue exportar.
// Retorna { ok: true, arquivos: [{ arquivo, linhas }] } ou { ok: false, mensagem }
export async function listarExportacoes(chave) {
  let resposta
  try {
    resposta = await fetch(`${BASE}/exportar`, { headers: { 'X-API-Key': chave } })
  } catch {
    return { ok: false, mensagem: ERRO_CONEXAO }
  }

  if (!resposta.ok) return { ok: false, mensagem: await mensagemDeErro(resposta) }

  return { ok: true, arquivos: await resposta.json() }
}

// Baixa um .csv dos dados atuais do banco.
// Retorna { ok: true, blob, nomeArquivo } ou { ok: false, mensagem }
export async function baixarCsv(chave, arquivo) {
  let resposta
  try {
    resposta = await fetch(`${BASE}/exportar/${encodeURIComponent(arquivo)}`, { headers: { 'X-API-Key': chave } })
  } catch {
    return { ok: false, mensagem: ERRO_CONEXAO }
  }

  if (!resposta.ok) return { ok: false, mensagem: await mensagemDeErro(resposta) }

  return { ok: true, blob: await resposta.blob(), nomeArquivo: nomeDoArquivo(resposta, arquivo) }
}
