const { chromium } = require('playwright')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const crypto = require('node:crypto')
const { execFileSync } = require('node:child_process')

;(async () => {
  const state = process.env.ETL_AI_BROWSER_STATE
  const origin = process.env.ETL_AI_BROWSER_ORIGIN
  const password = crypto.randomBytes(24).toString('base64url')
  const browser = await chromium.launch({ executablePath: process.env.ETL_AI_CHROME || '/usr/bin/google-chrome', headless: true })
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 } })
  const page = await context.newPage()
  page.setDefaultTimeout(12000)
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  try {
    await page.goto(fs.readFileSync(path.join(state, 'activation.txt'), 'utf8').trim())
    await page.getByLabel('帳號', { exact: true }).fill('owner')
    await page.getByLabel('新密碼（12–128 個字元）', { exact: true }).fill(password)
    await page.getByLabel('再次輸入新密碼').fill(password)
    await page.getByRole('button', { name: '完成帳號設定', exact: true }).click()
    await page.getByText('帳號設定完成，請使用新密碼登入。').waitFor()
    await page.getByLabel('密碼', { exact: true }).fill(password)
    await page.getByRole('button', { name: '登入', exact: true }).click()
    await page.getByRole('button', { name: '前往平台管理' }).click()
    await page.getByLabel('專案名稱', { exact: true }).fill('P3 合成提案驗收')
    await page.getByRole('button', { name: '建立專案', exact: true }).click()
    await page.getByRole('button', { name: '成員與環境', exact: true }).click()
    await page.getByLabel('環境名稱', { exact: true }).fill('合成試用')
    await page.getByRole('button', { name: '建立環境', exact: true }).click()
    await page.getByText('環境已建立。').waitFor()
    await page.getByRole('button', { name: '作業與修訂', exact: true }).click()
    await page.getByLabel('新增作業名稱').fill('地區筆數')
    await page.getByRole('button', { name: '建立作業', exact: true }).click()
    await page.getByLabel('您希望完成什麼工作？').fill('依 region 分組，計算每個區域的筆數。')
    await page.getByLabel('預期成果與目標').fill('產生合成地區筆數表。')
    await page.getByLabel('來源 1 名稱', { exact: true }).fill('synthetic_customers')
    await page.getByLabel('來源 1 欄位名稱（每行一個）').fill('region\ncustomer_id')
    await page.getByLabel('這份文字需求與準備提供給 AI 的來源名稱、欄位與說明都是合成資料；不含原檔、樣本值或客戶資料。').check()
    await page.getByRole('button', { name: '保存新修訂' }).click()
    await page.getByText('修訂已保存。', { exact: true }).waitFor()
    const panel = page.getByRole('region', { name: '合成資料 AI 候選提案' })
    await panel.getByLabel('來源 1 欄位 1 型別').selectOption('STRING')
    await panel.getByLabel('來源 1 欄位 1 說明').fill('合成區域代碼')
    await panel.getByLabel('我已核對上述文字與欄位皆為合成資料，且不包含原檔、樣本值或客戶資料。').check()
    const responsePromise = page.waitForResponse(r => r.url().endsWith('/ai-proposals') && r.request().method() === 'POST')
    await panel.getByRole('button', { name: '請 AI 提出候選建議' }).focus()
    await page.keyboard.press('Enter')
    const response = await responsePromise
    assert.equal(response.status(), 201)
    const task = await response.json()
    await panel.getByText('排隊中', { exact: true }).waitFor()
    await page.screenshot({ path: path.join(state, 'p3-queue-1280.png'), fullPage: true })
    await page.setViewportSize({ width: 390, height: 844 })
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'P3 form horizontal overflow')
    await page.screenshot({ path: path.join(state, 'p3-queue-390.png'), fullPage: true })
    const finish = `from app import ai_proposals,queue
from app.ai_gateway import Proposal
from uuid import uuid4
import sys
row=queue.claim('AI',uuid4(),'AI_PROPOSAL')
assert row and str(row['id'])==sys.argv[1]
proposal=Proposal(version='p3-proposal-v1',summary='依 region 計算合成筆數。',
  ambiguities=[],questions=['NULL 是否計入筆數？'],
  proposed_rules=[{'operation':'AGGREGATE','description':'依 region 計數',
    'evidence_refs':['requirements_text','synthetic_customers.region']}],
  unsupported=[],evidence_refs=['requirements_text'])
ai_proposals.finish(row['id'],row['worker_id'],row['epoch'],row['lease_token'],
  proposal,{'input_tokens':12,'output_tokens':8})`
    execFileSync('docker', ['exec', process.env.ETL_AI_BROWSER_API_CONTAINER, 'python', '-c', finish, task.id])
    await panel.getByRole('button', { name: '更新提案狀態' }).focus()
    await page.keyboard.press('Enter')
    await panel.getByText('候選建議已保存', { exact: true }).waitFor()
    await panel.getByRole('button', { name: '查看候選內容' }).focus()
    await page.keyboard.press('Enter')
    await panel.getByText('NULL 是否計入筆數？').waitFor()
    await panel.getByText('依 region 計數').waitFor()
    await page.screenshot({ path: path.join(state, 'p3-candidate-390.png'), fullPage: true })
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'P3 candidate horizontal overflow')
    await panel.getByRole('button', { name: '將待補問題帶入未保存草稿' }).click()
    await page.getByLabel('Q1 待釐清問題').waitFor()
    assert.equal(await page.getByLabel('Q1 待釐清問題').inputValue(), 'NULL 是否計入筆數？')
    await page.getByLabel('Q1 人工回答').fill('使用 COUNT_ROWS，NULL 也計入。')
    await page.getByRole('button', { name: '保存新修訂' }).click()
    await page.getByText('修訂已保存。', { exact: true }).waitFor()
    await panel.getByText('阻擋原因：REVISION_CHANGED').waitFor()
    await page.screenshot({ path: path.join(state, 'p3-stale-390.png'), fullPage: true })
    await page.getByRole('button', { name: '工作佇列', exact: true }).click()
    await page.getByText('候選提案已保存', { exact: true }).waitFor()
    assert.equal(await page.getByText('受控測試完成', { exact: true }).count(), 0)
    await page.getByRole('button', { name: '作業與修訂', exact: true }).click()
    await page.locator('button.job-button').filter({ hasText: '地區筆數' }).click()
    await panel.getByLabel('我已核對上述文字與欄位皆為合成資料，且不包含原檔、樣本值或客戶資料。').check()
    const failedRequest = page.waitForResponse(r => r.url().endsWith('/ai-proposals') && r.request().method() === 'POST')
    await panel.getByRole('button', { name: '請 AI 提出候選建議' }).click()
    const failedTask = await (await failedRequest).json()
    const fail = `from app import ai_proposals,queue
from uuid import uuid4
import sys
row=queue.claim('AI',uuid4(),'AI_PROPOSAL')
assert row and str(row['id'])==sys.argv[1]
ai_proposals.fail(row['id'],row['worker_id'],row['epoch'],row['lease_token'],'MODEL_AUTH_REQUIRED')`
    execFileSync('docker', ['exec', process.env.ETL_AI_BROWSER_API_CONTAINER, 'python', '-c', fail, failedTask.id])
    await panel.getByRole('button', { name: '更新提案狀態' }).click()
    await panel.getByText('等待登入或配額恢復', { exact: true }).waitFor()
    await panel.getByText('模型登入需要重新完成').waitFor()
    await panel.getByText('未回報 1 件').waitFor()
    await panel.locator('article').first().getByRole('button', { name: '查看候選內容' }).click()
    await panel.getByLabel('重試理由').fill('專用模型登入已完成，人工核對後重試')
    await panel.getByLabel('我已核對原工作已結束，並理解未回報用量不等於零。').check()
    const retryResponse = page.waitForResponse(r => r.url().endsWith('/retry') && r.request().method() === 'POST')
    const retryButton = panel.getByRole('button', { name: '人工重試並排隊' })
    await retryButton.click({ trial: true })
    await retryButton.focus()
    await page.keyboard.press('Enter')
    const retried = await retryResponse
    assert.equal(retried.status(), 201)
    const retriedTask = await retried.json()
    assert.equal(retriedTask.retry_of, failedTask.id)
    assert.equal(retriedTask.retry_generation, 1)
    await panel.getByText('人工重試已排隊；原失敗紀錄與用量缺口仍保留。').waitFor()
    await panel.getByText('請求 3 件', { exact: false }).waitFor()
    const unknown = `from app import queue
from app.db import connect
from uuid import uuid4
import sys
row=queue.claim('AI',uuid4(),'AI_PROPOSAL')
assert row and str(row['id'])==sys.argv[1]
with connect() as conn:
    conn.execute("UPDATE queue_tasks SET heartbeat_at=now()-interval '61 seconds' WHERE id=%s",(row['id'],))
assert queue.claim('AI',uuid4(),'AI_PROPOSAL') is None`
    execFileSync('docker', ['exec', process.env.ETL_AI_BROWSER_API_CONTAINER, 'python', '-c', unknown, retriedTask.id])
    await panel.getByRole('button', { name: '更新提案狀態' }).click()
    await panel.getByText('失聯待核對', { exact: true }).waitFor()
    await panel.locator('article').first().getByRole('button', { name: '查看候選內容' }).click()
    await panel.getByText('失聯工作保留執行槽；請由管理員核對模型程序與結果，不能在此重新排隊。').waitFor()
    assert.equal(await panel.getByRole('button', { name: '人工重試並排隊' }).count(), 0)
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'P3 governance horizontal overflow')
    await page.screenshot({ path: path.join(state, 'p3-governance-390.png'), fullPage: true })
    assert.deepEqual(errors, [])
    console.log('P3 browser synthetic candidate, manual retry, usage, UNKNOWN denial, 1280/390 and keyboard PASS')
  } finally {
    await browser.close()
  }
})().catch(error => { console.error(error); process.exitCode = 1 })
