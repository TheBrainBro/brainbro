import type { NodeViewRendererProps } from '@tiptap/core'
import type { Node as ProseMirrorNode } from '@tiptap/pm/model'
import { Plugin, PluginKey, type EditorState } from '@tiptap/pm/state'
import { Decoration, DecorationSet, type NodeView } from '@tiptap/pm/view'

import { t } from '../i18n/i18n'
import { codeSpans, loadGrammars, onCodeGrammars, type CodeSpan } from '../lib/codeHighlight'

/*
 * Code blocks in the visual editor: colored by their language as the
 * Markdown editor colors them (lib/codeHighlight), with a field on the
 * block to pick or change that language.
 */

const key = new PluginKey<DecorationSet>('codeHighlight')

// A block's spans by node: an unchanged block isn't colored again. Emptied
// when a grammar loads, since blocks still waiting for it have none.
let colored = new WeakMap<ProseMirrorNode, CodeSpan[] | null>()

function spansOf(node: ProseMirrorNode) {
  let spans = colored.get(node)
  if (spans === undefined) {
    spans = codeSpans(node.textContent, String(node.attrs.language ?? ''))
    colored.set(node, spans)
  }
  return spans
}

function decorations(state: EditorState) {
  const found: Decoration[] = []
  state.doc.descendants((node, pos) => {
    if (node.type.name !== 'codeBlock') return true
    for (const { from, to, className } of spansOf(node) ?? []) {
      found.push(Decoration.inline(pos + 1 + from, pos + 1 + to, { class: className }))
    }
    return false
  })
  return DecorationSet.create(state.doc, found)
}

/** Colors code blocks, again each time a grammar they wait for loads. */
export function codeHighlighting() {
  return new Plugin<DecorationSet>({
    key,
    state: {
      init: (_config, state) => decorations(state),
      apply: (tr, previous, _old, state) =>
        tr.docChanged || tr.getMeta(key) ? decorations(state) : previous,
    },
    props: {
      decorations: (state) => key.getState(state),
    },
    view: (view) => ({
      destroy: onCodeGrammars(() => {
        colored = new WeakMap()
        if (!view.isDestroyed) view.dispatch(view.state.tr.setMeta(key, true))
      }),
    }),
  })
}

const SUGGESTIONS = 'code-block-languages'

/** The languages the field suggests, once, in the grammars' own chunk. */
function suggestLanguages() {
  if (document.getElementById(SUGGESTIONS)) return
  const list = document.createElement('datalist')
  list.id = SUGGESTIONS
  document.body.append(list)
  void loadGrammars().then((grammars) => {
    for (const { value, label } of grammars?.choices() ?? []) {
      const option = document.createElement('option')
      option.value = value
      option.label = label
      list.append(option)
    }
  })
}

/** What goes after the fence: one word, or the fence would keep only its first. */
export function fenceLanguage(text: string) {
  return text.trim().split(/\s+/)[0] ?? ''
}

/** A code block with a field for its language, in the block's corner. */
export function codeBlockView({ node, getPos, editor }: NodeViewRendererProps): NodeView {
  let current = node
  const dom = document.createElement('div')
  dom.className = 'code-block'
  const pre = document.createElement('pre')
  const code = document.createElement('code')
  pre.append(code)
  const input = document.createElement('input')
  input.className = 'code-language'
  input.type = 'text'
  input.spellcheck = false
  input.autocomplete = 'off'
  input.placeholder = t('editor.codeLanguage')
  input.setAttribute('aria-label', t('editor.codeLanguage'))
  input.setAttribute('list', SUGGESTIONS)
  const corner = document.createElement('div')
  corner.className = 'code-language-corner'
  corner.contentEditable = 'false'
  corner.append(input)
  dom.append(pre, corner)

  const show = (block: ProseMirrorNode) => {
    const language = String(block.attrs.language ?? '')
    code.className = language ? `language-${language}` : ''
    if (document.activeElement !== input) input.value = language
    input.disabled = !editor.isEditable
  }
  show(node)

  const commit = () => {
    const language = fenceLanguage(input.value)
    input.value = language
    const pos = getPos()
    if (pos === undefined || language === (current.attrs.language ?? '')) return
    editor.view.dispatch(
      editor.view.state.tr.setNodeMarkup(pos, undefined, {
        ...current.attrs,
        language: language || null,
      }),
    )
  }
  input.addEventListener('focus', suggestLanguages)
  input.addEventListener('change', commit)
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault()
      commit()
      editor.commands.focus()
    } else if (event.key === 'Escape') {
      event.preventDefault()
      input.value = String(current.attrs.language ?? '')
      editor.commands.focus()
    }
  })

  return {
    dom,
    contentDOM: code,
    update(block) {
      if (block.type !== current.type) return false
      current = block
      show(block)
      return true
    },
    // The field is the browser's, not the editor's.
    stopEvent: (event) => corner.contains(event.target as Node),
    // So is the field, and the language class `show` puts on the code.
    ignoreMutation: (mutation) =>
      (mutation.type === 'attributes' && mutation.target === code) ||
      (mutation.type !== 'selection' && !code.contains(mutation.target)),
  }
}
