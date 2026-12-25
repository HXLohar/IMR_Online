import './viewport'
import { FAIRNESS_VERSION, generateWall, parseContext, type FairnessContext, type FairnessPlayer } from './fairness-algorithm'
import { applyTranslations, windKeys, formatDateTime, getLocale, onLocaleChange, setLocale, t } from './i18n'
import { makeTile } from './render/tile'

const element = (id: string): HTMLElement => document.getElementById(id)!
const field = (id: string): HTMLInputElement => element(id) as HTMLInputElement
const errorBox = element('error')
const historyMode = new URLSearchParams(location.search).get('view') === 'history'
element(historyMode ? 'history' : 'verify').hidden = false
let imported: FairnessContext | null = null
for (let wind = 0; wind < 4; wind++) {
  const group = document.createElement('fieldset')
  group.innerHTML = `<legend data-i18n="${windKeys[wind]}"></legend>
    <div class="row"><label><span data-i18n="fairness.userId"></span><input id="user-${wind}" type="number" required min="1" step="1" /></label>
    <label><span data-i18n="fairness.count"></span><input id="count-${wind}" type="number" required min="0" step="1" value="0" /></label></div>`
  element('players').append(group)
}

let historyData: Array<{ hash: string; secret: string; created_at: number; retired_at: number }> = []
let output: Awaited<ReturnType<typeof generateWall>> | null = null
let outputContext: FairnessContext | null = null
let errorKey = ''

function showError(key: string): void {
  errorKey = key
  errorBox.textContent = t(key)
}

function addResult(parent: HTMLElement, label: string, value: string | string[], draw?: string): void {
  const heading = document.createElement('h2')
  heading.textContent = label
  const content = document.createElement(Array.isArray(value) ? 'div' : 'pre')
  if (Array.isArray(value)) {
    content.className = 'fairness-tiles'
    content.append(...value.map(tile => makeTile(tile)))
    if (draw) {
      const extra = document.createElement('span')
      extra.className = 'dealer-draw'
      extra.title = t('fairness.dealerDraw')
      extra.append('+', makeTile(draw))
      content.append(extra)
    }
  } else {
    content.textContent = value
  }
  parent.append(heading, content)
}

function render(): void {
  applyTranslations()
  const title = t(historyMode ? 'fairness.history' : 'fairness.verify')
  element('page-title').textContent = title
  document.title = `${title} | IMR Online`
  errorBox.textContent = errorKey ? t(errorKey) : ''
  if (historyMode) {
    const history = element('history')
    history.replaceChildren()
    if (!historyData.length && !errorKey) history.textContent = t('fairness.emptyHistory')
    for (const key of historyData) {
      const article = document.createElement('article')
      addResult(article, t('fairness.key'), key.secret)
      addResult(article, t('fairness.hash'), key.hash)
      const dates = document.createElement('p')
      dates.textContent = `${t('fairness.created')}: ${formatDateTime(key.created_at)} · ${t('fairness.retired')}: ${formatDateTime(key.retired_at)}`
      article.append(dates)
      history.append(article)
    }
  }
  const result = element('verification-output')
  result.replaceChildren()
  result.hidden = !output
  if (output && outputContext) {
    const status = document.createElement('p')
    status.setAttribute('role', 'status')
    status.textContent = t(outputContext.server_key_hash && outputContext.wall_hash ? 'fairness.verified' : 'fairness.reconstructed')
    result.append(status)
    addResult(result, t('fairness.hash'), output.keyHash)
    addResult(result, t('fairness.wallHash'), output.wallHash)
    for (let wind = 0; wind < 4; wind++) {
      const seat = (outputContext.dealer + wind) % 4
      addResult(result, t(windKeys[wind]), output.hands[seat], wind === 0 ? output.dealerDraw : undefined)
    }
    addResult(result, t('fairness.wall'), output.wall)
  }
}

function fillProof(raw: unknown): void {
  const c = parseContext(raw)
  field('match-id').value = c.match_id
  field('hand-number').value = String(c.hand)
  imported = c
  field('expected-key-hash').value = c.server_key_hash ?? ''
  field('expected-wall-hash').value = c.wall_hash ?? ''
  for (const p of c.players) {
    const wind = (p.seat - c.dealer + 4) % 4
    const user = field(`user-${wind}`)
    user.value = p.user_id === null ? '' : String(p.user_id)
    user.disabled = p.bot !== null
    user.placeholder = p.bot ?? ''
    field(`count-${wind}`).value = String(p.games_played)
  }
  field('server-key').value = historyData.find(key => key.hash === c.server_key_hash)?.secret ?? ''
  output = null
  showError('')
  render()
}

element('import-proof').addEventListener('click', () => {
  try { fillProof(JSON.parse(field('proof-input').value)) }
  catch (err) { showError(err instanceof SyntaxError ? 'fairness.invalidJson' : 'fairness.invalidContext') }
})

element('verify-form').addEventListener('submit', async event => {
  event.preventDefault()
  output = null
  showError('')
  render()
  const button = element('verify-button') as HTMLButtonElement
  button.disabled = true
  try {
    if (!crypto.subtle) throw new Error('fairness.cryptoRequired')
    const hand = Number(field('hand-number').value)
    // Manual inputs are wind-relative. Keep the original seat order for verification.
    const dealer = imported?.hand === hand ? imported.dealer : (hand - 1) % 4
    const players: FairnessPlayer[] = Array.from({ length: 4 }, (_, seat) => {
      const wind = (seat - dealer + 4) % 4
      const user = field(`user-${wind}`)
      const bot = user.disabled && imported ? imported.players[(imported.dealer + wind) % 4].bot : null
      return { seat, user_id: bot ? null : Number(user.value), games_played: Number(field(`count-${wind}`).value), bot }
    })
    outputContext = parseContext({ version: FAIRNESS_VERSION, match_id: field('match-id').value,
      hand, dealer, players,
      server_key_hash: field('expected-key-hash').value.toLowerCase() || undefined,
      wall_hash: field('expected-wall-hash').value.toLowerCase() || undefined })
    output = await generateWall(field('server-key').value.trim(), outputContext)
    render()
  } catch (err) {
    showError(err instanceof Error && err.message.startsWith('fairness.') ? err.message : 'fairness.invalidContext')
  } finally { button.disabled = false }
})

const language = element('language-select') as HTMLSelectElement
field('match-id').addEventListener('input', () => {
  imported = null
  for (let i = 0; i < 4; i++) {
    field(`user-${i}`).disabled = false
    field(`user-${i}`).placeholder = ''
  }
})
language.value = getLocale()
language.addEventListener('change', () => {
  const next = language.value
  if (next === 'zh-Hant' || next === 'zh-Hans' || next === 'en') setLocale(next)
})
onLocaleChange(render)
if (!historyMode && location.hash.startsWith('#proof=')) {
  try { fillProof(JSON.parse(decodeURIComponent(location.hash.slice(7)))) }
  catch { showError('fairness.invalidContext') }
}
render()

void fetch('/api/fairness', { cache: 'no-store' }).then(async response => {
  if (!response.ok) throw new Error('fairness.unavailable')
  historyData = (await response.json()).history
  if (!historyMode && !field('server-key').value) {
    field('server-key').value = historyData.find(key => key.hash === field('expected-key-hash').value)?.secret ?? ''
  }
  render()
}).catch(() => showError('fairness.unavailable'))
