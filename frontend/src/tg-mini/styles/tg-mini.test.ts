import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, it } from 'vitest'

const SRC = join(__dirname, '..', '..')

function read(extension: string): string {
  return readdirSync(SRC, { recursive: true, encoding: 'utf8' })
    .filter((file) => file.endsWith(extension) && !file.includes('.test.'))
    .map((file) => readFileSync(join(SRC, file), 'utf8'))
    .join('\n')
}

// При слиянии апстрима из файла пропали стили карточек узлов, CIDR и WARP: экраны открывались без сетки.
it('у каждого класса tg-mini-* в разметке есть стиль', () => {
  const code = read('.tsx')
  const all = (source: string, pattern: RegExp) => [...source.matchAll(pattern)].map((match) => match[1])
  const styled = new Set(all(read('.css'), /\.(tg-mini-[\w-]+)/g))
  const ids = new Set(all(code, /(?:\bid|htmlFor)=["'{]+(tg-mini-[\w-]+)/g))
  // классы стоят внутри строки; «tg-mini-boot» - ключ в main.tsx, «--tg-mini-*» - переменные
  const used = new Set(all(code, /(?<![\w/-])(tg-mini-[\w-]+)/g).filter((name) => !ids.has(name) && name !== 'tg-mini-boot'))
  expect([...used].filter((name) => !styled.has(name))).toEqual([])
})
