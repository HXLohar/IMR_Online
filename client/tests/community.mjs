import assert from 'node:assert/strict'
import { createServer } from 'vite'
import { chromium } from 'playwright'

const server=await createServer({server:{port:5189,strictPort:true}})
await server.listen()
const browser=await chromium.launch({channel:'chrome',headless:true})
try {
  const page=await browser.newPage({viewport:{width:1366,height:768}})
  const requests=[]
  await page.route('**/api/**',r=>r.fulfill({status:401,contentType:'application/json',body:'{}'}))
  await page.route('**/api/leaderboard/winning-hands?**',r=>{
    const url=new URL(r.request().url()); requests.push(url.searchParams)
    const p=Number(url.searchParams.get('page'))
    return r.fulfill({contentType:'application/json',body:JSON.stringify({page:p,pages:5,total:100,items:[{rank:(p-1)*20+1,username:'Sample player',score:500,achieved_at:100,hand:['1c','2c'],winning_tile:'2c',calls:[],fans:[{name:'槓上開花',name_e:'Kong Flower'}]}]})})
  })
  await page.goto('http://localhost:5189')
  page.setDefaultTimeout(5000)
  await page.evaluate(async()=>{const {setLocale}=await import('/src/i18n.ts');setLocale('zh-Hant')})
  await page.locator('#auth-screen .community-entry button').first().click()
  await page.getByRole('tab',{name:'報聽',exact:true}).click()
  assert((await page.locator('#rules-panel').textContent()).includes('100 分'))
  await page.getByRole('tab',{name:'扣打',exact:true}).click()
  assert((await page.locator('#rules-panel').textContent()).includes('4500'))
  for(const locale of ['en','zh-Hans','zh-Hant']) {
    await page.evaluate(async locale=>{const {setLocale}=await import('/src/i18n.ts');setLocale(locale)},locale)
    assert((await page.locator('#rules-panel').textContent()).length>200)
    if(locale==='en')assert(!/\b(kong|kan)s?\b/i.test(await page.locator('#rules-panel').textContent()))
  }
  await page.getByRole('button',{name:'關閉',exact:true}).click()
  await page.locator('#auth-screen .community-entry button').nth(1).click()
  await page.getByText('Sample player',{exact:true}).waitFor()
  assert.equal(requests.at(-1).get('ranked_only'),'false')
  assert.equal(requests.at(-1).get('exclude_overtime'),'false')
  await page.getByLabel('僅段位對戰',{exact:true}).check()
  await page.getByText('Sample player',{exact:true}).waitFor()
  assert.equal(requests.at(-1).get('ranked_only'),'true')
  await page.getByRole('button',{name:'下一頁',exact:true}).click()
  await page.getByText('2 / 5',{exact:true}).waitFor()
  await page.getByLabel('不考慮加時',{exact:true}).check()
  await page.getByText('1 / 5',{exact:true}).waitFor()
  assert.equal(requests.at(-1).get('exclude_overtime'),'true')
  await page.evaluate(async()=>{const {setLocale}=await import('/src/i18n.ts');setLocale('en')})
  await page.getByText('Quad Flower',{exact:true}).waitFor()
  assert.equal(await page.locator('.leaderboard-tiles .tile').count(),2)
  assert.equal(await page.locator('#leaderboard-dialog').evaluate(e=>e.scrollWidth<=e.clientWidth),true)
  console.log('Rules: all locales, tabs and Quad terminology passed. Leaderboard: default filters, filtering, pagination reset and winning tile rendering passed.')
} finally {await browser.close();await server.close()}
