import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import ts from 'typescript'

const source = await readFile(new URL('../src/fan-example.ts', import.meta.url), 'utf8')
const js = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.ESNext } }).outputText
const { fanExampleTags } = await import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`)
const tags = (notes, self_drawn = false) => fanExampleTags({ notes, self_drawn })
assert.deepEqual(tags('+LT+RQ+AQ+BOH+DW+EW', true), [
  { id: 411, selfDrawn: false }, { id: 111, selfDrawn: false },
  { id: 407, selfDrawn: true }, { id: 408, selfDrawn: false }, { id: 409, selfDrawn: true },
])
assert.deepEqual(tags('+DW+BOE'), [{ id: 412, selfDrawn: false }, { id: 112, selfDrawn: false }])
assert.deepEqual(tags('+LT'), [{ id: 409, selfDrawn: false }])
assert.deepEqual(tags('+AQ', true), [{ id: 407, selfDrawn: true }])
assert.deepEqual(tags('+DW', true), [{ id: 412, selfDrawn: false }, { id: 501, selfDrawn: false }])
assert.deepEqual(tags('', true), [{ id: 501, selfDrawn: false }])
assert.deepEqual(tags('+ unknown'), [])
assert.deepEqual(tags(' + ew + lt ', true), [{ id: 411, selfDrawn: false }, { id: 409, selfDrawn: true }])
console.log('Fan example tag checks passed')
