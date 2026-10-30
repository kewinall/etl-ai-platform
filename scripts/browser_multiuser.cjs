const assert = require('node:assert/strict')
const crypto = require('node:crypto')
const fs = require('node:fs')
const path = require('node:path')

async function call(page, method, endpoint, body, version) {
  return page.evaluate(async ({ method, endpoint, body, version, key }) => {
    const headers = { Accept: 'application/json' }
    if (method !== 'GET') {
      headers['Content-Type'] = 'application/json'
      headers['Idempotency-Key'] = key
      headers['X-CSRF-Token'] = decodeURIComponent(document.cookie.split('; ').find(c => c.startsWith('etl_csrf='))?.split('=')[1] ?? '')
    }
    if (version !== undefined) headers['If-Match'] = `"${version}"`
    const response = await fetch('/api' + endpoint, { method, headers, credentials: 'same-origin', body: body === undefined ? undefined : JSON.stringify(body) })
    return { status: response.status, body: await response.json() }
  }, { method, endpoint, body, version, key: crypto.randomBytes(16).toString('hex') })
}

function accepted(result, status) {
  assert.equal(result.status, status, result.body?.error?.code ?? 'unexpected HTTP status')
  return result.body
}

async function account(browser, origin, name, token) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 } })
  const page = await context.newPage()
  page.setDefaultTimeout(12000)
  const password = crypto.randomBytes(24).toString('base64url')
  await page.goto(origin + '/#activate=' + encodeURIComponent(token))
  await page.getByLabel('帳號', { exact: true }).fill(name)
  await page.getByLabel('新密碼（12–128 個字元）', { exact: true }).fill(password)
  await page.getByLabel('再次輸入新密碼').fill(password)
  await page.getByRole('button', { name: '完成帳號設定', exact: true }).click()
  await page.getByText('帳號設定完成，請使用新密碼登入。').waitFor()
  await page.getByLabel('密碼', { exact: true }).fill(password)
  await page.getByRole('button', { name: '登入', exact: true }).click()
  await page.getByRole('button', { name: '作業與修訂', exact: true }).waitFor()
  return { context, page }
}

async function review(page, jobName, stage) {
  await page.getByRole('button', { name: '審核中心', exact: true }).click()
  await page.getByLabel('顯示狀態').selectOption('PENDING')
  const item = page.locator('article.review-card').filter({ has: page.getByRole('heading', { name: `${jobName} · S${stage}`, exact: true }) })
  await item.getByRole('button', { name: '查看送審規格與差異' }).click()
  await item.getByLabel('我已核對送審規格、固定證據及 TRIAL 環境').check()
  const approve = item.getByRole('button', { name: '核准此修訂' })
  await approve.click({ trial: true })
  await approve.focus()
  await page.keyboard.press('Enter')
  try {
    await item.waitFor({ state: 'detached', timeout: 30000 })
  } catch (error) {
    const card = await item.innerText().catch(() => 'card unavailable')
    const notices = await page.locator('.notice.error').allTextContents()
    throw new Error(`S${stage} review did not leave PENDING: ${JSON.stringify({ card: card.slice(0, 1200), notices })}`, { cause: error })
  }
}

async function runMultiUser({ browser, owner, origin, state }) {
  const contexts = []
  try {
    const session = accepted(await call(owner, 'GET', '/auth/session'), 200)
    const projects = accepted(await call(owner, 'GET', '/projects'), 200)
    const project = projects.find(p => p.name === '瀏覽器合成驗收')
    assert(project, 'base project missing')
    const base = '/projects/' + project.id
    const environment = accepted(await call(owner, 'GET', base + '/environments'), 200).find(e => e.name === '合成試用')
    assert(environment, 'trial environment missing')
    const second = accepted(await call(owner, 'POST', '/projects', { name: '多人隔離驗收', owner_id: session.user.id }), 201)
    const identities = {}
    for (const [name, roles] of Object.entries({ provider2: ['source_owner'], dataowner2: ['source_owner'], editor2: ['editor', 'data_reader'], reviewer2: ['reviewer', 'data_reader'], observer2: ['viewer'] })) {
      const created = accepted(await call(owner, 'POST', '/admin/users', { username: name, eligible_roles: roles }), 201)
      accepted(await call(owner, 'PUT', base + '/members/' + created.user.id, { roles }), 200)
      if (name === 'reviewer2') accepted(await call(owner, 'PUT', base + '/environments/' + environment.id + '/grants/' + created.user.id, { actions: ['review'] }), 200)
      identities[name] = { id: created.user.id, token: created.activation_token }
    }
    const people = {}
    for (const [name, user] of Object.entries(identities)) {
      people[name] = await account(browser, origin, name, user.token)
      contexts.push(people[name].context)
    }
    const provider = people.provider2.page
    const dataowner = people.dataowner2.page
    const editor = people.editor2.page
    const reviewer = people.reviewer2.page
    const observer = people.observer2.page
    assert.equal((await call(provider, 'GET', '/projects/' + second.id + '/jobs')).status, 403)
    const jobName = '多人合成驗收作業'
    const job = accepted(await call(editor, 'POST', base + '/jobs', { name: jobName }), 201)
    const requirement = accepted(await call(editor, 'POST', base + '/jobs/' + job.id + '/revisions', {
      spec: { requirements: '保留合成客戶欄位', sources: [{ name: 'multi-customers', fields: ['region', 'customer_id'] }], target: 'synthetic.multi_customers' },
    }, 0), 201)
    const source = accepted(await call(editor, 'POST', base + '/jobs/' + job.id + '/sources', {
      name: 'multi-customers', data_nature: '合成資料', format: 'CSV', required: true,
      owner_user_id: identities.dataowner2.id,
      fields: [{ name: 'region', type: 'STRING', nullable: false, classification: 'INTERNAL' },
        { name: 'customer_id', type: 'INT64', nullable: false, classification: 'INTERNAL' }],
    }), 201)
    await provider.reload()
    await provider.getByRole('button', { name: jobName }).click()
    const upload = provider.getByRole('region', { name: '來源檔案與批次' })
    await upload.getByLabel('上傳來源').selectOption({ label: 'multi-customers · CSV' })
    await upload.getByLabel('資料日期', { exact: true }).fill('2026-10-29')
    await upload.getByLabel('批次代號', { exact: true }).fill('MULTI')
    await upload.getByLabel('選擇來源檔案').setInputFiles({ name: 'multi.csv', mimeType: 'text/csv', buffer: Buffer.from('region,customer_id\n北區,1\n') })
    await upload.getByLabel('我確認此檔案屬於所選來源、資料日期與批次').check()
    await upload.getByRole('button', { name: '檢查並上傳檔案' }).click()
    await upload.getByText('檔案狀態：驗證通過', { exact: true }).waitFor({ timeout: 60000 })
    assert.equal(await upload.getByRole('button', { name: '資料負責人確認來源' }).count(), 0)
    const uploaded = accepted(await call(provider, 'GET', base + '/sources/' + source.source_id + '/uploads'), 200)[0]
    await dataowner.reload()
    await dataowner.getByRole('button', { name: jobName }).click()
    const ownerUpload = dataowner.getByRole('region', { name: '來源檔案與批次' })
    await ownerUpload.getByLabel('上傳來源').selectOption({ label: 'multi-customers · CSV' })
    await ownerUpload.getByLabel('資料日期', { exact: true }).fill('2026-10-29')
    await ownerUpload.getByLabel('批次代號', { exact: true }).fill('MULTI')
    await ownerUpload.getByText(/此來源上傳紀錄/).click()
    await ownerUpload.getByRole('button', { name: '查看／續傳 multi.csv' }).click()
    await ownerUpload.getByLabel('我已核對來源規格、欄位分類、原檔指紋與樣本使用範圍').check()
    await ownerUpload.getByRole('button', { name: '資料負責人確認來源' }).click()
    await ownerUpload.getByText('資料負責人確認已固定保存。').waitFor()
    accepted(await call(editor, 'POST', base + '/sources/' + source.source_id + '/active-upload', {
      business_date: '2026-10-29', batch_code: 'MULTI', upload_id: uploaded.id,
    }, 0), 201)
    const evidence = accepted(await call(editor, 'POST', base + '/artifacts', {
      revision_id: requirement.id, filename: 'multi-requirements.txt', content: '合成欄位及原檔由不同人核對。',
    }), 201)
    const s2 = accepted(await call(editor, 'POST', base + '/jobs/' + job.id + '/reviews', {
      revision_id: requirement.id, environment_id: environment.id, stage: 2,
      evidence: [{ artifact_id: evidence.id, kind: 'requirements' }], reviewer_id: identities.reviewer2.id,
    }), 201)
    assert(s2.fingerprint)
    await review(reviewer, jobName, 2)
    const design = accepted(await call(editor, 'POST', base + '/jobs/' + job.id + '/design/revisions', {
      requirement_revision_id: requirement.id,
      design: { schema_version: 1, requirements: [{ id: 'R1', text: '保留合成客戶欄位', acceptance: '原值與型別保持一致' }],
        sources: [{ id: 'input', source_id: source.source_id, contract_revision_id: source.id }],
        rules: [{ id: 'output', op: 'SELECT', input: 'input', requirement_ids: ['R1'],
          columns: [{ source: 'region', target: 'region' }, { source: 'customer_id', target: 'customer_id' }] }],
        output: 'output', target: { connection_ref: 'trial', schema_name: 'synthetic', table_name: 'multi_customers', mode: 'APPEND',
          fields: [{ name: 'region', type: 'STRING', nullable: false }, { name: 'customer_id', type: 'INT64', nullable: false }], error_policy: 'REJECT_BATCH' } },
    }, 0), 201)
    accepted(await call(editor, 'POST', base + '/jobs/' + job.id + '/design/revisions/' + design.id + '/intent', {
      design_digest: design.design_digest, confirmed: true, metrics: [],
    }, 1), 201)
    accepted(await call(editor, 'POST', base + '/jobs/' + job.id + '/reviews', {
      revision_id: requirement.id, environment_id: environment.id, stage: 3,
      design_revision_id: design.id, evidence: [], reviewer_id: identities.reviewer2.id,
    }), 201)
    await reviewer.getByRole('button', { name: '作業與修訂', exact: true }).click()
    await reviewer.getByRole('button', { name: '審核中心', exact: true }).click()
    await review(reviewer, jobName, 3)
    await reviewer.getByLabel('顯示狀態').selectOption('APPROVED')
    await reviewer.setViewportSize({ width: 390, height: 844 })
    assert(await reviewer.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'multiuser review horizontal overflow')
    await reviewer.screenshot({ path: path.join(state, 'multiuser-review-390.png'), fullPage: true })
    const testset = accepted(await call(editor, 'POST', base + '/jobs/' + job.id + '/testset/revisions', {
      design_revision_id: design.id, plan: { schema_version: 1, cases: [
        { id: 'positive', purpose: '保留合成欄位', requirement_ids: ['R1'],
          samples: { [source.source_id]: [{ region: '北區', customer_id: '1' }] },
          expected: { kind: 'ROWS', rows: [{ region: '北區', customer_id: '1' }], ordered: false } },
        { id: 'negative', purpose: '拒絕無效整數', requirement_ids: ['R1'],
          samples: { [source.source_id]: [{ region: '北區', customer_id: 'invalid' }] },
          expected: { kind: 'ERROR', code: 'INTEGER_INVALID' } },
      ] },
    }, 0), 201)
    assert(testset.digest)
    await reviewer.reload()
    await reviewer.getByRole('button', { name: '作業與修訂', exact: true }).click()
    await reviewer.getByRole('button', { name: jobName }).click()
    const answers = reviewer.getByRole('region', { name: '測試集編輯' })
    const testsetDetails = answers.locator('details').first()
    try {
      for (let attempt = 0; attempt < 3; attempt++) {
        if (await testsetDetails.getAttribute('open') === null) await testsetDetails.locator('summary').first().click()
        try {
          await answers.getByLabel('我已逐項核對目前環境的樣本與預期答案').check({ timeout: 4000 })
          break
        } catch (error) {
          if (attempt === 2) throw error
        }
      }
    } catch (error) {
      fs.writeFileSync(path.join(state, 'multiuser-oracle-debug.txt'),
        (await reviewer.locator('body').innerText()).slice(0, 12000))
      throw error
    }
    await answers.getByRole('button', { name: '確認預期答案', exact: true }).click()
    await answers.getByText('此環境的預期答案已人工確認。').waitFor()
    await answers.getByRole('button', { name: '執行樣本評估' }).click()
    await answers.getByRole('heading', { name: '評估結果：PASS' }).waitFor()
    assert(await reviewer.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'multiuser oracle horizontal overflow')
    await reviewer.screenshot({ path: path.join(state, 'multiuser-oracle-390.png'), fullPage: true })
    assert.equal((await call(provider, 'POST', base + '/jobs', { name: 'forbidden' })).status, 403)
    assert.equal((await call(observer, 'GET', base + '/jobs/' + job.id + '/testset')).status, 403)
    accepted(await call(owner, 'PUT', base + '/members/' + identities.provider2.id, { roles: [] }), 200)
    assert.equal((await call(provider, 'GET', base + '/uploads/' + uploaded.id)).status, 403)
    assert.equal((await call(provider, 'GET', base + '/jobs')).status, 403)
    fs.writeFileSync(path.join(state, 'multiuser-result.json'), JSON.stringify({ status: 'PASS', users: ['provider2', 'dataowner2', 'editor2', 'reviewer2', 'observer2'],
      separate_source_upload_and_owner_confirmation: true, separate_s2_s3_reviewer: true, separate_oracle_reviewer: true, cross_project_denied: true,
      data_read_denied: true, revoke_denied: true, viewport: [1280, 390] }, null, 2))
  } finally { for (const context of contexts) await context.close() }
}

module.exports = { runMultiUser }
