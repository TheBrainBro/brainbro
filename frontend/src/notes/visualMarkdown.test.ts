import { Editor } from '@tiptap/core'
import { afterEach, describe, expect, it } from 'vitest'

import { blocksOf, keepsText, patchDocument, positionMap, sourceOnly } from './visualMarkdown'
import { markdownExtensions } from './visualSchema'

const NOTE = [
  '# Trip',
  'Plan with [[Ana]] and **bold *nested*** text, `[[not a link]]` in code.',
  '- one\n- two with [[Budget#Food|food]]\n  - nested',
  '1. first\n2. second',
  '- [ ] book\n- [x] pack',
  '> quoted [[Map|the map]]',
  '```js\nconst links = "[[x]]"\n```',
  '---',
  'Escaped \\*stars\\* and a [link](https://example.com).',
].join('\n\n')

let editors: Editor[] = []

function editorWith(body: string) {
  const editor = new Editor({
    element: document.createElement('div'),
    extensions: markdownExtensions(),
  })
  editors.push(editor)
  editor.commands.setContent(editor.markdown!.parse(body))
  return editor
}

afterEach(() => {
  for (const editor of editors) editor.destroy()
  editors = []
})

describe('visual Markdown', () => {
  it('reads and writes wikilinks exactly as written, outside code', () => {
    const editor = editorWith(NOTE)
    expect(editor.getMarkdown()).toBe(NOTE)
    const links: string[] = []
    editor.state.doc.descendants((node) => {
      if (node.type.name === 'wikilink') links.push(node.attrs.target)
    })
    expect(links).toEqual(['Ana', 'Budget', 'Map'])
  })

  it('writes the same Markdown block by block as all at once', () => {
    const editor = editorWith(NOTE)
    expect(blocksOf(editor, editor.state.doc).join('\n\n')).toBe(editor.getMarkdown())
  })

  it('writes empty paragraphs block by block as all at once', () => {
    const editor = editorWith('Before')
    const empty = { type: 'paragraph' }
    editor.commands.setContent({
      type: 'doc',
      content: [{ type: 'paragraph', content: [{ type: 'text', text: 'Before' }] }, empty, empty, empty, { type: 'horizontalRule' }, empty],
    })
    expect(blocksOf(editor, editor.state.doc).join('\n\n')).toBe(editor.getMarkdown())
  })

  it.each([
    ['an edit inside a block', NOTE.replace('Plan with', 'Plans with')],
    ['a new block at the start', 'New start\n\n' + NOTE],
    ['a new block at the end', NOTE + '\n\nThe end'],
    ['a list item that joins the list', NOTE.replace('- two', '- one and a half\n- two')],
    ['a removed block', NOTE.replace('> quoted [[Map|the map]]\n\n', '')],
    ['a new link', NOTE.replace('Escaped', 'See [[Ana]]. Escaped')],
  ])('parses only the blocks around %s', (_case, body) => {
    const editor = editorWith(NOTE)
    const patched = patchDocument(editor, editor.state.doc, NOTE, body)!
    expect(patched.eq(editor.schema.nodeFromJSON(editor.markdown!.parse(body)))).toBe(true)
    expect(editor.markdown!.serialize(patched.toJSON())).toBe(body)
  })

  it('maps positions between the text and its Markdown', () => {
    const editor = editorWith(NOTE)
    const map = positionMap(editor, editor.state.doc, NOTE)!
    for (const word of ['Trip', 'Plan', 'nested', 'two', 'second', 'pack', 'quoted', 'Escaped']) {
      let found = -1
      editor.state.doc.descendants((node, pos) => {
        if (found < 0 && node.isText && node.text!.includes(word)) found = pos + node.text!.indexOf(word)
      })
      const offset = map.toMarkdown(found)
      expect(NOTE.slice(offset, offset + word.length)).toBe(word)
      expect(map.fromMarkdown(offset)).toBe(found)
    }
  })

  it("won't map Markdown the document doesn't read as", () => {
    const editor = editorWith(NOTE)
    expect(positionMap(editor, editor.state.doc, NOTE + ' changed')).toBeNull()
  })

  it.each([
    ['a table', 'intro\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\noutro'],
    ['a table without outer pipes', 'a | b\n--|--\n1 | 2'],
    ['frontmatter', '---\ntitle: Trip\ntags: [a]\n---\n\nbody'],
    ['frontmatter closed with dots', '---\r\ntitle: Trip\r\n...\r\nbody'],
    ['a link definition', 'see [the map][map]\n\n[map]: https://example.com'],
    ['a link definition in a quote', '> [map]: https://example.com'],
    ['a footnote', 'text[^1]\n\n[^1]: note'],
    ['an image', '![Map](attachments/map.png)'],
    ['HTML', 'a <kbd>b</kbd>'],
  ])('keeps a note with %s in Markdown', (_case, body) => {
    expect(sourceOnly(body)).toBe(true)
  })

  it.each([
    ['dividers', '---\n\ntext\n\n---'],
    ['an unclosed divider at the start', '---\ntitle: Trip'],
    ['a divider after the first line', 'intro\n---\ntitle: Trip\n---'],
    ['a pipe in text', 'a | b'],
    ['escaped markers', '\\---\n\n\\--|--'],
    ['a link', '[map](https://example.com)'],
  ])('shows %s visually', (_case, body) => {
    expect(sourceOnly(body)).toBe(false)
  })

  it('tells a rewrite of the syntax from one that drops text', () => {
    expect(keepsText('* one\n* two\n\n__bold__ &amp; [X]', '- one\n- two\n\n**bold** & \\[x\\]')).toBe(true)
    expect(keepsText('Heading\n===', '# Heading')).toBe(true)
    expect(keepsText('intro\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\noutro', 'intro\n\noutro')).toBe(false)
    expect(keepsText('see [x][r]\n\n[r]: https://a.com', 'see [x](https://a.com)')).toBe(false)
  })
})
