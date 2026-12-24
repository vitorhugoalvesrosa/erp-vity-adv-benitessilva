// Conexão do WhatsApp por QR code para o ERP Vity ADV.
//
// O ERP pede o QR code, a pessoa lê com o celular (WhatsApp → Aparelhos conectados) e este serviço
// passa a funcionar como um "WhatsApp Web": recebe as mensagens e as repassa ao ERP no mesmo
// formato do webhook da API oficial; envia o que o ERP pedir. A sessão fica no Postgres.
//
// Variáveis de ambiente:
//   DATABASE_URL     Postgres onde a sessão é guardada (pode ser o mesmo banco do ERP)
//   GATEWAY_TOKEN    senha compartilhada com o ERP (Administração → WhatsApp)
//   ERP_WEBHOOK_URL  endereço do ERP que recebe as mensagens (mostrado na tela do ERP)
//   SESSAO           nome da sessão (padrão: principal)
//   PORT             porta (padrão: 3000)
import http from 'node:http'
import crypto from 'node:crypto'
import QRCode from 'qrcode'
import pino from 'pino'
import makeWASocket, {
  DisconnectReason, Browsers, downloadMediaMessage, fetchLatestBaileysVersion,
  jidNormalizedUser, makeCacheableSignalKeyStore
} from '@whiskeysockets/baileys'
import {
  criarPool, estadoDaSessao, guardarContato, guardarMensagem, jidDoContato, lerMensagem, prepararTabelas
} from './banco.mjs'
import {
  conteudoParaEnvio, jidLimpo, ligacaoParaWebhook, motivoParaIgnorar, paraWebhook, somenteDigitos, statusParaWebhook
} from './conteudo.mjs'

const PORT = Number(process.env.PORT || 3000)
const TOKEN = (process.env.GATEWAY_TOKEN || '').trim()
const ERP_WEBHOOK_URL = (process.env.ERP_WEBHOOK_URL || '').trim()
const SESSAO = (process.env.SESSAO || 'principal').trim()
const MAX_CORPO = 30 * 1024 * 1024 // arquivos de até 16 MB chegam em base64
const JANELA_QR_MS = 3 * 60 * 1000
const logger = pino({ level: process.env.LOG_LEVEL || 'warn' })

if (!TOKEN || TOKEN.length < 24) throw new Error('Defina GATEWAY_TOKEN com pelo menos 24 caracteres.')
if (!process.env.DATABASE_URL) throw new Error('Defina DATABASE_URL (Postgres onde a sessão fica guardada).')

const pool = criarPool(process.env.DATABASE_URL)
let sock = null
let iniciando = false
let sessao = null
let qrAte = 0
// Quedas seguidas com "badSession": só depois de muitas (cerca de 1 hora tentando) a sessão é apagada.
const MAX_FALHAS_SESSAO = 15
let falhasSeguidas = 0
let estado = { status: 'desconectado', qr: null, numero: '', nome: '', detalhe: '' }
// Diagnóstico da entrega ao ERP (aparece na tela Administração → WhatsApp).
const entrega = { erpConfigurado: Boolean(ERP_WEBHOOK_URL), ultimaOk: null, ultimoErro: '', ultimoErroEm: null, recebidas: 0 }
// Tudo o que o WhatsApp entregou a este serviço desde o último reinício, e por que algo foi ignorado.
const entrada = {
  eventos: 0,
  ignoradas: { propria: 0, grupoOuStatus: 0, naoDecifrada: 0, semConteudo: 0, antiga: 0 },
  ultimaIgnorada: ''
}

function temCredenciais () {
  return Boolean(sessao?.state?.creds?.me || sessao?.state?.creds?.registered)
}

function mudarEstado (novo) {
  estado = { ...estado, ...novo }
}

async function conectar () {
  if (sock || iniciando) return
  iniciando = true
  try {
    sessao = await estadoDaSessao(pool, SESSAO)
    const { version } = await fetchLatestBaileysVersion().catch(() => ({ version: undefined }))
    sock = makeWASocket({
      version,
      logger,
      auth: { creds: sessao.state.creds, keys: makeCacheableSignalKeyStore(sessao.state.keys, logger) },
      browser: Browsers.ubuntu('ERP Vity ADV'),
      printQRInTerminal: false,
      markOnlineOnConnect: false,
      syncFullHistory: false,
      generateHighQualityLinkPreview: false
    })
  } finally {
    iniciando = false
  }
  const atual = sock
  atual.ev.on('creds.update', () => sessao.salvarCredenciais())
  atual.ev.on('connection.update', (u) => tratarConexao(atual, u).catch((e) => logger.error(e)))
  // "notify" = recebida ao vivo; "append" = recebida enquanto o serviço reconectava (offline).
  // As duas vão para o ERP, que descarta repetidas pelo id.
  atual.ev.on('messages.upsert', async ({ messages, type }) => {
    if (type !== 'notify' && type !== 'append') return
    for (const msg of messages) await tratarEntrada(msg, type).catch((e) => logger.error(e))
  })
  atual.ev.on('messages.update', async (atualizacoes) => {
    for (const a of atualizacoes) {
      const payload = statusParaWebhook(a)
      if (payload) await entregar(payload).catch((e) => logger.error(e))
    }
  })
  // Ligações: o ERP avisa a equipe e registra no histórico (a voz fica no celular).
  atual.ev.on('call', async (chamadas) => {
    for (const call of chamadas || []) await tratarLigacao(call).catch((e) => logger.error(e))
  })
}

async function telefoneDaLigacao (call) {
  const jid = jidLimpo(call.callerPn || call.from || call.chatId || '')
  if (jid.endsWith('@s.whatsapp.net')) return somenteDigitos(jid)
  if (!jid.endsWith('@lid')) return ''
  for (const [telefone, lid] of lidDoTelefone) if (lid === jid) return telefone
  const pn = await sock?.signalRepository?.lidMapping?.getPNForLID?.(jid)?.catch?.(() => null)
  // Sem o telefone, usa o próprio LID (como nas mensagens desses contatos).
  return somenteDigitos(pn || jid)
}

async function tratarLigacao (call) {
  const telefone = await telefoneDaLigacao(call)
  if (call.status === 'offer' && telefone && telefone === estado.numero) return // ligação feita pelo próprio celular
  const payload = ligacaoParaWebhook(call, telefone)
  if (!payload) return
  logger.warn({ status: call.status, de: telefone, id: call.id }, 'Ligação; repassando ao ERP')
  await entregar(payload)
}

async function tratarConexao (atual, u) {
  if (atual !== sock) return
  if (u.qr) {
    mudarEstado({ status: 'aguardando_qr', qr: await QRCode.toDataURL(u.qr, { margin: 1, width: 320 }), detalhe: '' })
  }
  if (u.connection === 'open') {
    const eu = jidNormalizedUser(atual.user?.id || '')
    mudarEstado({ status: 'conectado', qr: null, numero: somenteDigitos(eu), nome: atual.user?.name || '', detalhe: '' })
    qrAte = 0
    falhasSeguidas = 0
    await entregar({ evento: 'conexao', status: 'conectado', numero: estado.numero, nome: estado.nome })
  }
  if (u.connection === 'close') {
    sock = null
    const codigo = u.lastDisconnect?.error?.output?.statusCode
    // badSession (500) também é o código que a biblioteca usa para QUALQUER erro de conexão que ela
    // não reconhece (ex.: o WhatsApp recusar a confirmação de um status). Apagar a sessão nesses
    // casos obrigava a ler o QR code de novo à toa: só o loggedOut (o celular desconectou o
    // aparelho) apaga. A sessão "ruim" de verdade só é apagada depois de muitas falhas seguidas.
    const sessaoRuimDeVerdade = codigo === DisconnectReason.badSession && falhasSeguidas >= MAX_FALHAS_SESSAO
    if (codigo === DisconnectReason.loggedOut || sessaoRuimDeVerdade) {
      falhasSeguidas = 0
      await sessao.limpar()
      mudarEstado({
        status: 'desconectado', qr: null, numero: '', nome: '',
        detalhe: sessaoRuimDeVerdade ? 'A sessão não conseguiu reconectar. Gere um novo QR code.' : 'O celular desconectou este aparelho.'
      })
      await entregar({ evento: 'conexao', status: 'desconectado' })
    } else if (codigo === DisconnectReason.badSession && temCredenciais()) {
      falhasSeguidas += 1
      const espera = Math.min(2000 * 2 ** falhasSeguidas, 5 * 60 * 1000)
      logger.warn({ codigo, falhasSeguidas, espera }, 'Conexão caiu por erro do WhatsApp; reconectando sem apagar a sessão')
      mudarEstado({ status: 'reconectando', detalhe: '' })
      setTimeout(() => conectar().catch((e) => logger.error(e)), espera)
    } else if (codigo === DisconnectReason.connectionReplaced) {
      mudarEstado({ status: 'desconectado', qr: null, detalhe: 'A sessão foi aberta em outro lugar (outro servidor com o mesmo número).' })
    } else if (codigo === DisconnectReason.forbidden) {
      mudarEstado({ status: 'desconectado', qr: null, detalhe: 'O WhatsApp recusou a conexão deste número (possível bloqueio).' })
      await entregar({ evento: 'conexao', status: 'bloqueado' })
    } else if (codigo === DisconnectReason.restartRequired || temCredenciais() || Date.now() < qrAte) {
      // restartRequired chega logo depois de ler o QR code: reconecta para concluir o pareamento.
      mudarEstado({ status: estado.status === 'conectado' ? 'reconectando' : estado.status })
      setTimeout(() => conectar().catch((e) => logger.error(e)), 2000)
    } else {
      mudarEstado({ status: 'desconectado', qr: null, detalhe: 'O QR code expirou. Gere um novo.' })
    }
  }
}

// Contato que chega só com o LID: usa o telefone que o WhatsApp já informou antes, para a mensagem
// cair na conversa certa do ERP.
async function completarTelefone (key) {
  if (!key?.remoteJid?.endsWith('@lid') || key.remoteJidAlt) return
  const pn = await sock?.signalRepository.lidMapping.getPNForLID(key.remoteJid).catch(() => null)
  if (pn) key.remoteJidAlt = jidLimpo(pn)
}

async function tratarEntrada (msg, tipoEvento = 'notify') {
  entrada.eventos += 1
  await completarTelefone(msg?.key)
  const motivo = motivoParaIgnorar(msg)
  const convertido = motivo ? null : paraWebhook(msg)
  if (!convertido) {
    const chave = motivo || 'semConteudo'
    entrada.ignoradas[chave] = (entrada.ignoradas[chave] || 0) + 1
    entrada.ultimaIgnorada = `${chave} (${tipoEvento}, ${msg?.key?.remoteJid || '?'}, stub ${msg?.messageStubType ?? '-'} ${JSON.stringify(msg?.messageStubParameters || [])})`
    if (chave !== 'propria') logger.warn({ motivo: chave, tipoEvento, jid: msg?.key?.remoteJid, stub: msg?.messageStubType }, 'Mensagem não repassada ao ERP')
    return
  }
  entrega.recebidas += 1
  logger.warn({ tipoEvento, de: convertido.telefone, id: msg.key.id }, 'Mensagem recebida; repassando ao ERP')
  await guardarContato(pool, convertido.telefone, convertido.jid)
  if (convertido.lid) lidDoTelefone.set(convertido.telefone, convertido.lid)
  if (convertido.temMidia) await guardarMensagem(pool, msg)
  await entregar(convertido.payload)
}

// --- Entrega ao ERP (com fila no banco: o ERP gratuito pode estar "dormindo") ----------------

let entregando = false

async function entregar (payload) {
  // Sem ERP configurado (ex.: uma instância de teste), não enfileira nada: a fila é compartilhada.
  if (!ERP_WEBHOOK_URL) return
  await pool.query('insert into wa_gateway_fila (payload) values ($1)', [JSON.stringify(payload)])
  processarFila().catch((e) => logger.error(e))
}

async function processarFila () {
  if (entregando || !ERP_WEBHOOK_URL) return
  entregando = true
  try {
    // Uma mensagem com erro não trava as outras: ela fica para a próxima rodada (a cada 30 s).
    const { rows } = await pool.query('select id, payload, tentativas from wa_gateway_fila order by id limit 50')
    for (const item of rows) {
      let ok = false
      let erro = ''
      try {
        const resposta = await fetch(ERP_WEBHOOK_URL, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${TOKEN}` },
          body: item.payload,
          redirect: 'manual', // seguir um redirecionamento trocaria o POST por GET
          signal: AbortSignal.timeout(90_000) // folga para o ERP responder durante um deploy
        })
        if (resposta.status >= 300 && resposta.status < 400) {
          entrega.ultimoErro = `O ERP redirecionou para ${resposta.headers.get('location') || 'outro endereço'}: corrija o ERP_WEBHOOK_URL para esse endereço (com a barra / no final).`
          entrega.ultimoErroEm = new Date().toISOString()
          break
        }
        ok = resposta.ok
        if (resposta.status === 400) {
          // Conteúdo recusado pelo ERP: não adianta repetir, mas fica registrado no diagnóstico.
          entrega.ultimoErro = 'O ERP recusou o conteúdo de uma mensagem (HTTP 400).'
          entrega.ultimoErroEm = new Date().toISOString()
          await pool.query('delete from wa_gateway_fila where id = $1', [item.id])
          continue
        }
        if (!ok) {
          erro = resposta.status === 403
            ? 'O ERP recusou a senha (HTTP 403): o GATEWAY_TOKEN deste serviço deve ser igual à senha salva no ERP, e a conexão no ERP deve estar em "QR code".'
            : `O ERP respondeu HTTP ${resposta.status}.`
        }
      } catch (falha) {
        erro = `ERP indisponível (${String(falha?.cause?.code || falha?.name || falha)}). Confira o ERP_WEBHOOK_URL.`
      }
      if (ok) {
        entrega.ultimaOk = new Date().toISOString()
        await pool.query('delete from wa_gateway_fila where id = $1', [item.id])
        continue
      }
      entrega.ultimoErro = erro
      entrega.ultimoErroEm = new Date().toISOString()
      logger.warn({ erro, tentativas: item.tentativas }, 'Falha ao entregar ao ERP; nova tentativa em 30 s')
      if (item.tentativas >= 2880) { // ~1 dia tentando
        await pool.query('delete from wa_gateway_fila where id = $1', [item.id])
      } else {
        await pool.query('update wa_gateway_fila set tentativas = tentativas + 1 where id = $1', [item.id])
      }
      if (erro.startsWith('ERP indisponível') || erro.includes('403')) break // vale para todas: espera a próxima rodada
    }
  } finally {
    entregando = false
  }
}

// --- Envio --------------------------------------------------------------------------------------

// LID (identificador de privacidade) de cada telefone, visto nas mensagens recebidas.
const lidDoTelefone = new Map()

async function consultarJid (telefone) {
  const [resultado] = await sock.onWhatsApp(`${telefone}@s.whatsapp.net`).catch(() => [])
  if (resultado?.exists && resultado.lid) lidDoTelefone.set(telefone, jidLimpo(resultado.lid))
  return resultado?.exists ? jidLimpo(resultado.jid) : null
}

// LID do contato pelo mapeamento da própria biblioteca (Baileys 7): consulta o WhatsApp se preciso.
async function consultarLid (telefone) {
  const mapa = sock?.signalRepository?.lidMapping
  if (!mapa?.getLIDForPN) return null
  const lid = await mapa.getLIDForPN(`${telefone}@s.whatsapp.net`).catch(() => null)
  return lid ? jidLimpo(lid) : null
}

async function resolverJid (telefone) {
  const salvo = await jidDoContato(pool, telefone)
  if (salvo) return jidLimpo(salvo)
  const jid = await consultarJid(telefone)
  if (jid) await guardarContato(pool, telefone, jid)
  return jid
}

async function enviar (pedido) {
  const telefone = somenteDigitos(pedido.telefone)
  if (!telefone) throw new ErroHttp(400, 'Informe o telefone.')
  const jid = await resolverJid(telefone)
  if (!jid) throw new ErroHttp(422, 'Este número não tem WhatsApp.')
  const conteudo = conteudoParaEnvio(pedido)
  let enviada
  try {
    enviada = await sock.sendMessage(jid, conteudo)
  } catch (falha) {
    if (!/bad-request/i.test(String(falha?.message))) throw falha
    // O WhatsApp recusou o endereço salvo: tenta o número consultado agora e o LID do contato
    // (contatos que o WhatsApp migrou para LID só recebem pelo LID).
    const alternativas = [await consultarJid(telefone), lidDoTelefone.get(telefone), await consultarLid(telefone)]
      .filter((alt, i, todas) => alt && alt !== jid && todas.indexOf(alt) === i)
    logger.warn({ jid, alternativas }, 'Envio recusado (bad-request); tentando outro endereço')
    let ultimoErro = falha
    for (const alt of alternativas) {
      try {
        enviada = await sock.sendMessage(alt, conteudo)
        if (alt.endsWith('@s.whatsapp.net')) await guardarContato(pool, telefone, alt)
        break
      } catch (erroAlt) { ultimoErro = erroAlt }
    }
    if (!enviada) {
      logger.error(ultimoErro)
      throw new ErroHttp(502, 'O WhatsApp recusou o envio para este número. Tente de novo em alguns minutos; se continuar, peça para o cliente mandar a primeira mensagem.')
    }
  }
  // Guarda a mídia enviada para o ERP mostrar (e tocar o áudio) na conversa, como as recebidas.
  const comMidia = Boolean(pedido.arquivo && enviada?.key?.id && enviada?.message)
  if (comMidia) await guardarMensagem(pool, enviada).catch((e) => logger.error(e))
  return {
    id: enviada?.key?.id || '',
    telefone: jid.endsWith('@s.whatsapp.net') ? somenteDigitos(jid) : telefone,
    midia: comMidia
  }
}

// --- HTTP ---------------------------------------------------------------------------------------

class ErroHttp extends Error {
  constructor (status, mensagem) {
    super(mensagem)
    this.status = status
  }
}

function autorizado (req) {
  const enviado = Buffer.from(String(req.headers.authorization || '').replace(/^Bearer\s+/i, ''))
  const esperado = Buffer.from(TOKEN)
  return enviado.length === esperado.length && crypto.timingSafeEqual(enviado, esperado)
}

async function lerJson (req) {
  const partes = []
  let total = 0
  for await (const parte of req) {
    total += parte.length
    if (total > MAX_CORPO) throw new ErroHttp(413, 'Arquivo grande demais.')
    partes.push(parte)
  }
  if (!total) return {}
  try {
    return JSON.parse(Buffer.concat(partes).toString('utf8'))
  } catch {
    throw new ErroHttp(400, 'JSON inválido.')
  }
}

function responder (res, status, corpo, tipo = 'application/json') {
  res.writeHead(status, { 'Content-Type': tipo, 'Cache-Control': 'no-store' })
  res.end(tipo === 'application/json' ? JSON.stringify(corpo) : corpo)
}

function exigirConexao () {
  if (!sock || estado.status !== 'conectado') throw new ErroHttp(409, 'O celular não está conectado. Leia o QR code em Administração → WhatsApp.')
}

const rotas = {
  'GET /status': async () => {
    const { rows } = await pool.query('select count(*)::int as n from wa_gateway_fila')
    return {
      ...estado,
      entrega: { ...entrega, naFila: rows[0].n, erpWebhookUrl: ERP_WEBHOOK_URL },
      entrada
    }
  },
  'POST /conectar': async () => {
    qrAte = Date.now() + JANELA_QR_MS
    if (!sock) await conectar()
    return estado
  },
  'POST /desconectar': async () => {
    const atual = sock
    sock = null
    qrAte = 0
    if (atual) await atual.logout().catch(() => atual.end(undefined))
    if (sessao) await sessao.limpar()
    mudarEstado({ status: 'desconectado', qr: null, numero: '', nome: '', detalhe: 'Desconectado pelo ERP.' })
    return estado
  },
  'POST /enviar': async (req) => {
    exigirConexao()
    return enviar(await lerJson(req))
  },
  'POST /lida': async (req) => {
    exigirConexao()
    const { telefone, id } = await lerJson(req)
    const jid = await jidDoContato(pool, somenteDigitos(telefone))
    if (jid && id) await sock.readMessages([{ remoteJid: jid, id, fromMe: false }])
    return { ok: true }
  }
}

async function baixarMidia (res, id) {
  exigirConexao()
  const msg = await lerMensagem(pool, id)
  if (!msg) throw new ErroHttp(404, 'Arquivo não encontrado (expirado ou recebido antes da conexão).')
  const conteudo = await downloadMediaMessage(msg, 'buffer', {}, { logger, reuploadRequest: sock.updateMediaMessage })
  const dados = Object.values(msg.message || {}).find((v) => v && v.mimetype) || {}
  res.writeHead(200, { 'Content-Type': String(dados.mimetype || 'application/octet-stream').split(';')[0], 'Cache-Control': 'no-store' })
  res.end(conteudo)
}

const servidor = http.createServer(async (req, res) => {
  const url = new URL(req.url, 'http://localhost')
  try {
    if (req.method === 'GET' && url.pathname === '/saude') return responder(res, 200, 'ok', 'text/plain')
    if (!autorizado(req)) return responder(res, 401, { erro: 'Token inválido.' })
    const midia = url.pathname.match(/^\/midia\/([\w-]{1,128})$/)
    if (req.method === 'GET' && midia) return await baixarMidia(res, midia[1])
    const rota = rotas[`${req.method} ${url.pathname}`]
    if (!rota) return responder(res, 404, { erro: 'Rota não encontrada.' })
    responder(res, 200, await rota(req))
  } catch (erro) {
    const status = erro instanceof ErroHttp ? erro.status : 500
    if (status === 500) logger.error(erro)
    responder(res, status, { erro: status === 500 ? 'Erro no serviço do WhatsApp. Veja o log: journalctl -u erp-whatsapp' : erro.message })
  }
})

async function iniciar () {
  await prepararTabelas(pool)
  servidor.listen(PORT, () => logger.warn(`WhatsApp por QR code ouvindo na porta ${PORT}`))
  const sessaoSalva = await estadoDaSessao(pool, SESSAO)
  if (sessaoSalva.temSessao) await conectar() // reinício do servidor: reconecta sem novo QR code
  setInterval(() => processarFila().catch((e) => logger.error(e)), 30_000)
}

for (const sinal of ['SIGTERM', 'SIGINT']) {
  process.on(sinal, () => {
    servidor.close()
    if (sock) sock.end(undefined) // fecha sem desconectar o celular
    pool.end().finally(() => process.exit(0))
  })
}

iniciar().catch((erro) => {
  logger.error(erro)
  process.exit(1)
})
