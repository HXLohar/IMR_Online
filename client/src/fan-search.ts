export const simplifiedFanCharacters: Record<string, string> = {
  '兩': '两', '單': '单', '報': '报', '寶': '宝', '對': '对', '帶': '带', '搶': '抢',
  '數': '数', '斷': '断', '會': '会', '槓': '杠', '燈': '灯', '環': '环', '節': '节',
  '純': '纯', '綠': '绿', '聽': '听', '華': '华', '蓮': '莲', '連': '连', '釣': '钓',
  '鏡': '镜', '門': '门', '開': '开', '雙': '双', '順': '顺', '風': '风', '鳴': '鸣',
  '萬': '万', '長': '长', '獅': '狮', '東': '东', '組': '组', '為': '为', '總': '总', '計': '计', '張': '张', '將': '将',
  '齊': '齐', '龍': '龙', '撈': '捞',
}

export function normalizeFanSearch(value: string): string {
  return Array.from(value.normalize('NFKC').toLowerCase(), character =>
    simplifiedFanCharacters[character] ?? (character === '么' ? '幺' : character)
  ).join('').replace(/[^\p{L}\p{N}]/gu, '')
}

export function matchesFanSearch(fan: { name_c: string; name_e: string }, query: string): boolean {
  const names = [fan.name_c, fan.name_e].map(normalizeFanSearch)
  return query.trim().split(/\s+/).map(normalizeFanSearch).every(term =>
    names.some(name => name.includes(term)))
}
