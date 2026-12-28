import type { Editor, JSONContent } from '@tiptap/core'
import { Fragment, type Node as PMNode } from '@tiptap/pm/model'

import { differingRange } from './live'

/*
 * The visual editor's document and the note's Markdown, block by block. The
 * serializer writes the top-level blocks joined by a blank line, and each
 * block depends only on itself and the block before it (an empty paragraph
 * after another one). So an unchanged block keeps its Markdown, a remote edit
 * only needs to parse the blocks it touches, and a position in one maps to a
 * position in the other inside a single block.
 */

const SEPARATOR = '\n\n'

// Only the source editor shows these. Never interpret raw HTML or load a
// remote image from the note in the browser. Tables, footnotes and link
// definitions have no visual block: the visual editor would drop them.
const SOURCE_ONLY = new RegExp(
  [
    String.raw`!\[`,
    String.raw`^\s*:::`,
    String.raw`<\/?[a-z!]`,
    String.raw`\s"(?:card|embed)"\)`,
    // Footnotes and link reference definitions, also in a quote.
    String.raw`^[ \t]{0,3}(?:>[ \t]?)*\[[^\]\n]+\]:`,
    // A table's delimiter row: `|---|:--:|`, `--|--`.
    String.raw`^(?=[^\n]*\|)(?=[^\n]*-)[ \t]*[|:-][ \t|:-]*$`,
  ].join('|'),
  'im',
)
/** YAML frontmatter: `---` on the note's first line, non-blank lines, then `---` or `...`. */
function hasFrontmatter(body: string) {
  const lines = body.split(/\r?\n/)
  if (!/^---[ \t]*$/.test(lines[0])) return false
  for (const line of lines.slice(1)) {
    if (/^(?:---|\.\.\.)[ \t]*$/.test(line)) return true
    if (!/\S/.test(line)) return false
  }
  return false
}

/** Images, attachments, embeds, HTML, tables, footnotes or frontmatter: the visual editor can't show them. */
export function sourceOnly(body: string) {
  return SOURCE_ONLY.test(body) || hasFrontmatter(body)
}

const WORDS = /[\p{L}\p{N}]+/gu
const ENTITY = /&(?:#\d+|#x[\da-f]+|\w+);/gi

function wordsOf(markdown: string) {
  return (markdown.replace(ENTITY, ' ').match(WORDS)?.join('') ?? '').toLowerCase()
}

/**
 * Whether `rewritten` still has every letter and digit of `body`, in order
 * (entities aside): a parse that rewrites the syntax of a note, but drops none
 * of its text.
 */
export function keepsText(body: string, rewritten: string) {
  const kept = wordsOf(rewritten)
  let at = 0
  for (const char of wordsOf(body)) {
    at = kept.indexOf(char, at)
    if (at < 0) return false
    at += char.length
  }
  return true
}

const rendered = new WeakMap<PMNode, { previous: PMNode | null; markdown: string }>()

function blockMarkdown(editor: Editor, node: PMNode, previous: PMNode | null) {
  const cached = rendered.get(node)
  if (cached && cached.previous === previous) return cached.markdown
  const json = node.toJSON() as JSONContent
  const parent: JSONContent = { type: 'doc', content: previous ? [previous.toJSON(), json] : [json] }
  const markdown = editor.markdown!.renderNodes(json, parent, '', previous ? 1 : 0, 0)
  rendered.set(node, { previous, markdown })
  return markdown
}

/** Each top-level block's Markdown, in order. */
export function blocksOf(editor: Editor, doc: PMNode) {
  const blocks: string[] = []
  let previous: PMNode | null = null
  doc.forEach((node) => {
    blocks.push(blockMarkdown(editor, node, previous))
    previous = node
  })
  return blocks
}

/** Where each block starts in the Markdown, or null when the blocks don't add up to it. */
function blockStarts(blocks: string[], markdown: string) {
  if (blocks.join(SEPARATOR) !== markdown) return null
  const starts: number[] = []
  let at = 0
  for (const block of blocks) {
    starts.push(at)
    at += block.length + SEPARATOR.length
  }
  return starts
}

function lastAtOrBefore(sorted: number[], value: number) {
  let low = 0
  let high = sorted.length - 1
  while (low < high) {
    const middle = (low + high + 1) >> 1
    if (sorted[middle] <= value) low = middle
    else high = middle - 1
  }
  return low
}

/**
 * `doc` (which reads as `shown`) changed to read as `body`: the new document,
 * parsing only the blocks around the change. Null when that can't be done
 * safely; the caller then parses the whole note.
 */
export function patchDocument(editor: Editor, doc: PMNode, shown: string, body: string) {
  const blocks = blocksOf(editor, doc)
  const starts = blockStarts(blocks, shown)
  if (!starts || !blocks.length) return null
  const { start, removed } = differingRange(shown, body)
  // One block more on each side: an edit can join or split its neighbors.
  const first = Math.max(0, lastAtOrBefore(starts, start) - 1)
  const last = Math.min(blocks.length - 1, lastAtOrBefore(starts, start + removed) + 1)
  const from = starts[first]
  const to = starts[last] + blocks[last].length + body.length - shown.length
  if (to < from) return null
  try {
    const parsed = editor.markdown!.parse(body.slice(from, to)).content ?? []
    const nodes = parsed.map((json) => editor.schema.nodeFromJSON(json))
    const children: PMNode[] = []
    doc.forEach((node, _offset, index) => {
      if (index === first) children.push(...nodes)
      if (index < first || index > last) children.push(node)
    })
    const next = doc.type.create(doc.attrs, Fragment.from(children))
    next.check()
    return next
  } catch {
    return null
  }
}

/*
 * Positions. Inside a block, the Markdown is its text in order with syntax
 * around it: line prefixes (`- `, `> `, `# `), mark delimiters, escapes and
 * links. Each character of the text is matched to the next copy of it in the
 * block's Markdown; a line's prefix is skipped first, so a text that starts
 * with `#` or `1` doesn't match the prefix. Good enough for showing where
 * someone is: it never has to be exact to the character.
 */

// Line prefixes of nested containers: indentation, quotes, list markers, tasks, headings.
const PREFIX = /^[ \t]*(?:(?:>[ \t]?|[-*+][ \t]+(?:\[[ xX]\][ \t]+)?|\d{1,9}[.)][ \t]+|#{1,6}[ \t]+)[ \t]*)*/
const FENCE = /^[ \t]*(?:```|~~~)[^\n]*\n/
// How far ahead a character may be: further away, it is escaped or encoded instead.
const REACH = 12

/** Pairs of (position in the block, offset in its Markdown), both increasing. */
type BlockMap = { positions: number[]; offsets: number[] }

const maps = new WeakMap<PMNode, { markdown: string; map: BlockMap }>()

function mapBlock(node: PMNode, markdown: string): BlockMap {
  const cached = maps.get(node)
  if (cached && cached.markdown === markdown) return cached.map
  const positions: number[] = [0]
  const offsets: number[] = [0]
  let at = 0
  let lines = 0
  const pair = (position: number) => {
    positions.push(position)
    offsets.push(at)
  }
  const find = (text: string) => {
    const found = markdown.indexOf(text, at)
    return found >= 0 && found - at <= REACH ? found : -1
  }
  const visit = (child: PMNode, pos: number) => {
    if (child.isTextblock) {
      if (lines++ > 0) {
        const newline = markdown.indexOf('\n', at)
        at = newline < 0 ? markdown.length : newline + 1
      }
      const line = markdown.slice(at)
      at += child.type.spec.code ? (FENCE.exec(line)?.[0].length ?? PREFIX.exec(line)![0].length) : PREFIX.exec(line)![0].length
      pair(pos + 1)
      return true
    }
    if (child.isText) {
      const text = child.text!
      for (let i = 0; i < text.length; i++) {
        const found = find(text[i])
        if (found >= 0) at = found
        pair(pos + i)
        at = Math.min(at + 1, markdown.length)
        pair(pos + i + 1)
      }
      return false
    }
    if (child.isInline && child.isLeaf) {
      const open = child.type.name === 'wikilink' ? find('[[') : -1
      if (open >= 0) at = open
      pair(pos)
      const close = child.type.name === 'wikilink' ? markdown.indexOf(']]', at) : markdown.indexOf('\n', at)
      at = close < 0 ? at : close + (child.type.name === 'wikilink' ? 2 : 1)
      pair(pos + 1)
      return false
    }
    return true
  }
  // The block itself is position 0; its content starts at 1.
  if (node.isTextblock) visit(node, 0)
  node.descendants((child, pos) => visit(child, pos + 1))
  positions.push(node.nodeSize)
  offsets.push(markdown.length)
  const map = { positions, offsets }
  maps.set(node, { markdown, map })
  return map
}

/** Translates positions between the document and the Markdown it reads as. */
export type PositionMap = {
  toMarkdown: (pos: number) => number
  fromMarkdown: (offset: number) => number
}

/** Null when `markdown` isn't what `doc` reads as. */
export function positionMap(editor: Editor, doc: PMNode, markdown: string): PositionMap | null {
  const blocks = blocksOf(editor, doc)
  const starts = blockStarts(blocks, markdown)
  if (!starts || !blocks.length) return null
  const nodeStarts: number[] = []
  const nodes: PMNode[] = []
  doc.forEach((node, offset) => {
    nodeStarts.push(offset)
    nodes.push(node)
  })
  return {
    toMarkdown(pos) {
      const index = lastAtOrBefore(nodeStarts, pos)
      const { positions, offsets } = mapBlock(nodes[index], blocks[index])
      const local = Math.min(pos - nodeStarts[index], nodes[index].nodeSize)
      return starts[index] + offsets[lastAtOrBefore(positions, local)]
    },
    fromMarkdown(offset) {
      const index = lastAtOrBefore(starts, offset)
      const { positions, offsets } = mapBlock(nodes[index], blocks[index])
      const local = Math.min(offset - starts[index], blocks[index].length)
      // Inside a node, never on its edge: a caret goes in text, not around the block.
      const pos = positions[lastAtOrBefore(offsets, local)]
      return nodeStarts[index] + Math.max(1, Math.min(pos, nodes[index].nodeSize - 1))
    },
  }
}
