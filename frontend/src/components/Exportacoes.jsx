import { useState } from 'react'
import { baixarCsv } from '../api.js'

function salvarNoComputador(blob, nomeArquivo) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = nomeArquivo
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

// Lista os .csv disponíveis; cada um é baixado numa requisição própria para não estourar a transferência da API.
export default function Exportacoes({ arquivos, chave }) {
  const [baixando, setBaixando] = useState('')
  const [erro, setErro] = useState('')

  async function baixar(arquivo) {
    setBaixando(arquivo)
    setErro('')

    const r = await baixarCsv(chave, arquivo)

    if (r.ok) salvarNoComputador(r.blob, r.nomeArquivo)
    else setErro(`${arquivo}: ${r.mensagem}`)

    setBaixando('')
  }

  return (
    <div className="exportacoes">
      <ul className="lista-arquivos">
        {arquivos.map(({ arquivo, linhas }) => (
          <li key={arquivo} className="exportacao">
            <span className="exportacao__nome">
              {arquivo} <span className="exportacao__linhas">({linhas.toLocaleString('pt-BR')} linhas)</span>
            </span>
            <button type="button" className="link" disabled={baixando !== ''} onClick={() => baixar(arquivo)}>
              {baixando === arquivo ? 'Baixando…' : 'Baixar'}
            </button>
          </li>
        ))}
      </ul>
      {erro && <p className="aviso">{erro}</p>}
    </div>
  )
}
