import { useEffect, useMemo, useState } from 'react'
import { ENDPOINTS, detectarTipo } from './config.js'
import { DOCS_URL, chaveSalva, enviar, listarExportacoes, pingApi, salvarChave } from './api.js'
import Exportacoes from './components/Exportacoes.jsx'
import Dropzone from './components/Dropzone.jsx'
import FileRow from './components/FileRow.jsx'
import EndpointCard from './components/EndpointCard.jsx'
import Results from './components/Results.jsx'

let proximoId = 1

export default function App() {
  const [arquivos, setArquivos] = useState([])
  const [desmarcados, setDesmarcados] = useState([]) // endpoints que o usuário desmarcou
  const [resultados, setResultados] = useState([])
  const [enviando, setEnviando] = useState(false)
  const [progresso, setProgresso] = useState({ atual: 0, total: 0 })
  const [aviso, setAviso] = useState('')
  const [apiOnline, setApiOnline] = useState(null)
  const [chave, setChave] = useState(chaveSalva)
  const [exportando, setExportando] = useState(false)
  const [erroExportar, setErroExportar] = useState('')
  const [exportacoes, setExportacoes] = useState(null) // lista de .csv disponíveis para baixar

  useEffect(() => {
    pingApi().then(setApiOnline)
  }, [])

  const contagem = useMemo(() => {
    const c = {}
    arquivos.forEach((a) => {
      if (a.tipo) c[a.tipo] = (c[a.tipo] || 0) + 1
    })
    return c
  }, [arquivos])

  const estados = useMemo(
    () =>
      ENDPOINTS.map((ep) => {
        const tipos = Object.values(ep.campos)
        const faltando = tipos.filter((t) => !contagem[t])
        // Um arquivo opcional repetido também bloqueia: a API não saberia qual usar.
        const duplicados = [...tipos, ...Object.values(ep.opcionais || {})].filter((t) => contagem[t] > 1)
        return {
          ep,
          total: tipos.length,
          presentes: tipos.length - faltando.length,
          faltando,
          duplicados,
          opcionais: Object.values(ep.opcionais || {}).map((tipo) => ({ tipo, presente: Boolean(contagem[tipo]) })),
          completo: faltando.length === 0 && duplicados.length === 0,
        }
      }),
    [contagem],
  )

  const selecionados = estados.filter((e) => e.completo && !desmarcados.includes(e.ep.path))

  const chaveInformada = chave.trim() !== ''

  function adicionarArquivos(lista) {
    const aceitos = lista.filter((f) => /\.(xlsx|csv)$/i.test(f.name))
    const rejeitados = lista.length - aceitos.length

    setArquivos((atuais) => {
      const novos = aceitos
        .filter((f) => !atuais.some((a) => a.file.name === f.name && a.file.size === f.size && a.file.lastModified === f.lastModified))
        .map((file) => ({ id: proximoId++, file, tipo: detectarTipo(file.name) }))
      return [...atuais, ...novos]
    })
    setAviso(rejeitados > 0 ? `${rejeitados} arquivo(s) ignorado(s): só são aceitos arquivos .xlsx e .csv.` : '')
  }

  function alterarTipo(id, tipo) {
    setArquivos((atuais) => atuais.map((a) => (a.id === id ? { ...a, tipo } : a)))
  }

  function removerArquivo(id) {
    setArquivos((atuais) => atuais.filter((a) => a.id !== id))
  }

  function alternarEndpoint(path, marcado) {
    setDesmarcados((atuais) => (marcado ? atuais.filter((p) => p !== path) : [...atuais, path]))
  }

  function alterarChave(valor) {
    setChave(valor)
    salvarChave(valor.trim())
  }

  function limparTudo() {
    setResultados([])
    setArquivos([])
    setDesmarcados([])
    setAviso('')
    setErroExportar('')
  }

  // Troca o resultado de um endpoint sem mexer nos outros.
  function atualizar(path, dados) {
    setResultados((atuais) => atuais.map((r) => (r.path === path ? { path: r.path, titulo: r.titulo, ...dados } : r)))
  }

  function montarForm(ep, cnpjsConfirmados) {
    const form = new FormData()

    for (const [campo, tipo] of Object.entries(ep.campos)) {
      const arquivo = arquivos.find((a) => a.tipo === tipo)
      form.append(campo, arquivo.file, arquivo.file.name)
    }

    for (const [campo, tipo] of Object.entries(ep.opcionais || {})) {
      const arquivo = arquivos.find((a) => a.tipo === tipo)
      if (arquivo) form.append(campo, arquivo.file, arquivo.file.name)
    }

    if (cnpjsConfirmados) form.append('confirmar_exclusoes', JSON.stringify(cnpjsConfirmados))

    return form
  }

  async function enviarTudo() {
    const alvo = selecionados
    setEnviando(true)
    setResultados(alvo.map(({ ep }) => ({ path: ep.path, titulo: ep.titulo, status: 'aguardando' })))

    // Um endpoint depois do outro: a API processa com pouca memória.
    for (let i = 0; i < alvo.length; i++) {
      const { ep } = alvo[i]
      setProgresso({ atual: i + 1, total: alvo.length })
      atualizar(ep.path, { status: 'enviando' })

      atualizar(ep.path, await enviar(ep.path, montarForm(ep), chave.trim()))
    }

    setEnviando(false)
  }

  // A API não gravou nada no 409. Aqui o usuário já viu a lista e confirma: reenvia os mesmos arquivos com os CNPJs.
  async function confirmarExclusoes(path) {
    const ep = ENDPOINTS.find((e) => e.path === path)
    const cnpjs = resultados.find((r) => r.path === path).exclusoes.map((e) => e.cnpj)

    setEnviando(true)
    setProgresso({ atual: 1, total: 1 })
    atualizar(path, { status: 'enviando' })

    atualizar(path, await enviar(path, montarForm(ep, cnpjs), chave.trim()))

    setEnviando(false)
  }

  async function listarDados() {
    setExportando(true)
    setErroExportar('')

    const r = await listarExportacoes(chave.trim())

    if (r.ok) setExportacoes(r.arquivos)
    else setErroExportar(r.mensagem)

    setExportando(false)
  }

  return (
    <main className="page">
      <section className="card">
        <h1 className="card__titulo">Atualizar dados</h1>
        <p className="card__sub">Solte os exports e envie para a API da Fortespay. O histórico fica guardado no banco.</p>

        <div className={`status status--${apiOnline === null ? 'espera' : apiOnline ? 'on' : 'off'}`}>
          <span className="status__ponto" />
          {apiOnline === null ? 'Conectando à API…' : apiOnline ? 'API online' : 'API indisponível'}
        </div>

        <div className="campo">
          <label className="label" htmlFor="chave">Chave de acesso <span className="obrigatorio">*</span></label>
          <input
            id="chave"
            type="password"
            className="input"
            value={chave}
            onChange={(e) => alterarChave(e.target.value)}
            disabled={enviando}
            autoComplete="off"
            placeholder="Fornecida por quem administra a API"
          />
        </div>

        <div className="campo">
          <span className="label">Arquivos <span className="obrigatorio">*</span></span>
          <Dropzone onFiles={adicionarArquivos} disabled={enviando} />
          {aviso && <p className="aviso">{aviso}</p>}
          {arquivos.length > 0 && (
            <ul className="lista-arquivos">
              {arquivos.map((a) => (
                <FileRow
                  key={a.id}
                  arquivo={a}
                  duplicado={Boolean(a.tipo) && contagem[a.tipo] > 1}
                  disabled={enviando}
                  onTipo={(tipo) => alterarTipo(a.id, tipo)}
                  onRemover={() => removerArquivo(a.id)}
                />
              ))}
            </ul>
          )}
        </div>

        <div className="campo">
          <span className="label">Endpoints</span>
          {estados.map((estado) => (
            <EndpointCard
              key={estado.ep.path}
              estado={estado}
              selecionado={selecionados.includes(estado)}
              disabled={enviando}
              onToggle={(marcado) => alternarEndpoint(estado.ep.path, marcado)}
            />
          ))}
        </div>

        <button
          type="button"
          className="botao"
          disabled={enviando || selecionados.length === 0 || !chaveInformada}
          onClick={enviarTudo}
        >
          {enviando ? (
            <>
              <span className="spinner" aria-hidden="true" />
              Enviando {progresso.atual}/{progresso.total}…
            </>
          ) : (
            'Enviar'
          )}
        </button>

        {resultados.length > 0 && (
          <div className="campo campo--resultado">
            <span className="label">Resultado</span>
            <Results resultados={resultados} onConfirmar={confirmarExclusoes} desabilitado={enviando} />
          </div>
        )}

        <div className="rodape">
          <button type="button" className="link" onClick={limparTudo} disabled={enviando}>
            Limpar tudo
          </button>
          <button type="button" className="link" onClick={listarDados} disabled={enviando || exportando || !chaveInformada}>
            {exportando ? 'Consultando…' : 'Baixar dados atuais (.csv)'}
          </button>
          <a className="link" href={DOCS_URL} target="_blank" rel="noreferrer">
            Documentação da API
          </a>
        </div>
        {erroExportar && <p className="aviso">{erroExportar}</p>}
        {exportacoes && <Exportacoes arquivos={exportacoes} chave={chave.trim()} />}
      </section>
    </main>
  )
}
