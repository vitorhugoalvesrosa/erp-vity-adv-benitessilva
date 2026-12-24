import { test } from 'node:test'
import assert from 'node:assert/strict'
import { estadoDaSessao } from '../banco.mjs'

// Postgres de mentira: só as consultas usadas pela sessão.
function poolFalso () {
  const linhas = new Map()
  return {
    linhas,
    async query (sql, params = []) {
      if (sql.startsWith('select valor')) return { rows: linhas.has(params[0]) ? [{ valor: linhas.get(params[0]) }] : [] }
      if (sql.trim().startsWith('insert into wa_gateway_estado')) { linhas.set(params[0], params[1]); return { rows: [] } }
      if (sql.includes('starts_with')) return { rows: [...linhas.keys()].filter((c) => c.startsWith(params[0])).map((chave) => ({ chave })) }
      if (sql.includes('where chave = $1')) { linhas.delete(params[0]); return { rows: [] } }
      if (sql.includes('like $1')) {
        const prefixo = params[0].slice(0, -1)
        for (const chave of [...linhas.keys()]) if (chave.startsWith(prefixo)) linhas.delete(chave)
        return { rows: [] }
      }
      throw new Error(`consulta inesperada: ${sql}`)
    }
  }
}

test('credenciais e chaves sobrevivem a um reinício (Buffers incluídos)', async () => {
  const pool = poolFalso()
  const primeira = await estadoDaSessao(pool, 'principal')
  assert.equal(primeira.temSessao, false)
  primeira.state.creds.me = { id: '5521999998888:1@s.whatsapp.net' }
  await primeira.salvarCredenciais()
  await primeira.state.keys.set({ 'pre-key': { 1: { public: Buffer.from([1, 2, 3]), private: Buffer.from([4, 5]) } } })

  const depois = await estadoDaSessao(pool, 'principal') // novo processo
  assert.equal(depois.temSessao, true)
  assert.equal(depois.state.creds.me.id, '5521999998888:1@s.whatsapp.net')
  assert.ok(Buffer.isBuffer(depois.state.creds.noiseKey.private))
  assert.deepEqual(
    primeira.state.creds.signedIdentityKey.public, depois.state.creds.signedIdentityKey.public
  )
  const { 1: chave } = await depois.state.keys.get('pre-key', ['1'])
  assert.deepEqual([...chave.public], [1, 2, 3])

  await depois.state.keys.set({ 'pre-key': { 1: null } })
  assert.equal((await depois.state.keys.get('pre-key', ['1']))[1], null)
  await depois.limpar()
  assert.equal(pool.linhas.size, 0)
  assert.equal((await estadoDaSessao(pool, 'principal')).temSessao, false)
})

test('lista os ids guardados de um tipo (a Baileys 7 usa ao passar as sessões para o LID)', async () => {
  const { state } = await estadoDaSessao(poolFalso(), 'principal')
  await state.keys.set({ session: { '5521999998888.0': { a: 1 }, '5521999998888.12': { a: 2 } }, 'lid-mapping': { 5521999998888: '123' } })
  const ids = []
  for await (const id of state.keys.listIds('session')) ids.push(id)
  assert.deepEqual(ids.sort(), ['5521999998888.0', '5521999998888.12'])
})
