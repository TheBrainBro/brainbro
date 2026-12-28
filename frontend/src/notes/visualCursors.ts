import { Extension, type Editor } from '@tiptap/core'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'
import * as Y from 'yjs'

import type { LiveNote } from './live'
import type { PositionMap } from './visualMarkdown'

/*
 * Who else is editing, and where, in the visual editor. Cursors travel as the
 * source editor sends them (y-codemirror's `cursor` awareness field: relative
 * positions in the shared Markdown), so people see each other whichever
 * editor each of them uses.
 */

export const remoteCursors = new PluginKey<DecorationSet>('remoteCursors')

export const RemoteCursors = Extension.create({
  name: 'remoteCursors',
  addProseMirrorPlugins() {
    return [
      new Plugin<DecorationSet>({
        key: remoteCursors,
        state: {
          init: () => DecorationSet.empty,
          apply: (tr, set) => tr.getMeta(remoteCursors) ?? set.map(tr.mapping, tr.doc),
        },
        props: { decorations: (state) => remoteCursors.getState(state) },
      }),
    ]
  },
})

type Cursor = { anchor: unknown; head: unknown }
type User = { name?: string; color?: string; colorLight?: string }

function indexOf(live: LiveNote, position: unknown) {
  if (!position) return null
  const absolute = Y.createAbsolutePositionFromRelativePosition(
    Y.createRelativePositionFromJSON(position),
    live.doc,
  )
  return absolute && absolute.type === live.text ? absolute.index : null
}

function caret(name: string, color: string) {
  const caret = document.createElement('span')
  caret.className = 'visual-remote-caret'
  caret.style.borderColor = color
  caret.setAttribute('aria-hidden', 'true')
  const label = document.createElement('span')
  label.className = 'visual-remote-name'
  label.style.backgroundColor = color
  label.textContent = name
  caret.append(label)
  return caret
}

/** Draws the other sessions' cursors and selections. */
export function showRemoteCursors(editor: Editor, live: LiveNote, map: PositionMap | null) {
  const found: Decoration[] = []
  if (map) {
    live.awareness.getStates().forEach((state, client) => {
      const cursor = state.cursor as Cursor | null | undefined
      const user = state.user as User | undefined
      if (client === live.doc.clientID || !cursor || !user?.color) return
      const anchor = indexOf(live, cursor.anchor)
      const head = indexOf(live, cursor.head)
      if (anchor === null || head === null) return
      const from = map.fromMarkdown(Math.min(anchor, head))
      const to = map.fromMarkdown(Math.max(anchor, head))
      if (from < to) {
        found.push(
          Decoration.inline(from, to, {
            class: 'visual-remote-selection',
            style: `background-color: ${user.colorLight ?? user.color + '33'}`,
          }),
        )
      }
      const name = user.name ?? ''
      found.push(
        Decoration.widget(map.fromMarkdown(head), () => caret(name, user.color!), {
          key: `${client}:${name}:${user.color}`,
          side: -1,
        }),
      )
    })
  }
  const current = remoteCursors.getState(editor.state)
  if (!found.length && (!current || current === DecorationSet.empty)) return
  editor.view.dispatch(
    editor.state.tr
      .setMeta(remoteCursors, DecorationSet.create(editor.state.doc, found))
      .setMeta('addToHistory', false),
  )
}

/** Tells the others where this session's cursor is, if it moved. */
export function publishCursor(editor: Editor, live: LiveNote, map: PositionMap) {
  const { anchor, head } = editor.state.selection
  const next = {
    anchor: Y.createRelativePositionFromTypeIndex(live.text, map.toMarkdown(anchor)),
    head: Y.createRelativePositionFromTypeIndex(live.text, map.toMarkdown(head)),
  }
  const current = live.awareness.getLocalState()?.cursor as Cursor | null | undefined
  if (
    current &&
    Y.compareRelativePositions(Y.createRelativePositionFromJSON(current.anchor), next.anchor) &&
    Y.compareRelativePositions(Y.createRelativePositionFromJSON(current.head), next.head)
  )
    return
  live.awareness.setLocalStateField('cursor', next)
}
