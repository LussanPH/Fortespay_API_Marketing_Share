const ROTULOS = {
  aguardando: 'Na fila',
  enviando: 'Enviando…',
  ok: 'Concluído',
  conflito: 'Aguardando confirmação',
  erro: 'Erro ao processar',
}

const MAX_IGNORADOS = 10

function dataBr(iso) {
  const [ano, mes, dia] = iso.split('-')
  return `${dia}/${mes}/${ano}`
}

function Resumo({ resumo }) {
  // Resposta de /somaoffice_tempo
  if (resumo.referencia) {
    return (
      <p className="resultado__msg">
        Dados de {dataBr(resumo.referencia)} gravados: {resumo.linhas_tempo} linhas de empresas e {resumo.linhas_totais} meses
        de totais.
      </p>
    )
  }

  // Resposta de /somaoffice_update
  const partes = [
    [resumo.inseridos, 'novos'],
    [resumo.atualizados, 'atualizados'],
    [resumo.excluidos, 'excluídos'],
    [resumo.reativados, 'reativados'],
  ]
    .filter(([n]) => n > 0)
    .map(([n, rotulo]) => `${n} ${rotulo}`)

  return (
    <>
      <p className="resultado__msg">
        {partes.length > 0 ? partes.join(' · ') : 'Nenhuma alteração nos clientes.'} ({resumo.total} no total)
      </p>
      <Ignorados lista={resumo.ignorados} total={resumo.total_ignorados} />
    </>
  )
}

function Ignorados({ lista, total }) {
  if (!total) return null

  return (
    <div className="resultado__msg">
      <p className="resultado__msg">
        {total} linha(s) sem CNPJ válido (14 caracteres) ficaram de fora e não foram gravadas:
      </p>
      <ul className="exclusoes">
        {lista.slice(0, MAX_IGNORADOS).map((c, i) => (
          <li key={i}>
            {c.nome_empresa || '(sem nome)'} <code>{c.cnpj || 'sem CNPJ'}</code>
          </li>
        ))}
        {total > MAX_IGNORADOS && <li>… e mais {total - MAX_IGNORADOS}</li>}
      </ul>
    </div>
  )
}

export default function Results({ resultados, onConfirmar, desabilitado }) {
  return (
    <ul className="resultados" aria-live="polite">
      {resultados.map((r) => (
        <li key={r.path} className={`resultado resultado--${r.status}`}>
          <div className="resultado__topo">
            <span className="resultado__titulo">{r.titulo}</span>
            <span className="resultado__status">{ROTULOS[r.status]}</span>
          </div>

          {r.status === 'ok' && r.resumo && <Resumo resumo={r.resumo} />}

          {r.status === 'conflito' && (
            <>
              <p className="resultado__msg">
                {r.mensagem} Nada foi gravado ainda. Confira a lista abaixo:
              </p>
              <ul className="exclusoes">
                {r.exclusoes.map((e) => (
                  <li key={e.cnpj}>
                    {e.nome_empresa || '(sem nome)'} <code>{e.cnpj}</code>
                    {e.grupo_empresarial && ` · ${e.grupo_empresarial}`}
                  </li>
                ))}
              </ul>
              <Ignorados lista={r.ignorados || []} total={(r.ignorados || []).length} />
              <button
                type="button"
                className="botao botao--download"
                disabled={desabilitado}
                onClick={() => onConfirmar(r.path)}
              >
                Confirmar {r.exclusoes.length} exclusão(ões) e gravar
              </button>
            </>
          )}

          {r.status === 'erro' && <p className="resultado__msg">{r.mensagem}</p>}
        </li>
      ))}
    </ul>
  )
}
