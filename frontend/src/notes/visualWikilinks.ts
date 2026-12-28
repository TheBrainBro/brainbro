import { InputRule, Node, nodePasteRule, type Editor, type JSONContent } from '@tiptap/core'
import type { Node as PMNode } from '@tiptap/pm/model'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'

import { t } from '../i18n/i18n'
import { resolveWikilink, wikilinkLabel, type NoteTitles } from './wikilinks'

/*
 * `[[Title]]` links in the visual editor: one unit that reads as its text,
 * written back exactly as it was (`[[Title#heading|text]]`). Mod-click opens
 * the note; a link to no note is muted, as in the source editor.
 */

type Attrs = { target: string; heading: string | null; text: string | null }

// The source editor's syntax (wikilinks.ts), anchored for the tokenizer and the input rules.
const LINK = String.raw`\[\[([^\]|#\n]+)(?:#([^\]|\n]*))?(?:\|([^\]\n]*))?\]\]`
const AT_START = new RegExp('^' + LINK)
const TYPED = new RegExp('(?<!!)' + LINK + '$')
const PASTED = new RegExp('(?<!!)' + LINK, 'g')

function attrsOf(match: RegExpMatchArray): Attrs {
  return { target: match[1], heading: match[2] ?? null, text: match[3] ?? null }
}

export function wikilinkMarkdown({ target, heading, text }: Attrs) {
  return `[[${target}${heading === null ? '' : '#' + heading}${text === null ? '' : '|' + text}]]`
}

/** Where to find the note titles and how to open a note: set by the editor's owner. */
export type WikilinkStorage = { titles: NoteTitles | null }

const decorations = new PluginKey<DecorationSet>('wikilinkState')

function decorate(doc: PMNode, titles: NoteTitles | null) {
  if (!titles) return DecorationSet.empty
  const found: Decoration[] = []
  doc.descendants((node, pos) => {
    if (node.type.name !== 'wikilink') return !node.isTextblock || node.childCount > 0
    if (resolveWikilink(titles.index, node.attrs.target) === null) {
      found.push(
        Decoration.node(pos, pos + node.nodeSize, {
          class: 'wikilink-unresolved',
          title: t('markdown.noNoteWithTitle'),
        }),
      )
    }
    return false
  })
  return DecorationSet.create(doc, found)
}

/** The note titles links resolve against and follow to; redraws the links. */
export function setWikilinkTitles(editor: Editor, titles: NoteTitles | null) {
  ;(editor.storage as unknown as { wikilink: WikilinkStorage }).wikilink.titles = titles
  if (editor.isDestroyed) return
  editor.view.dispatch(editor.state.tr.setMeta(decorations, true).setMeta('addToHistory', false))
}

export const Wikilink = Node.create<object, WikilinkStorage>({
  name: 'wikilink',
  group: 'inline',
  inline: true,
  atom: true,
  selectable: true,

  addStorage: () => ({ titles: null }),

  addAttributes() {
    return {
      target: { default: '', parseHTML: (element) => element.getAttribute('data-target') ?? '' },
      heading: { default: null, parseHTML: (element) => element.getAttribute('data-heading') },
      text: { default: null, parseHTML: (element) => element.getAttribute('data-text') },
    }
  },

  parseHTML: () => [{ tag: 'span[data-wikilink]' }],

  renderHTML({ node }) {
    const { target, heading, text } = node.attrs as Attrs
    const data: Record<string, string> = { 'data-wikilink': '', 'data-target': target, class: 'wikilink' }
    if (heading !== null) data['data-heading'] = heading
    if (text !== null) data['data-text'] = text
    return ['span', data, wikilinkLabel(node.attrs as Attrs)]
  },

  renderText: ({ node }) => wikilinkMarkdown(node.attrs as Attrs),

  markdownTokenizer: {
    name: 'wikilink',
    level: 'inline',
    start: (src: string) => src.indexOf('[['),
    tokenize(src: string) {
      const match = AT_START.exec(src)
      if (!match) return undefined
      // MarkdownToken's own `text` is a string: the link's text travels as `label`.
      const { target, heading, text } = attrsOf(match)
      return { type: 'wikilink', raw: match[0], target, heading, label: text }
    },
  },

  parseMarkdown: (token): JSONContent => ({
    type: 'wikilink',
    attrs: { target: token.target, heading: token.heading, text: token.label },
  }),

  renderMarkdown: (node: JSONContent) => wikilinkMarkdown(node.attrs as Attrs),

  addInputRules() {
    // The whole `[[…]]` becomes the link (nodeInputRule would keep the brackets).
    return [
      new InputRule({
        find: TYPED,
        handler: ({ state, range, match }) => {
          state.tr.replaceWith(range.from, range.to, this.type.create(attrsOf(match)))
        },
      }),
    ]
  },

  addPasteRules() {
    return [nodePasteRule({ find: PASTED, type: this.type, getAttributes: attrsOf })]
  },

  addProseMirrorPlugins() {
    const storage = this.storage
    return [
      new Plugin<DecorationSet>({
        key: decorations,
        state: {
          init: (_config, state) => decorate(state.doc, storage.titles),
          apply: (tr, set) =>
            tr.docChanged || tr.getMeta(decorations) ? decorate(tr.doc, storage.titles) : set,
        },
        props: {
          decorations: (state) => decorations.getState(state),
          handleDOMEvents: {
            click(view, event) {
              if (!(event.metaKey || event.ctrlKey) || !(event.target instanceof Element)) return false
              const link = event.target.closest('[data-wikilink]')
              if (!link || !view.dom.contains(link)) return false
              const node = view.state.doc.nodeAt(view.posAtDOM(link, 0))
              const titles = storage.titles
              const id = node && titles && resolveWikilink(titles.index, node.attrs.target)
              if (!id) return false
              event.preventDefault()
              titles.open(id)
              return true
            },
          },
        },
      }),
    ]
  },
})
