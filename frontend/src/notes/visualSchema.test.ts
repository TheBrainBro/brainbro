import { Editor } from '@tiptap/core'
import type { Node as PMNode } from '@tiptap/pm/model'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { sourceOnly } from './visualMarkdown'
import { markdownExtensions } from './visualSchema'

let editor: Editor

beforeEach(() => {
  editor = new Editor({ element: document.createElement('div'), extensions: markdownExtensions() })
})

afterEach(() => editor.destroy())

const node = (type: string, content: PMNode[] = [], attrs?: Record<string, unknown>) =>
  editor.schema.node(type, attrs, content)
const text = (value: string) => editor.schema.text(value)
const paragraph = (...content: PMNode[]) => node('paragraph', content)
const item = (...content: PMNode[]) => node('listItem', content.length ? content : [paragraph()])
const doc = (...content: PMNode[]) => node('doc', content)

/** What the document is written as, after checking that it reads back the same. */
function written(document: PMNode) {
  const markdown = editor.markdown!.serialize(document.toJSON())
  const back = editor.schema.nodeFromJSON(editor.markdown!.parse(markdown))
  expect(back.toJSON()).toEqual(document.toJSON())
  expect(sourceOnly(markdown)).toBe(false)
  return markdown
}

describe('what the visual editor writes', () => {
  it.each([
    ['2026. A year', '2026\\. A year'],
    ['1) one', '1\\) one'],
    ['- x', '\\- x'],
    ['+ x', '\\+ x'],
    ['* x', '\\* x'],
    ['# x', '\\# x'],
    ['###', '\\###'],
    ['> x', '\\> x'],
    ['---', '\\---'],
    ['- - -', '\\- - -'],
    ['===', '\\==='],
    ['--|--', '\\--|--'],
    ['::: card', '\\::: card'],
    ['    four', '&#32;&#32;&#32;&#32;four'],
    ['\tx', '&#9;x'],
    ['```', '\\`\\`\\`'],
    ['2026 was a year', '2026 was a year'],
  ])('escapes paragraph text that reads as a block: %s', (typed, markdown) => {
    expect(written(doc(paragraph(text(typed))))).toBe(markdown)
  })

  it('escapes a block marker after a line break too', () => {
    const lines = paragraph(text('a'), node('hardBreak'), text('- b'), node('hardBreak'), text('==='))
    expect(written(doc(lines))).toBe('a  \n\\- b  \n\\===')
  })

  it.each([
    ['a < b & c > d', 'a < b & c > d'],
    ['<3 you', '<3 you'],
    ['AT&T', 'AT&T'],
    ['a<b', 'a&lt;b'],
    ['<div>x</div>', '&lt;div>x&lt;/div>'],
    ['&copy;', '&amp;copy;'],
    ['&#32;', '&amp;#32;'],
  ])('keeps <, & and > as typed unless they read as HTML: %s', (typed, markdown) => {
    expect(written(doc(paragraph(text(typed))))).toBe(markdown)
  })

  it('keeps code exactly as typed', () => {
    const code = editor.schema.text('a <= b && c > d', [editor.schema.mark('code')])
    expect(written(doc(paragraph(code)))).toBe('`a <= b && c > d`')
  })

  it('fences a code block longer than any fence inside it', () => {
    const block = node('codeBlock', [text('x\n```\ny\n````js')], { language: 'md' })
    expect(written(doc(block))).toBe('`````md\nx\n```\ny\n````js\n`````')
    expect(written(doc(node('codeBlock', [text('plain')])))).toBe('```\nplain\n```')
    expect(written(doc(node('codeBlock', [], { language: 'js' })))).toBe('```js\n\n```')
  })

  it('writes empty headings and keeps a closing #', () => {
    expect(written(doc(node('heading', [], { level: 2 }), paragraph(text('b'))))).toBe('##\n\nb')
    expect(written(doc(node('heading', [text('C# rocks #')], { level: 1 })))).toBe('# C# rocks \\#')
    expect(written(doc(node('heading', [text('#')], { level: 1 })))).toBe('# \\#')
    expect(written(doc(node('heading', [text(' padded ')], { level: 3 })))).toBe('### &#32;padded&#32;')
  })

  it('writes empty list items as bare markers', () => {
    expect(written(doc(node('bulletList', [item(), item(paragraph(text('x'))), item()])))).toBe('-\n- x\n-')
    expect(written(doc(node('orderedList', [item(), item(paragraph(text('x')))])))).toBe('1.\n2. x')
  })

  it('keeps adjacent lists apart', () => {
    const list = (value: string) => node('bulletList', [item(paragraph(text(value)))])
    const nested = node('bulletList', [item(paragraph(text('y')), list('z'))])
    expect(written(doc(list('x'), nested))).toBe('- x\n\n* y\n  - z')
    const task = (value: string) => node('taskList', [node('taskItem', [paragraph(text(value))], { checked: false })])
    expect(written(doc(task('a'), task('b')))).toBe('- [ ] a\n\n* [ ] b')
  })

  it('escapes a quote marker inside a quote', () => {
    expect(written(doc(node('blockquote', [paragraph(text('> x'))])))).toBe('> \\> x')
  })
})
