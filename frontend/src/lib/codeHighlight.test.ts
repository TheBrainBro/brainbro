import { describe, expect, it, vi } from 'vitest'

import { codeHtml, MAX_CODE, onCodeGrammars } from './codeHighlight'
import { renderNote } from './markdown'

describe('code block colors', () => {
  it('color a known language once its grammar is in, and tell the listeners', async () => {
    const listener = vi.fn()
    const stop = onCodeGrammars(listener)
    // Nothing is loaded up front: plain until the grammar comes.
    expect(codeHtml('const a = 1\n', 'js')).toBeNull()
    await vi.waitFor(() => expect(listener).toHaveBeenCalled())
    stop()

    expect(codeHtml('const a = "<b>" // c\n', 'js')).toBe(
      '<span class="code-keyword">const</span> a = ' +
        '<span class="code-string">&quot;&lt;b&gt;&quot;</span> ' +
        '<span class="code-comment">// c</span>\n',
    )
  })

  it('match the language as the Markdown editor does', async () => {
    codeHtml('x = None\n', 'Python')
    await vi.waitFor(() => expect(codeHtml('x = None\n', 'Python')).not.toBeNull())
    expect(codeHtml('x = None\n', 'py')).toContain('<span class="code-number">None</span>')
  })

  it.each(['', '   ', 'nope'])('leave %j plain', async (language) => {
    const listener = vi.fn()
    const stop = onCodeGrammars(listener)
    expect(codeHtml('if x: pass\n', language)).toBeNull()
    await new Promise((resolve) => setTimeout(resolve, 20))
    stop()
    expect(codeHtml('if x: pass\n', language)).toBeNull()
  })

  it('leave long code plain', async () => {
    await vi.waitFor(() => expect(codeHtml('let a\n', 'js')).not.toBeNull())
    expect(codeHtml('let a\n'.repeat(MAX_CODE / 6 + 1), 'js')).toBeNull()
  })

  it('show in a rendered note', async () => {
    await vi.waitFor(() => expect(codeHtml('let a\n', 'js')).not.toBeNull())
    expect(renderNote('```js\nlet a = "<x>"\n```')).toBe(
      '<pre><code class="language-js"><span class="code-keyword">let</span> a = ' +
        '<span class="code-string">"&lt;x&gt;"</span>\n</code></pre>\n',
    )
    expect(renderNote('```nope\nlet a\n```')).toBe(
      '<pre><code class="language-nope">let a\n</code></pre>\n',
    )
  })
})
