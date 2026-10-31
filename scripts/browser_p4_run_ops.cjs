const { chromium } = require('playwright')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const crypto = require('node:crypto')

;(async () => {
  const state = process.env.ETL_AI_BROWSER_STATE
  const password = crypto.randomBytes(24).toString('base64url')
  const browser = await chromium.launch({ executablePath: process.env.ETL_AI_CHROME || '/usr/bin/google-chrome', headless: true })
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
  page.setDefaultTimeout(12000)
  const errors = []
  const absent = process.env.ETL_AI_BROWSER_RECONCILE_VERDICT === 'VERIFIED_ABSENT'
  const verdict = absent ? 'VERIFIED_ABSENT' : 'VERIFIED_COMMITTED'
  const confirmLabel = absent ? '確認未提交並以失敗結案' : '確認已提交並結案'
  page.on('pageerror', error => errors.push(error.message))
  page.on('response', response => { if (response.status() >= 400) errors.push(`${response.status()} ${response.url()}`) })
  try {
    await page.goto(fs.readFileSync(path.join(state, 'activation.txt'), 'utf8').trim())
    await page.getByLabel('帳號', { exact: true }).fill('owner')
    await page.getByLabel('新密碼（12–128 個字元）', { exact: true }).fill(password)
    await page.getByLabel('再次輸入新密碼').fill(password)
    await page.getByRole('button', { name: '完成帳號設定' }).click()
    await page.getByText('帳號設定完成，請使用新密碼登入。').waitFor()
    await page.getByLabel('密碼', { exact: true }).fill(password)
    await page.getByRole('button', { name: '登入', exact: true }).click()
    await page.getByRole('button', { name: '前往平台管理' }).click()
    await page.getByLabel('專案名稱', { exact: true }).fill('P4 Run 畫面驗收')
    await page.getByRole('button', { name: '建立專案', exact: true }).click()
    await page.getByRole('button', { name: '成員與環境', exact: true }).click()
    await page.getByLabel('環境名稱', { exact: true }).fill('合成試用')
    await page.getByRole('button', { name: '建立環境', exact: true }).click()
    await page.getByText('環境已建立。').waitFor()
    const members = page.locator('form.panel').filter({ has: page.getByRole('heading', { name: '專案成員' }) })
    await members.getByLabel('選擇帳號').selectOption({ label: 'owner' })
    await members.getByLabel('資料讀取').check()
    await members.getByLabel('操作').check()
    await members.getByRole('button', { name: '保存專案角色' }).focus()
    await page.keyboard.press('Enter')
    await page.getByText('成員權限已更新。').waitFor()
    const grants = page.locator('form.panel').filter({ has: page.getByRole('heading', { name: '環境權限' }) })
    await grants.getByLabel('授權環境').selectOption({ label: '合成試用 · TRIAL' })
    await grants.getByLabel('授權成員').selectOption({ label: 'owner' })
    await grants.getByLabel('受控操作').check()
    await grants.getByRole('button', { name: '保存環境權限' }).click()
    await page.getByText('環境權限已更新。').waitFor()
    await page.getByRole('button', { name: '作業與修訂', exact: true }).click()
    await page.getByLabel('新增作業名稱').fill('Run 試用作業')
    await page.getByRole('button', { name: '建立作業', exact: true }).click()
    await page.getByText('載入作業…').waitFor({ state: 'hidden' })
    try { await page.getByLabel('您希望完成什麼工作？').fill('使用合成來源驗證一次受控執行流程。') }
    catch (error) { console.error((await page.locator('#workspace-main').innerText()).slice(0, 2200), errors); throw error }
    await page.getByLabel('預期成果與目標').fill('產生合成測試結果。')
    await page.getByLabel('來源 1 名稱', { exact: true }).fill('synthetic_source')
    await page.getByLabel('來源 1 欄位名稱（每行一個）').fill('id\namount')
    await page.getByRole('button', { name: '保存新修訂' }).click()
    await page.getByText('修訂已保存。', { exact: true }).waitFor()
    const s4 = page.locator('section.panel').filter({ has: page.getByRole('heading', { name: 'S4 試用執行審核' }) })
    await s4.getByRole('button', { name: '更新 S4 證據' }).focus()
    await page.keyboard.press('Enter')
    assert.equal(await s4.getByRole('button', { name: '送出 S4 審核' }).isDisabled(), true)
    assert.equal(await s4.getByLabel('固定候選成果').locator('option').count(), 1)
    await page.screenshot({ path: path.join(state, 'p4-s4-blocked-1280.png'), fullPage: true })
    await page.getByRole('button', { name: '工作佇列', exact: true }).click()
    const runs = page.locator('section.panel').filter({ has: page.getByRole('heading', { name: '一次試用執行確認' }) })
    await runs.getByText('一次執行授權尚未開放。', { exact: false }).waitFor()
    const jobValue = await runs.getByLabel('作業').locator('option').filter({ hasText: 'Run 試用作業' }).getAttribute('value')
    await runs.getByLabel('作業').selectOption(jobValue)
    await runs.getByText('此作業與環境尚無執行確認。').waitFor()
    assert.equal(await runs.getByRole('button', { name: '保存一次執行確認' }).count(), 0)
    assert.equal(await runs.getByRole('button', { name: '排入試用工作' }).count(), 0)
    await page.screenshot({ path: path.join(state, 'p4-run-blocked-1280.png'), fullPage: true })
    await page.setViewportSize({ width: 390, height: 844 })
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Run UI horizontal overflow')
    await runs.getByRole('button', { name: '更新執行確認' }).focus()
    await page.keyboard.press('Enter')
    await runs.getByText('此作業與環境尚無執行確認。').waitFor()
    await page.screenshot({ path: path.join(state, 'p4-run-blocked-390.png'), fullPage: true })
    // The live trial keeps P4 dispatch off. Exercise the conditional UI with
    // scoped synthetic responses; backend authorization is tested separately.
    const projectId = await page.getByLabel('目前專案').inputValue()
    const environmentId = await page.getByLabel('目前環境').inputValue()
    const taskId = crypto.randomUUID()
    const proofId = crypto.randomUUID()
    const proofDigest = 'a'.repeat(64)
    const task = { id: taskId, job_id: jobValue, kind: 'HOP', status: 'UNKNOWN',
      sequence: 1, purpose: 'P4_EXECUTION', environment_id: environmentId,
      run_id: crypto.randomUUID() }
    let phase = 'unrequested'
    let requestSent = false
    let confirmationSent = false
    const queuePath = `/api/projects/${projectId}/queue`
    await page.route(`**${queuePath}`, async route => {
      if (route.request().method() !== 'GET') return route.continue()
      const response = await route.fetch()
      const body = await response.json()
      await route.fulfill({ response, json: { ...body, items: [task] } })
    })
    await page.route(new RegExp(`${queuePath}/${taskId}/reconciliation-p4$`), async route => {
      if (route.request().method() === 'POST') {
        const body = route.request().postDataJSON()
        assert(body.reason.length >= 10)
        requestSent = true; phase = 'proof'
        return route.fulfill({ status: 201, json: { status: 'AWAITING_EXTERNAL_PROOF' } })
      }
      return route.fulfill({ status: 200, json: phase === 'proof' ? {
        requested: true, status: verdict, task_status: 'UNKNOWN',
        proof_id: proofId, proof_digest: proofDigest,
        proof_observed_at: new Date().toISOString() } :
      { requested: false, task_status: 'UNKNOWN' } })
    })
    await page.route(`**${queuePath}/${taskId}/reconciliation-p4/confirm`, async route => {
      const body = route.request().postDataJSON()
      assert.equal(body.proof_id, proofId)
      assert.equal(body.proof_digest, proofDigest)
      assert(body.reason.length >= 10)
      confirmationSent = true; task.status = absent ? 'FAILED' : 'SUCCEEDED'
      await route.fulfill({ status: 200, json: { status: task.status } })
    })
    await page.setViewportSize({ width: 1280, height: 900 })
    await page.getByRole('button', { name: '更新工作狀態' }).click()
    await page.getByLabel('人工核對原因（至少 10 字）').fill('失聯工作需要獨立核對外部結果。')
    await page.getByRole('button', { name: '申請人工核對' }).focus()
    await page.keyboard.press('Enter')
    await page.getByRole('button', { name: confirmLabel }).waitFor()
    await page.screenshot({ path: path.join(state, 'p4-reconciliation-proof-1280.png'), fullPage: true })
    await page.setViewportSize({ width: 390, height: 844 })
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'P4 reconciliation horizontal overflow')
    await page.getByLabel('人工確認理由（至少 10 字）').fill(absent ?
      '已確認舊程序封鎖且外部資料未提交。' : '獨立證據確認 final 與 ledger 各一筆。')
    await page.getByRole('button', { name: confirmLabel }).focus()
    await page.keyboard.press('Enter')
    await page.getByText(absent ? '已結束（失敗）' : '試用執行已核對完成').waitFor()
    await page.screenshot({ path: path.join(state, 'p4-reconciliation-closed-390.png'), fullPage: true })
    assert(requestSent && confirmationSent)
    assert.deepEqual(errors, [])
    console.log(JSON.stringify({ status: 'PASS', viewport: [1280, 390], keyboard: true,
      s4_missing_evidence_blocked: true, run_issuance_blocked: true,
      reconciliation_ui: 'PASS', verdict, errors }))
  } finally { await browser.close() }
})().catch(error => { console.error(error); process.exitCode = 1 })
