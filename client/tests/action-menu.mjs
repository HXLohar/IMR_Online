import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import vm from 'node:vm'
import ts from 'typescript'

class Element {
  constructor(tagName = 'div') {
    this.tagName = tagName; this.className = ''; this.children = []; this.hidden = false
    this.classList = {
      contains: name => this.className.split(' ').includes(name),
      add: (...names) => { this.className = [...new Set([...this.className.split(' '), ...names])].join(' ').trim() },
      remove: (...names) => { this.className = this.className.split(' ').filter(name => !names.includes(name)).join(' ') },
      toggle: (name, active) => active ? this.classList.add(name) : this.classList.remove(name),
    }
  }
  appendChild(child) {
    if (child.parentElement) child.parentElement.children = child.parentElement.children.filter(item => item !== child)
    this.children.push(child); child.parentElement = this; return child
  }
  insertBefore(child, before) { const i = this.children.indexOf(before); this.children.splice(i < 0 ? this.children.length : i, 0, child) }
  replaceChildren() { this.children = [] }
  querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null }
  scrollIntoView() {}
  addEventListener(_, callback) { this.click = callback }
  get childElementCount() { return this.children.length }
  get firstElementChild() { return this.children[0] ?? null }
  querySelectorAll(selector) {
    return this.children.flatMap(child => [
      ...(selector.startsWith('.') ? child.classList?.contains(selector.slice(1)) : child.tagName === selector) ? [child] : [],
      ...(child.querySelectorAll?.(selector) ?? []),
    ])
  }
}
const menu = new Element(), parent = new Element(), sent = []
const store = { claimOptions: ['straight_call', 'triplet_call', 'direct_quad_call', 'win', 'skip'],
  claimTile: '6d', hand: ['4d','5d','5d','6d','6d','6d','7d','8d'], pass_count: 0, straightTripletCount: 0,
  winScore: 800, claimDeadlineAt: Date.now() + 5000, currentSeat: 0, mySeat: 0, turnId: 1, myTurnOptions: [] }
const source = await readFile(new URL('../src/render/controls.ts', import.meta.url), 'utf8')
const functions = source.slice(source.indexOf('function getStraightCallOptions'), source.indexOf('function sendClaim'))
const context = vm.createContext({ store, document: { createElement: tagName => new Element(tagName), querySelector: () => parent,
  querySelectorAll: () => menu.querySelectorAll('.action-countdown') },
  window: { setInterval() {} }, Date, Math, Array, Boolean, String,
  el: id => id === 'action-menu' ? menu : parent, t: (key, values) => key === 'fans.score' ? values.score + ' points' : key,
  makeTile: tile => ({ tile }), makeBtn: (label, callback, ...classes) => { const button = new Element('button'); button.classList.add(...classes); button.textContent = label; button.click = callback; return button },
  sendClaim: (...args) => sent.push(args), sendQuad: (...args) => sent.push(args), sendTsumo() {}, renderControls() {},
  canAddStraightTripletCall: () => true })
vm.runInContext(ts.transpileModule('let _autoWinTimer = null, _skipOpenCalls = false, dismissedActionTurn = null;'+functions,
  { compilerOptions: { target: ts.ScriptTarget.ES2020 } }).outputText, context)
vm.runInContext('renderActionMenu()', context)
assert.equal(menu.querySelectorAll('button').length, 7, 'three chi combinations, pong, kong, win, cancel appear immediately')
assert.equal(menu.children.at(-1).textContent, 'controls.cancel')
menu.querySelectorAll('button')[0].click()
assert.equal(sent[0][0], 'straight_call')
assert.deepEqual(Array.from(sent[0][1]), ['4d','5d'])
menu.querySelectorAll('button')[3].click()
assert.equal(sent[1][0], 'triplet_call')
menu.children.at(-1).click()
assert.equal(sent[2][0], 'skip')
assert.equal(menu.querySelectorAll('.action-countdown').length, 1, 'only cancel has a countdown')
assert.ok(/^[0-5] s$/.test(menu.querySelectorAll('.action-countdown')[0].textContent))
assert.equal(menu.querySelectorAll('.win-choice').length, 1)
assert.equal(menu.querySelectorAll('.action-win-score')[0].textContent, '800')
assert.equal(menu.querySelectorAll('.win-choice')[0].textContent, 'controls.winShort')
assert.equal(menu.querySelectorAll('.win-choice')[0].querySelectorAll('.choice-tiles').length, 0, 'win button has no tile preview')
assert.equal(menu.children[0].className, 'action-choices')
assert.ok(menu.children.at(-1).classList.contains('menu-cancel'), 'cancel is separate from the choices')
store.claimOptions = []
store.myTurnOptions = ['concealed_quad_declare', 'upgraded_quad_declare']
store.concealedQuadTiles = ['1b', '2b']
store.upgradedQuadTiles = ['3b']
vm.runInContext('renderActionMenu()', context)
assert.equal(menu.querySelectorAll('button').length, 4, 'all self kong choices appear immediately, followed by cancel')
menu.querySelectorAll('button')[2].click()
assert.deepEqual(sent[3], ['upgraded_quad_declare', '3b'])
menu.children.at(-1).click()
vm.runInContext('renderActionMenu()', context)
assert.equal(menu.hidden, true)
store.turnId = 2
vm.runInContext('renderActionMenu()', context)
assert.equal(menu.hidden, false, 'dismissal resets for the next turn')
// Drive the actual keyboard handler against the same menu as mouse interactions.
Object.assign(context, {
  HTMLInputElement: class {}, HTMLTextAreaElement: class {},
  send: msg => sent.push([msg.action]), discard: tile => sent.push(['discard', tile]),
  sendTsumo: () => sent.push(['tsumo']), shortcutDiscardTiles: () => ['7b'],
})
let keydown
context.document.addEventListener = (_, cb) => { keydown = cb }
const shortcuts = source.slice(source.indexOf('export function initKeyboardShortcuts')).replace('export ', '')
vm.runInContext(ts.transpileModule(shortcuts + '\ninitKeyboardShortcuts(() => {})',
  { compilerOptions: { target: ts.ScriptTarget.ES2020 } }).outputText, context)
const press = key => keydown({ key, code: key === ' ' ? 'Space' : key, preventDefault() {} })
const drawMenu = () => vm.runInContext('renderActionMenu()', context)
sent.length = 0
press('Enter')
assert.equal(sent.length, 0)
press('2')
drawMenu()
press('Enter')
assert.deepEqual(sent.pop(), ['concealed_quad_declare', '2b'])
store.currentSeat = 1
store.myTurnOptions = []
store.claimOptions = ['straight_call', 'triplet_call', 'skip']
store.claimWindowId = 1
drawMenu()
press('Enter')
assert.equal(sent.length, 0)
press('4')
assert.equal(menu.querySelectorAll('.keyboard-selected').length, 1)
press('Enter')
assert.equal(sent.pop()[0], 'triplet_call')
store.claimOptions.push('win')
drawMenu()
press('1')
press('Enter')
assert.equal(sent.pop()[0], 'win')
store.claimWindowId++
store.claimOptions = ['triplet_call', 'skip']
drawMenu()
press('Enter')
assert.equal(sent.pop()[0], 'triplet_call')
store.claimOptions = []
store.currentSeat = 0
store.drawnTile = '3b'
store.myTurnOptions = ['discard', 'redraw', 'upgraded_quad_declare', 'tsumo']
drawMenu()
press('Enter')
assert.deepEqual(sent.pop(), ['tsumo'])
press(' ')
assert.deepEqual(sent.pop(), ['upgraded_quad_declare', '3b'])
store.drawnTile = '5b'
press(' ')
assert.deepEqual(sent.pop(), ['redraw'])
store.myTurnOptions = ['discard']
drawMenu()
press(' ')
assert.deepEqual(sent.pop(), ['discard', '5b'])
store.drawnTile = null
press(' ')
assert.equal(sent.length, 0)
press('1')
assert.deepEqual(sent.pop(), ['discard', '7b'])
console.log('Action menu and keyboard checks passed')
