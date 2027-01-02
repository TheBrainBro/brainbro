import type { Extensions, JSONContent } from '@tiptap/core'
import { CodeBlock } from '@tiptap/extension-code-block'
import { Heading } from '@tiptap/extension-heading'
import { BulletList, ListItem, TaskItem, TaskList } from '@tiptap/extension-list'
import { Paragraph } from '@tiptap/extension-paragraph'
import { Markdown } from '@tiptap/markdown'
import StarterKit from '@tiptap/starter-kit'

import { t } from '../i18n/i18n'
import { codeBlockView, codeHighlighting } from './visualCode'
import { Wikilink } from './visualWikilinks'

/*
 * What the visual editor writes must read back as the same document, or the
 * note leaves the visual editor the next time it opens. Tiptap's Markdown
 * mostly does; these fill the gaps: text that would read as a block marker
 * (`- x`, `2026. A year`, `# x`, `---`, `> x`) or as HTML is escaped, code
 * blocks get a fence longer than any inside them, and empty items, empty
 * headings and adjacent lists keep their shape. `<`, `&` and `>` stay as
 * typed, unless Markdown would read them as HTML or an entity.
 */

/** Inline text, outside code: Markdown's own escapes, and entities only where needed. */
function encodeText(text: string) {
  return text
    .replace(/([\\`*_[\]~])/g, '\\$1')
    .replace(/&(?=#?\w+;)/g, '&amp;')
    .replace(/<(?=[a-z/!?])/gi, '&lt;')
}

// Spaces that open a line are dropped (or start indented code): written as entities.
function encodeIndent(indent: string) {
  return indent.replace(/ /g, '&#32;').replace(/\t/g, '&#9;')
}

/** A line of a paragraph, escaped where it would start a block. */
function escapeLineStart(line: string) {
  const indent = /^[ \t]+/.exec(line)?.[0]
  if (indent) return encodeIndent(indent) + line.slice(indent.length)
  // Bullets, headings, quotes and `:::` cards.
  if (/^(?:[-+](?=[ \t]|$)|#{1,6}(?=[ \t]|$)|>|:::)/.test(line)) return '\\' + line
  // An ordered list marker: `2026. A year`.
  const number = /^\d{1,9}(?=[.)](?:[ \t]|$))/.exec(line)
  if (number) return number[0] + '\\' + line.slice(number[0].length)
  // A divider, a heading underline or a table's delimiter row.
  if (/^[-=|:][-=|: \t]*$/.test(line) && /[-=]/.test(line)) return '\\' + line
  return line
}

export function escapeBlockStarts(markdown: string) {
  return markdown.split('\n').map(escapeLineStart).join('\n')
}

const VisualParagraph = Paragraph.extend({
  renderMarkdown(node, helpers, context) {
    return escapeBlockStarts(this.parent?.(node, helpers, context) ?? '')
  },
})

const VisualHeading = Heading.extend({
  renderMarkdown(node, helpers) {
    const marks = '#'.repeat(Number(node.attrs?.level) || 1)
    if (!node.content?.length) return marks
    const text = helpers
      .renderChildren(node.content)
      // A closing run of `#` would be dropped, and so would the spaces around the text.
      .replace(/(^|[ \t])(#+[ \t]*)$/, '$1\\$2')
      .replace(/^[ \t]+/, encodeIndent)
      .replace(/[ \t]+$/, encodeIndent)
    return `${marks} ${text}`
  },
})

const VisualCodeBlock = CodeBlock.extend({
  addNodeView() {
    return codeBlockView
  },
  addProseMirrorPlugins() {
    return [...(this.parent?.() ?? []), codeHighlighting()]
  },
  renderMarkdown(node, helpers) {
    const code = node.content ? helpers.renderChildren(node.content) : ''
    // Longer than any fence inside, so none of its lines closes it.
    let longest = 2
    for (const [, run] of code.matchAll(/^[ \t]*(`{3,})/gm)) longest = Math.max(longest, run.length)
    const fence = '`'.repeat(longest + 1)
    return `${fence}${node.attrs?.language || ''}\n${code}\n${fence}`
  },
})

// An empty item is its bare marker: `- ` with its space reads as text.
const VisualListItem = ListItem.extend({
  renderMarkdown(node, helpers, context) {
    const markdown: string = this.parent?.(node, helpers, context) ?? ''
    return /^\S+ $/.test(markdown) ? markdown.trimEnd() : markdown
  },
})

// A list right after another reads as part of it unless its marker differs.
function afterList(markdown: string, previous: JSONContent | null | undefined, type: string) {
  return previous?.type === type ? markdown.replace(/^-(?= |$)/gm, '*') : markdown
}

const VisualBulletList = BulletList.extend({
  renderMarkdown(node, helpers, context) {
    return afterList(this.parent?.(node, helpers, context) ?? '', context.previousNode, 'bulletList')
  },
})

const VisualTaskList = TaskList.extend({
  renderMarkdown(node, helpers, context) {
    return afterList(this.parent?.(node, helpers, context) ?? '', context.previousNode, 'taskList')
  },
})

type TextEncoder = { encodeTextForMarkdown: (text: string, ...rest: unknown[]) => string }

const VisualMarkdown = Markdown.extend({
  onBeforeCreate(event) {
    this.parent?.(event)
    // The manager encodes every `<`, `&` and `>`. Code comes back unchanged.
    const manager = this.editor.markdown as unknown as TextEncoder | undefined
    if (!manager) return
    const encode = manager.encodeTextForMarkdown.bind(manager)
    manager.encodeTextForMarkdown = (text, ...rest) =>
      encode(text, ...rest) === text ? text : encodeText(text)
  },
})

/** The visual editor's document and how it reads and writes Markdown. */
export function markdownExtensions({ undoRedo = true }: { undoRedo?: boolean } = {}): Extensions {
  return [
    StarterKit.configure({
      undoRedo: undoRedo ? {} : false,
      link: { openOnClick: false, autolink: false },
      underline: false,
      trailingNode: false,
      paragraph: false,
      heading: false,
      codeBlock: false,
      bulletList: false,
      listItem: false,
    }),
    VisualParagraph,
    VisualHeading,
    VisualCodeBlock,
    VisualBulletList,
    VisualListItem,
    VisualTaskList,
    TaskItem.configure({
      nested: true,
      a11y: { checkboxLabel: (node) => node.textContent || t('editor.tasks') },
    }),
    VisualMarkdown,
    Wikilink,
  ]
}
