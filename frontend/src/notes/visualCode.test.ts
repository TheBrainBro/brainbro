import { Editor } from '@tiptap/core'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { codeHtml } from '../lib/codeHighlight'
import { fenceLanguage } from './visualCode'
import { markdownExtensions } from './visualSchema'

let editor: Editor | undefined

afterEach(() => {
  editor?.destroy()
  editor = undefined
  document.body.replaceChildren()
})

function open(markdown: string) {
  const element = document.createElement('div')
  document.body.append(element)
  editor = new Editor({
    element,
    extensions: markdownExtensions(),
    content: markdown,
    contentType: 'markdown',
  })
  return editor
}

const field = () => editor!.view.dom.querySelector<HTMLInputElement>('input.code-language')!

describe('code blocks in the visual editor', () => {
  it('are colored once the grammar is in', async () => {
    const { view } = open('```js\nconst a = 1\n```')
    await vi.waitFor(() => expect(view.dom.querySelector('.code-keyword')?.textContent).toBe('const'))
    expect(view.dom.querySelector('.code-number')?.textContent).toBe('1')
  })

  it('stay plain in no known language', async () => {
    await vi.waitFor(() => expect(codeHtml('let a\n', 'js')).not.toBeNull())
    const { view } = open('```nope\nconst a = 1\n```\n\n```\nconst b\n```')
    expect(view.dom.querySelector('[class^="code-"]:not(.code-block, .code-language, .code-language-corner)')).toBeNull()
  })

  it('show their language, and take a new one', () => {
    const instance = open('```js\nlet a\n```')
    expect(field().value).toBe('js')

    field().value = ' python extra '
    field().dispatchEvent(new Event('change'))
    expect(instance.getMarkdown()).toBe('```python\nlet a\n```')
    expect(field().value).toBe('python')

    field().value = ''
    field().dispatchEvent(new Event('change'))
    expect(instance.getMarkdown()).toBe('```\nlet a\n```')
  })

  it('put the language back on Escape', () => {
    const instance = open('```js\nlet a\n```')
    field().value = 'rust'
    field().dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(field().value).toBe('js')
    expect(instance.getMarkdown()).toBe('```js\nlet a\n```')
  })

  it('suggest the languages there are', async () => {
    open('```js\nlet a\n```')
    field().dispatchEvent(new FocusEvent('focus'))
    await vi.waitFor(() =>
      expect(document.querySelector('#code-block-languages option[value="javascript"]')).not.toBeNull(),
    )
  })
})

describe('the language a fence takes', () => {
  it.each([
    ['js', 'js'],
    ['  rust  ', 'rust'],
    ['c++ extra', 'c++'],
    ['', ''],
    ['   ', ''],
  ])('%j is %j', (text, language) => expect(fenceLanguage(text)).toBe(language))
})
