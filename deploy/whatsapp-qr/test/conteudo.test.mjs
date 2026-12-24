import { test } from 'node:test'
import assert from 'node:assert/strict'
import { conteudoParaEnvio, ligacaoParaWebhook, paraWebhook, remetente, statusParaWebhook } from '../conteudo.mjs'

const base = (message, key = {}) => ({
  key: { remoteJid: '5521999998888@s.whatsapp.net', id: 'ABC123', fromMe: false, ...key },
  pushName: 'Maria',
  messageTimestamp: 1764500000,
  message
})

test('texto vira mensagem no formato da Cloud API', () => {
  const r = paraWebhook(base({ conversation: 'Olá, preciso de ajuda' }))
  const value = r.payload.entry[0].changes[0].value
  assert.equal(r.telefone, '5521999998888')
  assert.deepEqual(value.contacts, [{ wa_id: '5521999998888', profile: { name: 'Maria' } }])
  assert.deepEqual(value.messages[0], {
    from: '5521999998888', id: 'ABC123', timestamp: '1764500000', type: 'text', text: { body: 'Olá, preciso de ajuda' }
  })
})

test('documento dentro de mensagem temporária traz nome, legenda e id para baixar', () => {
  const r = paraWebhook(base({
    ephemeralMessage: { message: { documentWithCaptionMessage: { message: { documentMessage: {
      mimetype: 'application/pdf; charset=binary', fileName: 'rg.pdf', caption: 'Meu RG'
    } } } } }
  }))
  const msg = r.payload.entry[0].changes[0].value.messages[0]
  assert.equal(r.temMidia, true)
  assert.deepEqual(msg.document, { mime_type: 'application/pdf', caption: 'Meu RG', filename: 'rg.pdf', id: 'ABC123' })
})

test('ignora grupos, status, mensagens próprias e confirmações', () => {
  assert.equal(paraWebhook(base({ conversation: 'oi' }, { remoteJid: '123@g.us' })), null)
  assert.equal(paraWebhook(base({ conversation: 'oi' }, { remoteJid: 'status@broadcast' })), null)
  assert.equal(paraWebhook(base({ conversation: 'oi' }, { fromMe: true })), null)
  assert.equal(paraWebhook(base({ protocolMessage: { type: 0 } })), null)
})

test('contato com LID usa o telefone real quando o WhatsApp informa', () => {
  assert.deepEqual(
    remetente({ remoteJid: '1234567@lid', senderPn: '5521988887777@s.whatsapp.net' }),
    { telefone: '5521988887777', jid: '5521988887777@s.whatsapp.net', lid: '1234567@lid' }
  )
  assert.equal(remetente({ remoteJid: '1234567@lid', remoteJidAlt: '5521988887777@s.whatsapp.net' }).telefone, '5521988887777')
  assert.deepEqual(remetente({ remoteJid: '1234567@lid' }), { telefone: '1234567', jid: '1234567@lid' })
})

test('localização, contato e reação', () => {
  const loc = paraWebhook(base({ locationMessage: { degreesLatitude: -22.9, degreesLongitude: -43.2, name: 'Fórum' } }))
  assert.equal(loc.payload.entry[0].changes[0].value.messages[0].location.latitude, -22.9)
  const contato = paraWebhook(base({ contactMessage: { displayName: 'João', vcard: 'BEGIN:VCARD\nTEL;type=CELL:+55 21 99999-0000\nEND:VCARD' } }))
  assert.deepEqual(contato.payload.entry[0].changes[0].value.messages[0].contacts, [
    { name: { formatted_name: 'João' }, phones: [{ phone: '+55 21 99999-0000' }] }
  ])
  const reacao = paraWebhook(base({ reactionMessage: { text: '👍' } }))
  assert.equal(reacao.payload.entry[0].changes[0].value.messages[0].reaction.emoji, '👍')
})

test('status de entrega das mensagens enviadas', () => {
  assert.deepEqual(statusParaWebhook({ key: { id: 'X', fromMe: true }, update: { status: 4 } }).entry[0].changes[0].value.statuses,
    [{ id: 'X', status: 'read' }])
  assert.equal(statusParaWebhook({ key: { id: 'X', fromMe: false }, update: { status: 4 } }), null)
})

test('conteúdo para enviar: texto e arquivos', () => {
  assert.deepEqual(conteudoParaEnvio({ texto: 'oi' }), { text: 'oi' })
  const doc = conteudoParaEnvio({ arquivo: Buffer.from('PDF').toString('base64'), mime: 'application/pdf', nome: 'a.pdf', tipo: 'document', texto: 'Segue' })
  assert.equal(doc.document.toString(), 'PDF')
  assert.equal(doc.fileName, 'a.pdf')
  assert.equal(doc.caption, 'Segue')
})

test('motivo para ignorar: decifragem, grupo, própria, antiga e normal', async () => {
  const { motivoParaIgnorar } = await import('../conteudo.mjs')
  const agora = 1764500000 * 1000
  assert.equal(motivoParaIgnorar(base({ conversation: 'oi' }), agora), null)
  assert.equal(motivoParaIgnorar({ key: { remoteJid: '5521@s.whatsapp.net', id: 'X' }, messageStubType: 2, messageStubParameters: ['No session'] }, agora), 'naoDecifrada')
  assert.equal(motivoParaIgnorar(base({ conversation: 'oi' }, { remoteJid: '1@g.us' }), agora), 'grupoOuStatus')
  assert.equal(motivoParaIgnorar(base({ conversation: 'oi' }, { fromMe: true }), agora), 'propria')
  assert.equal(motivoParaIgnorar({ ...base({ conversation: 'oi' }), messageTimestamp: 1764500000 - 5 * 86400 }, agora), 'antiga')
  assert.equal(motivoParaIgnorar(base({ protocolMessage: { type: 0 } }), agora), 'semConteudo')
})

test('jidLimpo remove o sufixo de aparelho', async () => {
  const { jidLimpo } = await import('../conteudo.mjs')
  assert.equal(jidLimpo('5521982628899:12@s.whatsapp.net'), '5521982628899@s.whatsapp.net')
  assert.equal(jidLimpo('123@lid'), '123@lid')
})

test('áudio OGG/Opus gravado vai como mensagem de voz; MP3 vai como arquivo de áudio', () => {
  const arquivo = Buffer.from('OggS').toString('base64')
  const voz = conteudoParaEnvio({ arquivo, mime: 'audio/ogg', tipo: 'audio', voz: true })
  assert.equal(voz.ptt, true)
  assert.equal(voz.mimetype, 'audio/ogg; codecs=opus')
  assert.equal(voz.audio.toString(), 'OggS')
  const mp3 = conteudoParaEnvio({ arquivo, mime: 'audio/mpeg', tipo: 'audio', voz: true })
  assert.equal(mp3.ptt, false)
  assert.equal(mp3.mimetype, 'audio/mpeg')
  const oggSemVoz = conteudoParaEnvio({ arquivo, mime: 'audio/ogg', tipo: 'audio' })
  assert.equal(oggSemVoz.ptt, false)
})

test('ligação recebida vira evento "calls" no formato da Meta', () => {
  const payload = ligacaoParaWebhook(
    { id: 'CALL1', from: '5521999998888@s.whatsapp.net', status: 'offer', date: new Date(1764500000000), isVideo: false },
    '5521999998888'
  )
  const change = payload.entry[0].changes[0]
  assert.equal(change.field, 'calls')
  assert.deepEqual(change.value.calls[0], {
    id: 'CALL1', from: '5521999998888', event: 'connect', direction: 'USER_INITIATED', timestamp: '1764500000', is_video: false
  })
})

test('ligação atendida, recusada, perdida e encerrada', () => {
  const evento = (status, extra = {}) => ligacaoParaWebhook({ id: 'C', status, ...extra }, '5521999998888')?.entry[0].changes[0].value.calls[0].event
  assert.equal(evento('accept'), 'accept')
  assert.equal(evento('reject'), 'reject')
  assert.equal(evento('timeout'), 'timeout')
  assert.equal(evento('terminate'), 'terminate')
  assert.equal(evento('offer', { offline: true }), 'timeout') // tocou com o serviço desconectado
  assert.equal(evento('ringing'), undefined)
  assert.equal(ligacaoParaWebhook({ id: 'G', status: 'offer', isGroup: true }, '5521999998888'), null)
  assert.equal(ligacaoParaWebhook({ id: 'S', status: 'offer' }, ''), null)
})
