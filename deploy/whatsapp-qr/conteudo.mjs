// Converte mensagens do WhatsApp (formato da biblioteca Baileys) para o formato do webhook da
// WhatsApp Cloud API. Assim o ERP processa as mensagens do celular conectado por QR code com o
// mesmo código que já usa para a API oficial da Meta.

const IGNORAR = ['@g.us', '@broadcast', '@newsletter']

export function somenteDigitos (valor) {
  return String(valor || '').split('@')[0].split(':')[0].replace(/\D/g, '')
}

// Número de telefone de quem escreveu. Contatos com "LID" (identificador de privacidade) trazem o
// telefone em senderPn/participantPn; sem ele, usamos o próprio LID para conseguir responder.
export function remetente (key = {}) {
  const jid = key.remoteJid || ''
  if (!jid || IGNORAR.some((fim) => jid.endsWith(fim))) return null
  if (jid.endsWith('@lid')) {
    const pn = key.senderPn || key.participantPn || key.remoteJidAlt || ''
    if (pn) return { telefone: somenteDigitos(pn), jid: `${somenteDigitos(pn)}@s.whatsapp.net`, lid: jidLimpo(jid) }
    return { telefone: somenteDigitos(jid), jid }
  }
  return { telefone: somenteDigitos(jid), jid: jidLimpo(jid) }
}

// Remove o sufixo de aparelho (ex.: "5521...:12@s.whatsapp.net"): enviar para o JID de um aparelho
// específico faz o WhatsApp responder "bad-request".
export function jidLimpo (jid) {
  const [usuario, dominio] = String(jid || '').split('@')
  if (!dominio) return jid
  return `${usuario.split(':')[0]}@${dominio}`
}

// Tira os "envelopes" (mensagem temporária, visualização única, documento com legenda...).
export function desembrulhar (message) {
  let atual = message || {}
  for (let i = 0; i < 5; i++) {
    const interno = atual.ephemeralMessage?.message ||
      atual.viewOnceMessage?.message ||
      atual.viewOnceMessageV2?.message ||
      atual.viewOnceMessageV2Extension?.message ||
      atual.documentWithCaptionMessage?.message ||
      atual.editedMessage?.message
    if (!interno) break
    atual = interno
  }
  return atual
}

function telefonesDoVcard (vcard) {
  const fones = []
  for (const linha of String(vcard || '').split(/\r?\n/)) {
    if (/^(item\d+\.)?TEL/i.test(linha)) {
      const valor = linha.split(':').slice(1).join(':').trim()
      if (valor) fones.push({ phone: valor })
    }
  }
  return fones
}

// Devolve { tipo, corpo, temMidia } no formato da Cloud API, ou null para mensagens sem conteúdo
// (confirmações de leitura, apagadas, chamadas...).
export function converterConteudo (message) {
  const m = desembrulhar(message)
  if (m.conversation || m.extendedTextMessage) {
    return { tipo: 'text', corpo: { body: m.conversation || m.extendedTextMessage.text || '' } }
  }
  const midias = [
    ['imageMessage', 'image'],
    ['videoMessage', 'video'],
    ['audioMessage', 'audio'],
    ['documentMessage', 'document'],
    ['stickerMessage', 'sticker']
  ]
  for (const [campo, tipo] of midias) {
    const dados = m[campo]
    if (dados) {
      const corpo = { mime_type: String(dados.mimetype || '').split(';')[0] }
      if (dados.caption) corpo.caption = dados.caption
      if (tipo === 'document') corpo.filename = dados.fileName || dados.title || 'documento'
      return { tipo, corpo, temMidia: true }
    }
  }
  if (m.locationMessage || m.liveLocationMessage) {
    const l = m.locationMessage || m.liveLocationMessage
    return {
      tipo: 'location',
      corpo: { latitude: l.degreesLatitude, longitude: l.degreesLongitude, name: l.name || '', address: l.address || '' }
    }
  }
  if (m.contactMessage || m.contactsArrayMessage) {
    const lista = m.contactMessage ? [m.contactMessage] : (m.contactsArrayMessage.contacts || [])
    return {
      tipo: 'contacts',
      corpo: lista.map((c) => ({ name: { formatted_name: c.displayName || '' }, phones: telefonesDoVcard(c.vcard) }))
    }
  }
  if (m.reactionMessage) {
    if (!m.reactionMessage.text) return null // reação removida
    return { tipo: 'reaction', corpo: { emoji: m.reactionMessage.text } }
  }
  const resposta = m.buttonsResponseMessage?.selectedDisplayText ||
    m.templateButtonReplyMessage?.selectedDisplayText ||
    m.listResponseMessage?.title
  if (resposta) return { tipo: 'interactive', corpo: { button_reply: { title: resposta } } }
  if (m.protocolMessage || m.senderKeyDistributionMessage || m.messageContextInfo && Object.keys(m).length === 1) {
    return null
  }
  return { tipo: 'unsupported', corpo: {} }
}

// Por que uma mensagem recebida não vai para o ERP (null = deve ir). Usado no diagnóstico.
const STUB_CIPHERTEXT = 2
export function motivoParaIgnorar (msg, agora = Date.now()) {
  if (!msg?.key) return 'semConteudo'
  if (msg.key.fromMe) return 'propria'
  const jid = msg.key.remoteJid || ''
  if (!jid || IGNORAR.some((fim) => jid.endsWith(fim))) return 'grupoOuStatus'
  if (!msg.message) return msg.messageStubType === STUB_CIPHERTEXT ? 'naoDecifrada' : 'semConteudo'
  const segundos = Number(msg.messageTimestamp || 0)
  if (segundos && agora / 1000 - segundos > 3 * 24 * 3600) return 'antiga'
  if (!converterConteudo(msg.message)) return 'semConteudo'
  return null
}

// Mensagem recebida (Baileys) → payload do webhook da Cloud API, ou null se deve ser ignorada.
export function paraWebhook (msg) {
  if (!msg?.message || msg.key?.fromMe) return null
  const quem = remetente(msg.key)
  if (!quem || !quem.telefone) return null
  const conteudo = converterConteudo(msg.message)
  if (!conteudo) return null
  const mensagem = {
    from: quem.telefone,
    id: msg.key.id,
    timestamp: String(Number(msg.messageTimestamp || 0) || Math.floor(Date.now() / 1000)),
    type: conteudo.tipo,
    [conteudo.tipo]: conteudo.tipo === 'contacts' ? conteudo.corpo : { ...conteudo.corpo }
  }
  if (conteudo.temMidia) mensagem[conteudo.tipo].id = msg.key.id // o ERP baixa o arquivo pelo id da mensagem
  return {
    jid: quem.jid,
    lid: quem.lid || null,
    telefone: quem.telefone,
    temMidia: Boolean(conteudo.temMidia),
    payload: {
      object: 'whatsapp_business_account',
      entry: [{
        changes: [{
          value: {
            contacts: [{ wa_id: quem.telefone, profile: { name: msg.pushName || '' } }],
            messages: [mensagem]
          }
        }]
      }]
    }
  }
}

// Status de uma mensagem enviada (1 pendente, 2 enviada, 3 entregue, 4 lida, 5 ouvida).
const STATUS = { 2: 'sent', 3: 'delivered', 4: 'read', 5: 'read' }

export function statusParaWebhook (atualizacao) {
  const codigo = atualizacao?.update?.status
  if (!atualizacao?.key?.fromMe || !STATUS[codigo]) return null
  return {
    object: 'whatsapp_business_account',
    entry: [{ changes: [{ value: { statuses: [{ id: atualizacao.key.id, status: STATUS[codigo] }] } }] }]
  }
}

// Monta o conteúdo a enviar pelo Baileys a partir do pedido do ERP.
// Áudio em OGG/Opus vai como mensagem de voz (o "microfone" do WhatsApp); outros formatos de
// áudio (MP3, M4A...) vão como arquivo de áudio, que o WhatsApp não aceita como voz.
export function ehMensagemDeVoz (mime, voz) {
  return Boolean(voz) && /^audio\/ogg/i.test(String(mime || ''))
}

export function conteudoParaEnvio ({ texto, arquivo, mime, nome, tipo, voz }) {
  if (!arquivo) return { text: String(texto || '') }
  const buffer = Buffer.from(arquivo, 'base64')
  const legenda = texto ? { caption: String(texto) } : {}
  if (tipo === 'image') return { image: buffer, mimetype: mime, ...legenda }
  if (tipo === 'video') return { video: buffer, mimetype: mime, ...legenda }
  if (tipo === 'audio') {
    if (ehMensagemDeVoz(mime, voz)) return { audio: buffer, mimetype: 'audio/ogg; codecs=opus', ptt: true }
    return { audio: buffer, mimetype: mime, ptt: false }
  }
  return { document: buffer, mimetype: mime || 'application/octet-stream', fileName: nome || 'arquivo', ...legenda }
}

// Aviso de ligação (evento "call" do Baileys) → payload do webhook no formato da Meta (campo
// "calls"). O ERP avisa a equipe e registra a ligação; a voz continua no celular. Além do
// "connect" e "terminate" da Meta, vão também "accept" (atendida no celular), "reject" e
// "timeout" (ninguém atendeu).
const EVENTO_LIGACAO = { offer: 'connect', accept: 'accept', reject: 'reject', timeout: 'timeout', terminate: 'terminate' }

export function ligacaoParaWebhook (call, telefone) {
  if (!call?.id || call.isGroup || !telefone) return null
  // Ligação que tocou enquanto o serviço estava desconectado: já acabou sem ninguém atender.
  const evento = call.offline && call.status === 'offer' ? 'timeout' : EVENTO_LIGACAO[call.status]
  if (!evento) return null
  const data = call.date ? new Date(call.date) : new Date()
  return {
    object: 'whatsapp_business_account',
    entry: [{
      changes: [{
        field: 'calls',
        value: {
          contacts: [{ wa_id: telefone, profile: { name: '' } }],
          calls: [{
            id: String(call.id),
            from: telefone,
            event: evento,
            direction: 'USER_INITIATED',
            timestamp: String(Math.floor((Number.isNaN(data.getTime()) ? Date.now() : data.getTime()) / 1000)),
            is_video: Boolean(call.isVideo)
          }]
        }
      }]
    }]
  }
}
