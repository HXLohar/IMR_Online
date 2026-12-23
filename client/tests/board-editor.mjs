import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import ts from 'typescript'

async function moduleUrl(name, imports = {}) {
  let source = await readFile(new URL(`../src/${name}.ts`, import.meta.url), 'utf8')
  for (const [path, url] of Object.entries(imports)) source = source.replace(`'${path}'`, `'${url}'`)
  const js = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.ESNext } }).outputText
  return `data:text/javascript;base64,${Buffer.from(js).toString('base64')}`
}

const { randomRivers, readBoardFile, remainingTiles, riverPosition, riverSizes, sampleTiles } =
  await import(await moduleUrl('board-editor-data', { './tiles': await moduleUrl('tiles') }))
const seats = Array.from({ length: 4 }, () => ({ hand: [], river: [], calls: [] }))
assert.deepEqual(riverSizes(seats, 3, 0), [2, 2, 2, 2])
assert.deepEqual(riverSizes(seats, 3, 2), [3, 3, 3, 2])

// Claimants get one extra discard. The source loses the claimed tile from its visible river.
seats[2].calls.push({ kind: 'triplet_call', tile: 'R', source: 2, start: '' })
assert.deepEqual(riverSizes(seats, 15, 0), [13, 14, 15, 14])
seats[1].calls.push({ kind: 'upgraded_quad_declare', tile: 'G', source: 2, start: '' })
seats[3].calls.push({ kind: 'concealed_quad_declare', tile: 'Wh', source: 3, start: '' })
assert.deepEqual(riverSizes(seats, 4, 2), [3, 5, 5, 2])
assert.throws(() => riverSizes(seats, 1, 0), /巡數/)

seats[2].river = ['R']
const tiles = sampleTiles(remainingTiles(seats, null), 14)
const drawnTile = tiles.pop()
seats[0].hand = tiles
const rivers = randomRivers(seats, drawnTile, 4, 2)
assert.deepEqual(rivers.map(river => river.length), [3, 5, 5, 2])
assert.equal(rivers[2].at(-1), 'R')
rivers.forEach((river, seat) => { seats[seat].river = river })
assert.throws(() => randomRivers(seats, drawnTile, 100, 2), /剩餘牌張/)

const file = { version: 1, phase: 2, round: 4, drawnTile, seats }
assert.deepEqual(readBoardFile(JSON.stringify(file)), file)
seats[0].hand.push('1b')
assert.throws(() => readBoardFile(JSON.stringify(file)), /13/)
seats[0].hand.pop()
seats[0].river.push('G')
assert.throws(() => readBoardFile(JSON.stringify(file)), /四張/)

assert.deepEqual(riverPosition(0, 14, 15), { row: 3, column: 1 })
assert.deepEqual(riverPosition(2, 0, 15), { row: 3, column: 7 })
assert.deepEqual(riverPosition(1, 1, 15), { row: 3, column: 1 })
assert.deepEqual(riverPosition(1, 4, 15), { row: 4, column: 2 })
assert.deepEqual(riverPosition(3, 1, 15), { row: 2, column: 4 })
assert.deepEqual(riverPosition(3, 4, 15), { row: 1, column: 3 })
for (const seat of [1, 3]) {
  const positions = Array.from({ length: 40 }, (_, i) => riverPosition(seat, i, 40))
  assert.ok(positions.every(({ column }) => column >= 1 && column <= 4))
  assert.equal(new Set(positions.map(({ row, column }) => `${row},${column}`)).size, 40)
}
console.log('Board editor: round and claim counts, sampling, and JSON validation passed.')
