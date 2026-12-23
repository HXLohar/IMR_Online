export function fanExampleTags(example: { notes: string; self_drawn: boolean }): Array<{ id: number; selfDrawn: boolean }> {
  const notes = new Set(example.notes.toUpperCase().split('+').map(note => note.trim()).filter(Boolean))
  const tags: Array<{ id: number; selfDrawn: boolean }> = []
  const add = (id: number, selfDrawn = false) => tags.push({ id, selfDrawn })
  if (notes.has('EW')) add(411)
  else if (notes.has('DW')) add(412)
  if (notes.has('BOH')) add(111)
  else if (notes.has('BOE')) add(112)
  if (notes.has('AQ')) add(407, true)
  if (notes.has('RQ')) add(408)
  if (notes.has('LT')) add(409, example.self_drawn)
  if (example.self_drawn && !['AQ', 'LT', 'BOH', 'BOE'].some(note => notes.has(note))) add(501)
  return tags
}
