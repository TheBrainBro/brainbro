import { Editor } from '@tiptap/core'
import { TaskItem, TaskList } from '@tiptap/extension-list'
import { Markdown } from '@tiptap/markdown'
import StarterKit from '@tiptap/starter-kit'
import { afterEach, describe, expect, it } from 'vitest'

import { blocksOf, patchDocument, positionMap } from './visualMarkdown'
import { Wikilink } from './visualWikilinks'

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
    extensions: [
      StarterKit.configure({ link: { openOnClick: false, autolink: false }, underline: false, trailingNode: false }),
      TaskList,
      TaskItem.configure({ nested: true }),
      Markdown,
      Wikilink,
    ],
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
})
