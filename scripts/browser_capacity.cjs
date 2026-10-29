const assert = require('node:assert/strict')
const crypto = require('node:crypto')
const fs = require('node:fs')
const http = require('node:http')
const path = require('node:path')
const { request } = require('playwright')

const cases = [
  { format: 'CSV', file: process.env.ETL_AI_CAPACITY_CSV || '.state/p2-parser/capacity.csv', bytes: 500000000,
    digest: '5e7be67c1072734af078e0a9fdba0e294bcdec4ba1c58a890f607c30224a0a24', rows: 500000 },
  { format: 'XLSX', file: process.env.ETL_AI_CAPACITY_XLSX || '.state/p2-xlsx/capacity.xlsx', bytes: 100000000,
    digest: '4c71699ab24e42cb5131603f6923956bb1bf0d2ef0b8348cec90a6edac6623b5', rows: 100000 },
]

async function streamHash(file) {
  const hash = crypto.createHash('sha256')
  for await (const chunk of fs.createReadStream(file)) hash.update(chunk)
  return hash.digest('hex')
}

async function downloadHash(origin, endpoint, cookies, bytes, digest) {
  const cookie = cookies.map(c => `${c.name}=${c.value}`).join('; ')
  return new Promise((resolve, reject) => {
    const req = http.get(origin + '/api' + endpoint, { headers: { Cookie: cookie } }, response => {
      if (response.statusCode !== 200) { response.resume(); reject(new Error(`download HTTP ${response.statusCode}`)); return }
      assert.equal(Number(response.headers['content-length']), bytes)
      assert.equal(response.headers.etag, `"${digest}"`)
      const hash = crypto.createHash('sha256')
      let size = 0
      response.on('data', chunk => { size += chunk.length; hash.update(chunk) })
      response.on('end', () => {
        try { assert.equal(size, bytes); assert.equal(hash.digest('hex'), digest); resolve(true) } catch (error) { reject(error) }
      })
      response.on('error', reject)
    })
    req.on('error', reject)
  })
}

;(async () => {
  const origin = process.env.ETL_AI_BROWSER_ORIGIN
  const state = process.env.ETL_AI_BROWSER_STATE
  assert(origin && state)
  for (const item of cases) {
    assert.equal(fs.statSync(item.file).size, item.bytes, `${item.format} fixture size`)
    assert.equal(await streamHash(item.file), item.digest, `${item.format} fixture digest`)
  }
  const context = await request.newContext({ baseURL: origin, extraHTTPHeaders: { Origin: origin }, timeout: 120000 })
  try {
    const activation = new URL(fs.readFileSync(path.join(state, 'activation.txt'), 'utf8').trim())
    const password = crypto.randomBytes(24).toString('base64url')
    let response = await context.post('/api/auth/activate', { data: {
      token: decodeURIComponent(activation.hash.slice('#activate='.length)), username: 'owner', password,
    } })
    assert.equal(response.status(), 200, await response.text())
    response = await context.post('/api/auth/login', { data: { username: 'owner', password } })
    assert.equal(response.status(), 200, await response.text())
    const login = await response.json()
    const csrf = login.csrf_token
    async function call(method, endpoint, body, expected) {
      const headers = { 'X-CSRF-Token': csrf, 'Idempotency-Key': crypto.randomUUID() }
      const options = { headers, data: body }
      const result = await context[method.toLowerCase()]('/api' + endpoint, options)
      const value = await result.json()
      assert.equal(result.status(), expected, `${method} ${endpoint}: ${JSON.stringify(value)}`)
      return value
    }
    const project = await call('POST', '/projects', { name: 'P2 容量驗收', owner_id: login.user.id }, 201)
    const base = '/projects/' + project.id
    await call('PUT', base + '/members/' + login.user.id, { roles: ['editor', 'source_owner', 'data_reader'] }, 200)
    const job = await call('POST', base + '/jobs', { name: '最大來源容量合成驗收' }, 201)
    const evidence = []
    for (const item of cases) {
      const start = Date.now()
      const intake = await call('POST', base + '/jobs/' + job.id + '/intakes', {
        filename: path.basename(item.file), format: item.format, sheet_name: item.format === 'XLSX' ? 'Data' : null,
        header_row: 1, size_bytes: item.bytes, digest: item.digest,
      }, 201)
      const fd = fs.openSync(item.file, 'r')
      const buffer = Buffer.alloc(524288)
      let offset = 0
      try {
        while (offset < item.bytes) {
          const size = fs.readSync(fd, buffer, 0, Math.min(buffer.length, item.bytes - offset), offset)
          assert(size > 0)
          const chunk = await call('PUT', base + '/intakes/' + intake.id + '/chunks/' + offset, buffer.subarray(0, size), 200)
          offset += size
          assert.equal(chunk.received_bytes, offset)
          if (offset % (50 * 1024 * 1024) < size) console.log(`${item.format} HTTP ${offset}/${item.bytes}`)
        }
      } finally { fs.closeSync(fd) }
      const sealed = await call('POST', base + '/intakes/' + intake.id + '/finalize', {}, 200)
      assert.equal(sealed.expected_bytes, item.bytes)
      assert.equal(sealed.expected_digest, item.digest)
      let proof
      for (let attempt = 0; attempt < 400; attempt++) {
        const result = await context.get('/api' + base + '/intakes/' + intake.id + '/discovery')
        assert.equal(result.status(), 200)
        proof = await result.json()
        if (['VALID', 'INVALID', 'UNKNOWN', 'FAILED'].includes(proof.status)) break
        await new Promise(resolve => setTimeout(resolve, 3000))
      }
      assert.equal(proof?.status, 'VALID', JSON.stringify(proof))
      const parsed = proof.receipt.result.result
      assert.equal(parsed.bytes, item.bytes)
      assert.equal(parsed.digest, item.digest)
      assert.equal(parsed.row_count, item.rows)
      assert.equal(parsed.sample_policy, 'NO_VALUES_IN_DISCOVERY')
      assert.equal(Object.hasOwn(parsed, 'preview'), false)
      await downloadHash(origin, base + '/intakes/' + intake.id + '/download', (await context.storageState()).cookies, item.bytes, item.digest)
      evidence.push({ format: item.format, bytes: item.bytes, digest: item.digest, row_count: parsed.row_count,
        intake_id: intake.id, parser_status: proof.status, http_download_verified: true, elapsed_seconds: Math.round((Date.now() - start) / 1000) })
      console.log(`${item.format} HTTP transfer, parser and download PASS`)
    }
    fs.writeFileSync(path.join(state, 'capacity-result.json'), JSON.stringify({ status: 'PASS', cases: evidence }, null, 2))
  } finally { await context.dispose() }
})().catch(error => { console.error(error); process.exitCode = 1 })
