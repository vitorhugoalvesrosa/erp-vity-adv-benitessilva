// Guarda a sessão do WhatsApp no Postgres (e não em arquivos): assim ela entra no backup do banco
// e sobrevive a reinstalações, sem precisar ler o QR code de novo.
import pg from 'pg'
import { BufferJSON, initAuthCreds, proto } from '@whiskeysockets/baileys'

export function criarPool (url) {
  return new pg.Pool({
    connectionString: url,
    ssl: /sslmode=disable|localhost|127\.0\.0\.1/.test(url) ? false : { rejectUnauthorized: false },
    max: 4
  })
}

export async function prepararTabelas (pool) {
  await pool.query(`
    create table if not exists wa_gateway_estado (
      chave text primary key, valor text not null, atualizado_em timestamptz not null default now());
    create table if not exists wa_gateway_mensagens (
      id text primary key, dados text not null, criada_em timestamptz not null default now());
    create table if not exists wa_gateway_contatos (
      telefone text primary key, jid text not null, atualizado_em timestamptz not null default now());
    create table if not exists wa_gateway_fila (
      id bigserial primary key, payload text not null, tentativas int not null default 0,
      criada_em timestamptz not null default now());
  `)
  // Arquivos recebidos ficam disponíveis por 60 dias; depois disso o ERP mostra "expirado".
  await pool.query("delete from wa_gateway_mensagens where criada_em < now() - interval '60 days'")
}

export async function estadoDaSessao (pool, sessao) {
  const prefixo = `${sessao}:`
  const ler = async (chave) => {
    const { rows } = await pool.query('select valor from wa_gateway_estado where chave = $1', [prefixo + chave])
    return rows[0] ? JSON.parse(rows[0].valor, BufferJSON.reviver) : null
  }
  const gravar = (chave, valor) => pool.query(
    `insert into wa_gateway_estado (chave, valor) values ($1, $2)
     on conflict (chave) do update set valor = excluded.valor, atualizado_em = now()`,
    [prefixo + chave, JSON.stringify(valor, BufferJSON.replacer)]
  )
  const apagar = (chave) => pool.query('delete from wa_gateway_estado where chave = $1', [prefixo + chave])

  const creds = (await ler('creds')) || initAuthCreds()
  return {
    state: {
      creds,
      keys: {
        get: async (tipo, ids) => {
          const dados = {}
          await Promise.all(ids.map(async (id) => {
            let valor = await ler(`${tipo}-${id}`)
            if (tipo === 'app-state-sync-key' && valor) {
              // Baileys 7 trocou fromObject por create; mantém as duas formas.
              const Tipo = proto.Message.AppStateSyncKeyData
              valor = Tipo.fromObject ? Tipo.fromObject(valor) : Tipo.create(valor)
            }
            dados[id] = valor
          }))
          return dados
        },
        set: async (dados) => {
          const tarefas = []
          for (const tipo of Object.keys(dados)) {
            for (const id of Object.keys(dados[tipo])) {
              const valor = dados[tipo][id]
              tarefas.push(valor ? gravar(`${tipo}-${id}`, valor) : apagar(`${tipo}-${id}`))
            }
          }
          await Promise.all(tarefas)
        },
        // A Baileys 7 passa as sessões do telefone para o LID do contato. Nas sessões criadas pela
        // versão 6 ela só descobre os aparelhos do contato listando os ids guardados.
        listIds: async function * (tipo) {
          const inicio = `${prefixo}${tipo}-`
          const { rows } = await pool.query('select chave from wa_gateway_estado where starts_with(chave, $1)', [inicio])
          for (const { chave } of rows) yield chave.slice(inicio.length)
        }
      }
    },
    salvarCredenciais: () => gravar('creds', creds),
    temSessao: Boolean(creds.registered || creds.me),
    limpar: () => pool.query('delete from wa_gateway_estado where chave like $1', [`${prefixo}%`])
  }
}

export async function guardarMensagem (pool, msg) {
  await pool.query(
    'insert into wa_gateway_mensagens (id, dados) values ($1, $2) on conflict (id) do nothing',
    [msg.key.id, JSON.stringify(msg, BufferJSON.replacer)]
  )
}

export async function lerMensagem (pool, id) {
  const { rows } = await pool.query('select dados from wa_gateway_mensagens where id = $1', [id])
  return rows[0] ? JSON.parse(rows[0].dados, BufferJSON.reviver) : null
}

export async function guardarContato (pool, telefone, jid) {
  await pool.query(
    `insert into wa_gateway_contatos (telefone, jid) values ($1, $2)
     on conflict (telefone) do update set jid = excluded.jid, atualizado_em = now()`,
    [telefone, jid]
  )
}

export async function jidDoContato (pool, telefone) {
  const { rows } = await pool.query('select jid from wa_gateway_contatos where telefone = $1', [telefone])
  return rows[0]?.jid || null
}
