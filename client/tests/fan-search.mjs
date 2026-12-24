import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import ts from 'typescript'

const source = await readFile(new URL('../src/fan-search.ts', import.meta.url), 'utf8')
const js = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.ESNext } }).outputText
const { matchesFanSearch } = await import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`)
const gates = { name_c: '純正九蓮寶燈', name_e: 'SUPREME NINE GATES' }
for (const query of ['纯正九莲宝灯', '純正九蓮寶燈', '九莲', 'nine gates', 'NINE GATES', 'ｎｉｎｅ　ｇａｔｅｓ', '純正 gates', '']) {
  assert.ok(matchesFanSearch(gates, query), query)
}
assert.equal(matchesFanSearch(gates, 'seven pairs'), false)
assert.equal(matchesFanSearch(gates, '九莲 pairs'), false)
assert.ok(matchesFanSearch({ name_c: '海底撈月', name_e: 'GRAB MOON' }, '海底捞月'))
assert.ok(matchesFanSearch({ name_c: '十三幺(十三面聽)', name_e: 'ALL WAITS THIRTEEN ORPHANS' }, '十三么（十三面听）'))
assert.ok(matchesFanSearch({ name_c: '兩般雙龍會', name_e: 'TWO DOUBLE DRAGONS' }, '两般双龙会'))
assert.ok(matchesFanSearch({ name_c: '百萬雄獅', name_e: 'A Million Lions' }, '百万雄狮'))
assert.ok(matchesFanSearch({ name_c: '萬里長城', name_e: 'The Great Wall' }, '万里长城'))
console.log('Fan search checks passed')
