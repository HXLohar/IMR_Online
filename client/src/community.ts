import { getLocale, onLocaleChange, formatDateTime, quadTerminology } from './i18n'
import { makeTile } from './render/tile'
import { renderCall } from './render/call'
import './community.css'

const documents = import.meta.glob('./rules/*/*.md', { eager: true, query: '?raw', import: 'default' }) as Record<string, string>
const labels = {
  'zh-Hant': ['規則','排行榜','基本規則','報聽','扣打','最大和牌','僅段位對戰','不考慮加時','關閉','排名','玩家','和牌分','達成時間','載入中…','尚無和牌紀錄','讀取失敗，請重試','上一頁','下一頁','重試','和牌分為番種總分，未乘支付倍率。同分先到先得，每頁 20 筆，最多 5 頁。'],
  'zh-Hans': ['规则','排行榜','基本规则','报听','扣打','最大和牌','仅段位对战','不考虑加时','关闭','排名','玩家','和牌分','达成时间','载入中…','尚无和牌记录','读取失败，请重试','上一页','下一页','重试','和牌分为番种总分，未乘支付倍率。同分先到先得，每页 20 条，最多 5 页。'],
  en: ['Rules','Leaderboard','Basic rules','Declared wait','Face-down discards','Highest scoring hands','Ranked matches only','Exclude overtime','Close','Rank','Player','Hand score','Achieved','Loading…','No winning hands yet','Could not load results. Please retry.','Previous','Next','Retry','Ranked by hand score before payment multipliers. Earlier wins break ties. 20 hands per page, up to 5 pages.'],
}
const text = (i: number) => labels[getLocale()][i]
function button(label: string, action: () => void): HTMLButtonElement {
  const b = document.createElement('button'); b.type = 'button'; b.textContent = label; b.onclick = action; return b
}
function markdown(source: string): HTMLElement {
  const root = document.createElement('article'); root.className = 'rules-copy'
  // Rules are editorial text. Build nodes without interpreting HTML or executing Markdown.
  for (const block of source.trim().split(/\r?\n\s*\r?\n/)) {
    if (block.startsWith('- ')) {
      const list = document.createElement('ul')
      for (const line of block.split(/\r?\n/)) { const li = document.createElement('li'); li.textContent = line.replace(/^- /,''); list.append(li) }
      root.append(list)
    } else {
      const level = /^(#{1,3}) /.exec(block)
      const e = document.createElement(level ? `h${level[1].length + 1}` : 'p')
      e.textContent = block.replace(/^#{1,3} /,''); root.append(e)
    }
  }
  return root
}

export function initCommunity(): void {
  const rules = document.createElement('dialog'), board = document.createElement('dialog')
  rules.id = 'rules-dialog'; board.id = 'leaderboard-dialog'
  rules.className = board.className = 'community-dialog'
  document.body.append(rules, board)
  let tab = 0, page = 1, ranked = false, exclude = false, request = 0
  const open = (dialog: HTMLDialogElement) => { if (!dialog.open) dialog.showModal() }
  const entries: HTMLElement[] = []
  for (const container of document.querySelectorAll<HTMLElement>('.shell-user, .battle-actions, #auth-screen')) {
    const nav = document.createElement('nav'); nav.className = 'community-entry'; nav.ariaLabel = 'IMR'
    nav.append(button('',()=>{ drawRules(); open(rules) }), button('',()=>{ open(board); void load() }))
    container.append(nav); entries.push(nav)
  }
  function heading(dialog: HTMLDialogElement, title: string) {
    const header = document.createElement('header'), h = document.createElement('h2')
    h.textContent = title; h.id = `${dialog.id}-title`; dialog.setAttribute('aria-labelledby', h.id)
    header.append(h,button(text(8),()=>dialog.close())); dialog.replaceChildren(header)
  }
  function drawRules() {
    heading(rules, text(0))
    const nav = document.createElement('div'); nav.role = 'tablist'; nav.ariaLabel = text(0)
    const panel = document.createElement('div'); panel.role = 'tabpanel'; panel.id = 'rules-panel'
    for (let i=0;i<3;i++) {
      const b = button(text(i+2),()=>{tab=i;drawRules();rules.querySelector<HTMLButtonElement>(`#rules-tab-${i}`)?.focus()})
      b.role='tab'; b.id=`rules-tab-${i}`; b.setAttribute('aria-selected',String(i===tab)); b.setAttribute('aria-controls',panel.id)
      b.tabIndex=i===tab?0:-1
      b.onkeydown=e=>{if(e.key==='ArrowRight'||e.key==='ArrowLeft'){e.preventDefault();tab=(i+(e.key==='ArrowRight'?1:2))%3;drawRules();rules.querySelector<HTMLButtonElement>(`#rules-tab-${tab}`)?.focus()}}
      nav.append(b)
    }
    panel.setAttribute('aria-labelledby',`rules-tab-${tab}`)
    panel.append(markdown(documents[`./rules/${getLocale()}/${['basic','declared-wait','face-down'][tab]}.md`] ?? ''))
    rules.append(nav,panel)
  }
  function skeleton() {
    heading(board,text(1))
    const tabs=document.createElement('div'); tabs.role='tablist'; tabs.ariaLabel=text(1)
    const t=button(text(5),()=>{}); t.role='tab'; t.id='winning-hands-tab'; t.setAttribute('aria-selected','true');t.setAttribute('aria-controls','winning-hands-panel');tabs.append(t)
    const filters=document.createElement('div'); filters.className='leaderboard-filters'
    for(const [i,checked] of [[6,ranked],[7,exclude]] as const) {
      const label=document.createElement('label'), input=document.createElement('input');input.type='checkbox';input.checked=checked
      input.onchange=()=>{if(i===6)ranked=input.checked;else exclude=input.checked;page=1;void load()}
      label.append(input,document.createTextNode(text(i))); filters.append(label)
    }
    const note=document.createElement('p');note.textContent=text(19)
    const content=document.createElement('div');content.id='winning-hands-panel';content.role='tabpanel';content.setAttribute('aria-labelledby',t.id);content.setAttribute('aria-live','polite');content.textContent=text(13)
    board.append(tabs,filters,note,content);return content
  }
  async function load() {
    const token=++request, content=skeleton()
    try {
      const response=await fetch(`/api/leaderboard/winning-hands?page=${page}&ranked_only=${ranked}&exclude_overtime=${exclude}`)
      if(!response.ok)throw new Error('load')
      const data=await response.json()
      if(token!==request)return
      page=data.page;content.replaceChildren()
      if(!data.items.length){content.textContent=text(14);return}
      const table=document.createElement('table'),thead=document.createElement('thead'),tr=document.createElement('tr'),tbody=document.createElement('tbody')
      for(const i of [9,10,11,12]){const th=document.createElement('th');th.scope='col';th.textContent=text(i);tr.append(th)}
      thead.append(tr)
      for(const win of data.items) {
        const row=document.createElement('tr')
        for(const v of [win.rank,win.username,win.score,formatDateTime(win.achieved_at)]){const td=document.createElement('td');td.textContent=String(v);row.append(td)}
        const details=document.createElement('tr'),cell=document.createElement('td');cell.colSpan=4
        const tiles=document.createElement('div');tiles.className='leaderboard-tiles'
        for(const call of win.calls??[])tiles.append(renderCall(call,{showSource:false}))
        const hand: string[] = [...(win.hand??[])]
        const winningIndex=hand.lastIndexOf(win.winning_tile)
        if(winningIndex>=0)hand.splice(winningIndex,1)
        for(const tile of hand)tiles.append(makeTile(tile))
        if(win.winning_tile){const last=makeTile(win.winning_tile);last.classList.add('winning');tiles.append(last)}
        const fans=document.createElement('p');fans.textContent=(win.fans??[]).map((f: {name?:string;name_e?:string})=>getLocale()==='en'?quadTerminology(f.name_e||f.name||''):f.name||f.name_e).join(' · ')
        cell.append(tiles,fans);details.append(cell);tbody.append(row,details)
      }
      table.append(thead,tbody);content.append(table)
      const pages=document.createElement('nav');pages.className='leaderboard-pages'
      const prev=button(text(16),()=>{page--;void load()}),next=button(text(17),()=>{page++;void load()})
      prev.disabled=page<=1;next.disabled=page>=data.pages
      const indicator=document.createElement('span');indicator.textContent=`${page} / ${data.pages}`
      pages.append(prev,indicator,next);content.append(pages)
    } catch {if(token===request){content.textContent=text(15);content.append(button(text(18),()=>void load()))}}
  }
  function locale() {
    for(const nav of entries){nav.children[0].textContent=text(0);nav.children[1].textContent=text(1)}
    if(rules.open)drawRules();if(board.open)void load()
  }
  onLocaleChange(locale);locale()
}
