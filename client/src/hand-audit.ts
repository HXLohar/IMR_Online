import { makeTile } from './render/tile'

type Fan = { id: number; name: string; value: number; contribution?: number; is_main?: boolean; by?: number[] }
type Group = { kind: string; tiles: string[]; is_call: boolean; is_concealed_quad: boolean }
type Explanation = {
  id: number; pattern: string; groups: Group[]; pair: string[] | null
  detected_fans: Fan[]; overridden_fans: Fan[]; excluded_fans: Fan[]; scored_fans: Fan[]
  raw_total: number; excess: number; halved_excess: number; total: number
  limit_type: 'standard' | 'cumulative' | 'none'
}
type Case = {
  id: number; shape: 'standard' | 'seven_pairs' | 'thirteen_orphans'; hand: string[]
  target_fan_id?: number; target_fan_name?: string; duplicate_of?: number | null
  calls: Array<{ kind: string; tiles: string[] }>; winning_tile: string; self_drawn: boolean
  notation: string; generated_groups: Array<{ kind: string; status: string; tiles: string[] }>
  generated_pair: string[] | null; is_concealed: boolean; kong_count: number
  triplet_count: number | null; score: number | null; limit_type: Explanation['limit_type'] | null
  eligible: boolean | null; fan_ids: number[]; best_explanation_id: number | null
  explanations: Explanation[]; error: string | null
}
type Dataset = {
  schema_version: number; dataset_id: string; seed: number; count: number
  mode?: 'targeted' | 'random'; target_per_fan?: number; target_count?: number
  target_stats?: Array<{ id: number; name: string; count: number; unique: number; shortfall: number }>
  actual: { standard: number; seven_pairs: number; thirteen_orphans?: number; self_drawn: number; ron: number; errors: number; repeated?: number }
  observed_probabilities?: Record<string, number>
  cases: Case[]
}
type Review = { status: 'correct' | 'problem'; note: string }

const PAGE_SIZE = 50
const byId = (id: string): HTMLElement => document.getElementById(id)!
const field = (id: string): HTMLInputElement => byId(id) as HTMLInputElement
const choice = (id: string): HTMLSelectElement => byId(id) as HTMLSelectElement
const label = (value: string, className = ''): HTMLElement => {
  const span = document.createElement('span')
  span.textContent = value
  span.className = className
  return span
}

let dataset: Dataset | null = null
let reviews: Record<string, Review> = {}
let filtered: Case[] = []
let page = 0

function message(value: string, isError = false): void {
  const box = byId('message')
  box.textContent = value
  box.className = isError ? 'error' : ''
}

function validateDataset(raw: unknown): Dataset {
  if (!raw || typeof raw !== 'object') throw new Error('JSON 根目錄格式錯誤')
  const data = raw as Partial<Dataset>
  if (data.schema_version !== 1 || typeof data.dataset_id !== 'string' ||
      !Array.isArray(data.cases) || data.count !== data.cases.length || !data.actual) {
    throw new Error('不是支援的和牌資料集，或筆數與內容不符')
  }
  for (const item of data.cases) {
    if (!item || typeof item.id !== 'number' || typeof item.notation !== 'string' ||
        !Array.isArray(item.hand) || !Array.isArray(item.calls) ||
        typeof item.winning_tile !== 'string' || !Array.isArray(item.generated_groups) ||
        !Array.isArray(item.explanations) || !Array.isArray(item.fan_ids) ||
        typeof item.kong_count !== 'number' || typeof item.is_concealed !== 'boolean' ||
        !item.explanations.every(result => Array.isArray(result.groups) &&
          Array.isArray(result.detected_fans) && Array.isArray(result.overridden_fans) &&
          Array.isArray(result.excluded_fans) && Array.isArray(result.scored_fans))) {
      throw new Error('牌例欄位缺失')
    }
  }
  return data as Dataset
}

function storageKey(): string { return `imr-hand-audit-reviews:${dataset!.dataset_id}` }

function readReviews(): void {
  try { reviews = JSON.parse(localStorage.getItem(storageKey()) || '{}') as Record<string, Review> }
  catch { reviews = {}; message('無法讀取此瀏覽器的檢查紀錄。', true) }
}

function saveReviews(): void {
  try { localStorage.setItem(storageKey(), JSON.stringify(reviews)) }
  catch { message('瀏覽器未能儲存標記，請先匯出檢查紀錄。', true) }
}

function populateFans(): void {
  const names = new Map<number, string>()
  const targets = new Map<number, string>()
  for (const item of dataset!.cases) {
    if (item.target_fan_id) targets.set(item.target_fan_id, item.target_fan_name || String(item.target_fan_id))
    for (const explanation of item.explanations) {
      if (explanation.id !== item.best_explanation_id) continue
      for (const fan of explanation.scored_fans) names.set(fan.id, fan.name)
    }
  }
  const select = choice('fan')
  select.replaceChildren(new Option('全部', ''))
  for (const [id, name] of [...names].sort((a, b) => a[0] - b[0])) {
    select.add(new Option(`${id} ${name}`, String(id)))
  }
  const target = choice('target')
  target.replaceChildren(new Option('全部', ''))
  for (const [id, name] of [...targets].sort((a, b) => a[0] - b[0])) {
    target.add(new Option(`${id} ${name}`, String(id)))
  }
  byId('target-filter').hidden = targets.size === 0
}

function applyFilters(): void {
  if (!dataset) return
  const target = choice('target').value
  const targetStat = dataset.target_stats?.find(item => item.id === Number(target))
  byId('target-summary').textContent = targetStat ?
    `${targetStat.id} ${targetStat.name}：${targetStat.count} 筆，${targetStat.unique} 筆不同牌例` +
    (targetStat.shortfall ? `，未滿目標 ${targetStat.shortfall} 筆` : '') : ''
  const fan = choice('fan').value
  const kong = choice('kong').value
  const triplet = choice('triplet').value
  const concealed = choice('concealed').value
  const win = choice('win').value
  const limit = choice('limit').value
  const eligible = choice('eligible').value
  const review = choice('review').value
  const min = field('min-score').value === '' ? null : Number(field('min-score').value)
  const max = field('max-score').value === '' ? null : Number(field('max-score').value)
  const search = field('search').value.trim().toLowerCase()
  filtered = dataset.cases.filter(item => {
    const mark = reviews[String(item.id)]?.status || 'unmarked'
    return (!target || item.target_fan_id === Number(target)) &&
      (!fan || item.fan_ids.includes(Number(fan))) &&
      (!kong || item.kong_count === Number(kong)) &&
      (!triplet || item.triplet_count === Number(triplet)) &&
      (!concealed || item.is_concealed === (concealed === 'yes')) &&
      (!win || item.self_drawn === (win === 'self')) &&
      (!limit || (limit === 'any' ? item.limit_type === 'standard' || item.limit_type === 'cumulative' : item.limit_type === limit)) &&
      (!eligible || item.eligible === (eligible === 'yes')) &&
      (!review || mark === review) &&
      (min === null || (item.score !== null && item.score >= min)) &&
      (max === null || (item.score !== null && item.score <= max)) &&
      (!search || String(item.id).includes(search) || item.notation.toLowerCase().includes(search))
  })
  page = 0
  renderPage()
}

function tileSet(parent: HTMLElement, name: string, tiles: string[]): void {
  const box = document.createElement('div')
  box.className = 'tile-set'
  box.append(label(name, 'tile-label'), ...tiles.map(tile => makeTile(tile)))
  parent.append(box)
}

function fanList(parent: HTMLElement, title: string, fans: Fan[], reason = false): void {
  const heading = document.createElement('h4')
  heading.textContent = `${title}（${fans.length}）`
  parent.append(heading)
  const list = document.createElement('ul')
  list.className = 'fan-list'
  for (const fan of fans) {
    const item = document.createElement('li')
    item.textContent = `${fan.id} ${fan.name}：${fan.value} 分${reason && fan.by?.length ? `，被 ${fan.by.join('、')} 覆蓋` : ''}`
    list.append(item)
  }
  if (!fans.length) {
    const empty = document.createElement('li')
    empty.textContent = '無'
    list.append(empty)
  }
  parent.append(list)
}

function renderExplanation(result: Explanation, best: boolean): HTMLElement {
  const details = document.createElement('details')
  details.open = best
  const summary = document.createElement('summary')
  summary.textContent = `拆解 ${result.id} · ${result.pattern} · ${result.total} 分${best ? ' · 最高分' : ''}`
  details.append(summary)
  const groups = document.createElement('div')
  groups.className = 'groups'
  result.groups.forEach((group, index) => {
    const name = `${index + 1}. ${group.kind}${group.is_concealed_quad ? '（暗槓）' : group.is_call ? '（副露）' : ''}`
    tileSet(groups, name, group.tiles)
  })
  if (result.pair) tileSet(groups, '將', result.pair)
  details.append(groups)
  fanList(details, '候選番種', result.detected_fans)
  fanList(details, '覆蓋排除', result.overridden_fans, true)
  fanList(details, '滿貫規則排除', result.excluded_fans)
  const heading = document.createElement('h4')
  heading.textContent = '實際計分'
  details.append(heading)
  const table = document.createElement('table')
  const head = document.createElement('tr')
  for (const value of ['番種', '原值', '計入', '角色']) {
    const cell = document.createElement('th')
    cell.textContent = value
    head.append(cell)
  }
  table.append(head)
  for (const fan of result.scored_fans) {
    const row = document.createElement('tr')
    for (const value of [`${fan.id} ${fan.name}`, String(fan.value), String(fan.contribution), fan.is_main ? '主番' : '']) {
      const cell = document.createElement('td')
      cell.textContent = value
      row.append(cell)
    }
    table.append(row)
  }
  details.append(table)
  const formula = document.createElement('p')
  if (result.limit_type === 'standard') {
    formula.textContent = `標準滿貫：主番原值計入；其餘每番折半、向下取百且至少 300 分。原值合計 ${result.raw_total}，計入合計 ${result.total} 分。`
  } else if (result.excess) {
    formula.textContent = `累積滿貫：原值合計 ${result.raw_total}；超出 3000 的 ${result.excess} 分折半並向下取百，計入 ${result.halved_excess}；總分 3000 + ${result.halved_excess} = ${result.total}。`
  } else {
    formula.textContent = `${result.limit_type === 'cumulative' ? '累積滿貫' : '非滿貫'}：各番合計 ${result.raw_total} = ${result.total} 分。`
  }
  details.append(formula)
  return details
}

function renderCase(item: Case): HTMLElement {
  const article = document.createElement('article')
  const head = document.createElement('div')
  head.className = 'result-head'
  const title = document.createElement('h2')
  title.textContent = `#${item.id} · ${item.score === null ? '計分異常' : `${item.score} 分`}`
  const badges = document.createElement('div')
  badges.className = 'badges'
  for (const value of [item.shape === 'seven_pairs' ? '七對生成' : item.shape === 'thirteen_orphans' ? '十三么生成' : '四副加將',
    ...(item.target_fan_id ? [`主體 ${item.target_fan_id} ${item.target_fan_name || ''}`] : []),
    ...(item.duplicate_of ? [`重複 #${item.duplicate_of}`] : []),
    item.self_drawn ? '自摸' : '點和', item.is_concealed ? '門前清' : '有副露',
    `槓 ${item.kong_count}`, `刻 ${item.triplet_count ?? '—'}`,
    item.limit_type === 'standard' ? '標準滿貫' : item.limit_type === 'cumulative' ? '累積滿貫' : '非滿貫',
    item.eligible === null ? '起和未知' : item.eligible ? '可起和' : '未達起和門檻']) {
    badges.append(label(value, 'badge'))
  }
  head.append(title, badges)
  article.append(head)
  const tiles = document.createElement('div')
  tiles.className = 'tiles'
  item.calls.forEach((call, index) => tileSet(tiles, `副露 ${index + 1} ${call.kind}`, call.tiles))
  tileSet(tiles, '手牌', item.hand)
  tileSet(tiles, '和牌張', [item.winning_tile])
  article.append(tiles)
  const notation = document.createElement('p')
  notation.className = 'notation'
  notation.append(label(item.notation + ' '))
  const copy = document.createElement('button')
  copy.type = 'button'
  copy.textContent = '複製牌例'
  copy.addEventListener('click', () => {
    void navigator.clipboard.writeText(item.notation).then(() => message(`已複製 #${item.id}`)).catch(() => message('無法複製，請手動選取牌例。', true))
  })
  notation.append(copy)
  article.append(notation)
  const generated = document.createElement('p')
  generated.textContent = '生成副型：' + item.generated_groups.map(group =>
    `${group.tiles.join(' ')}（${group.kind}／${group.status}）`).join('；') +
    (item.generated_pair ? `；將 ${item.generated_pair.join(' ')}` : '')
  article.append(generated)
  if (item.error) article.append(label(item.error, 'error'))
  for (const result of item.explanations) article.append(renderExplanation(result, result.id === item.best_explanation_id))
  const reviewBox = document.createElement('div')
  reviewBox.className = 'review-box'
  const statusLabel = document.createElement('label')
  statusLabel.textContent = '人工判斷'
  const status = document.createElement('select')
  for (const [value, title] of [['', '未標記'], ['correct', '正確'], ['problem', '有問題']]) status.add(new Option(title, value))
  status.value = reviews[String(item.id)]?.status || ''
  statusLabel.append(status)
  const noteLabel = document.createElement('label')
  noteLabel.textContent = '備註'
  const note = document.createElement('textarea')
  note.rows = 2
  note.maxLength = 1000
  note.value = reviews[String(item.id)]?.note || ''
  noteLabel.append(note)
  const save = (): void => {
    if (status.value === 'correct' || status.value === 'problem') {
      reviews[String(item.id)] = { status: status.value, note: note.value }
    } else if (note.value.trim()) {
      reviews[String(item.id)] = { status: 'problem', note: note.value }
      status.value = 'problem'
    } else delete reviews[String(item.id)]
    saveReviews()
  }
  status.addEventListener('change', () => { save(); if (choice('review').value) applyFilters() })
  note.addEventListener('input', save)
  reviewBox.append(statusLabel, noteLabel)
  article.append(reviewBox)
  return article
}

function renderPage(): void {
  const pages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE))
  page = Math.min(Math.max(page, 0), pages - 1)
  byId('match-count').textContent = `符合 ${filtered.length} / ${dataset?.count || 0} 筆`
  const pageText = `第 ${page + 1} / ${pages} 頁`
  byId('page-label').textContent = pageText
  byId('page-label-bottom').textContent = pageText
  for (const id of ['prev', 'prev-bottom']) (byId(id) as HTMLButtonElement).disabled = page === 0
  for (const id of ['next', 'next-bottom']) (byId(id) as HTMLButtonElement).disabled = page >= pages - 1
  byId('results').replaceChildren(...filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE).map(renderCase))
}

field('dataset-file').addEventListener('change', () => {
  const file = field('dataset-file').files?.[0]
  if (!file) return
  void file.text().then(text => {
    dataset = validateDataset(JSON.parse(text))
    readReviews()
    populateFans()
    const a = dataset.actual
    byId('dataset-summary').textContent = `種子 ${dataset.seed} · ${dataset.count} 筆` +
      (dataset.mode === 'targeted' ? ` · ${dataset.target_count} 種番種 × 每種目標 ${dataset.target_per_fan} 筆` : '') +
      ` · 四副加將 ${a.standard} · 七對 ${a.seven_pairs}` +
      (a.thirteen_orphans ? ` · 十三么 ${a.thirteen_orphans}` : '') +
      ` · 點和 ${a.ron} · 自摸 ${a.self_drawn} · 計分異常 ${a.errors}` +
      (a.repeated ? ` · 重複牌例 ${a.repeated}` : '') +
      (dataset.target_stats?.some(stat => stat.shortfall) ?
        ` · 未滿目標番種 ${dataset.target_stats.filter(stat => stat.shortfall).length}` : '')
    const observed = dataset.observed_probabilities
    byId('sampling-summary').textContent = observed ? [
      ['七對', 'seven_pairs'], ['順子', 'straight'], ['吃／順子', 'chow_given_straight'],
      ['碰／刻子', 'pung_given_triplet'], ['明槓／明刻', 'open_kong_given_pung'],
      ['暗槓／暗刻', 'concealed_kong_given_concealed_triplet'], ['自摸', 'self_drawn'],
    ].map(([name, key]) => `${name} ${(observed[key] * 100).toFixed(1)}%`).join(' · ') : ''
    byId('workspace').hidden = false
    const exportButton = byId('export-reviews') as HTMLButtonElement
    exportButton.disabled = false
    field('reviews-file').disabled = false
    message(`已載入 ${file.name}`)
    applyFilters()
  }).catch(error => message(error instanceof Error ? error.message : '讀取 JSON 失敗', true))
})

byId('workspace').querySelector('.filters')!.addEventListener('input', applyFilters)
for (const [id, delta] of [['prev', -1], ['next', 1], ['prev-bottom', -1], ['next-bottom', 1]] as const) {
  byId(id).addEventListener('click', () => { page += delta; renderPage(); byId('match-count').scrollIntoView() })
}

byId('export-reviews').addEventListener('click', () => {
  if (!dataset) return
  const content = JSON.stringify({ schema_version: 1, dataset_id: dataset.dataset_id, reviews }, null, 2)
  const url = URL.createObjectURL(new Blob([content], { type: 'application/json' }))
  const link = document.createElement('a')
  link.href = url
  link.download = `${dataset.dataset_id}-reviews.json`
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
})

field('reviews-file').addEventListener('change', () => {
  const file = field('reviews-file').files?.[0]
  if (!file || !dataset) return
  const activeDataset = dataset
  void file.text().then(text => {
    const raw = JSON.parse(text) as { dataset_id?: string; reviews?: Record<string, Review> }
    if (dataset !== activeDataset || raw.dataset_id !== activeDataset.dataset_id ||
        !raw.reviews || typeof raw.reviews !== 'object') {
      throw new Error('檢查紀錄與目前資料集不符')
    }
    const ids = new Set(activeDataset.cases.map(item => String(item.id)))
    for (const [id, mark] of Object.entries(raw.reviews)) {
      if (!ids.has(id) || !mark || !['correct', 'problem'].includes(mark.status) ||
          typeof mark.note !== 'string' || mark.note.length > 1000) throw new Error('檢查紀錄格式錯誤')
    }
    reviews = { ...reviews, ...raw.reviews }
    saveReviews()
    applyFilters()
    message(`已匯入 ${Object.keys(raw.reviews).length} 筆檢查紀錄`)
  }).catch(error => message(error instanceof Error ? error.message : '匯入失敗', true))
})
