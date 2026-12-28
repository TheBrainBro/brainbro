import { Editor } from '@tiptap/core'
import { TaskItem, TaskList } from '@tiptap/extension-list'
import { Placeholder } from '@tiptap/extensions'
import { Markdown } from '@tiptap/markdown'
import type { Transaction } from '@tiptap/pm/state'
import StarterKit from '@tiptap/starter-kit'
import { useEffect, useEffectEvent, useLayoutEffect, useRef, useState } from 'react'

import { claimEvent, isClaimed } from '../capture/claims'
import { t } from '../i18n/i18n'
import { BlockControls } from './BlockControls'
import { EditorMenus } from './EditorMenus'
import type { SourcePosition } from './NoteEditor'
import { noteFilesOf } from './imageUploads'
import type { LiveNote } from './live'
import { publishCursor, remoteCursors, RemoteCursors, showRemoteCursors } from './visualCursors'
import { patchDocument, positionMap } from './visualMarkdown'
import { setWikilinkTitles, Wikilink } from './visualWikilinks'
import { useNoteTitles } from './wikilinks'

// BrainBro renders these in the source editor. Never interpret raw HTML or
// load a remote image from the note in the browser.
const needsSource = /!\[|^\s*:::|<\/?[a-z!]|^\[\^.+?\]:|\s"(?:card|embed)"\)/im

/**
 * Parse off the editing surface. A lossy conversion must never reach Y.Text.
 * `shown` is what the current document reads as: when given, only the blocks
 * around the change are parsed again.
 */
function readMarkdown(editor: Editor, body: string, shown?: string) {
  if (needsSource.test(body)) return null
  if (!body) return editor.schema.topNodeType.createAndFill()
  try {
    const markdown = editor.markdown!
    const patched = shown === undefined ? null : patchDocument(editor, editor.state.doc, shown, body)
    if (patched && markdown.serialize(patched.toJSON()) === body) return patched
    const doc = editor.schema.nodeFromJSON(markdown.parse(body))
    doc.check()
    return markdown.serialize(doc.toJSON()) === body ? doc : null
  } catch {
    // A malformed or unsupported note is still editable as Markdown.
    return null
  }
}

// Keep the local selection mapped through the smallest changed range. A remote
// replacement must not trigger another save or become a local undo step.
function receive(editor: Editor, body: string, shown?: string) {
  const next = readMarkdown(editor, body, shown)
  if (!next) return false
  const { doc, tr } = editor.state
  const from = doc.content.findDiffStart(next.content)
  if (from === null) return true
  const end = doc.content.findDiffEnd(next.content)!
  const overlap = Math.max(0, from - Math.min(end.a, end.b))
  tr.replace(from, end.a + overlap, next.slice(from, end.b + overlap))
  editor.view.dispatch(tr.setMeta('addToHistory', false).setMeta('preventUpdate', true))
  return true
}

// A temporary marker accounts for Markdown delimiters before the caret.
// This transaction only measures the offset. It is never dispatched.
function sourceOffset(editor: Editor, pos: number) {
  const marker = 'brainbro' + crypto.getRandomValues(new Uint32Array(4)).join('')
  const { doc } = editor.state.tr.insertText(marker, pos, pos)
  const at = editor.markdown!.serialize(doc.toJSON()).indexOf(marker)
  return at < 0 ? editor.getMarkdown().length : at
}

type Props = {
  initial: string
  live?: LiveNote
  firstLineIsTitle?: boolean
  onChange: (body: string) => void
  onSave?: () => void
  onSource: (position?: SourcePosition) => void
}

export function VisualEditor({ initial, live, firstLineIsTitle, onChange, onSave, onSource }: Props) {
  const host = useRef<HTMLDivElement>(null)
  const start = useRef(initial)
  const [editor, setEditor] = useState<Editor | null>(null)
  const change = useEffectEvent(onChange)
  const save = useEffectEvent(() => onSave?.())
  const source = useEffectEvent(onSource)
  const titles = useNoteTitles()
  const titlesNow = useEffectEvent(() => titles)

  useLayoutEffect(() => {
    let writing = false
    // What the document reads as, once it has been read or written.
    let shown: string | undefined
    const instance: Editor = new Editor({
      element: host.current!,
      extensions: [
        StarterKit.configure({
          undoRedo: live ? false : {},
          link: { openOnClick: false, autolink: false },
          underline: false,
          trailingNode: false,
        }),
        TaskList,
        TaskItem.configure({
          nested: true,
          a11y: { checkboxLabel: (node) => node.textContent || t('editor.tasks') },
        }),
        Placeholder.configure({
          placeholder: ({ pos }) =>
            pos === 0 && host.current?.closest('.visual-title')
              ? t('note.titlePlaceholder')
              : t('editor.blockHint'),
        }),
        Markdown,
        Wikilink,
        RemoteCursors,
      ],
      editorProps: {
        attributes: {
          class: 'markdown visual-note',
          role: 'textbox',
          'aria-multiline': 'true',
          'aria-label': t('editor.label'),
          spellcheck: 'true',
          lang: '',
        },
        handleKeyDown(_view, event) {
          if (!(event.metaKey || event.ctrlKey) || event.altKey) return false
          const key = event.key.toLowerCase()
          if (key === 's') {
            save()
            return true
          }
          if (!live || (key !== 'z' && key !== 'y')) return false
          if (key === 'y' || event.shiftKey) live.undoManager.redo()
          else live.undoManager.undo()
          return true
        },
        handleDOMEvents: {
          paste(view, event) {
            const data = event.clipboardData
            if (!data || isClaimed(event)) return false
            const text = data.getData('text/plain')
            const files = text ? null : noteFilesOf(data)
            if (!text && !files) return false
            claimEvent(event)
            if (!files && !needsSource.test(text)) return false
            event.preventDefault()
            const { from, to } = view.state.selection
            source({
              at: sourceOffset(instance, from),
              to: from === to ? undefined : sourceOffset(instance, to),
              files: files ?? undefined,
              text,
            })
            return true
          },
          dragover(_view, event) {
            if (event.dataTransfer?.types.includes('Files')) {
              claimEvent(event)
              event.preventDefault()
            }
            return false
          },
          drop(view, event) {
            const data = event.dataTransfer
            if (isClaimed(event) || !data?.types.includes('Files')) return false
            const files = noteFilesOf(data)
            if (!files) return true // Folders belong to the inbox.
            claimEvent(event)
            event.preventDefault()
            const hit = view.posAtCoords({ left: event.clientX, top: event.clientY })
            source({ at: sourceOffset(instance, hit?.pos ?? view.state.selection.from), files })
            return true
          },
        },
      },
      onUpdate({ editor }) {
        const body = editor.getMarkdown()
        shown = body
        if (live) {
          writing = true
          try {
            live.setText(body)
          } finally {
            writing = false
          }
        } else {
          change(body)
        }
      },
    })

    setWikilinkTitles(instance, titlesNow())

    // Cursors, at most once a frame: where this session is, and where the others are.
    let frame = 0
    function cursors() {
      if (!live || frame) return
      frame = requestAnimationFrame(() => {
        frame = 0
        if (instance.isDestroyed) return
        const body = live.text.toString()
        const map = shown === body ? positionMap(instance, instance.state.doc, body) : null
        if (map && instance.isFocused) publishCursor(instance, live, map)
        showRemoteCursors(instance, live, map)
      })
    }
    function othersMoved(_changes: unknown, origin: unknown) {
      if (origin !== 'local') cursors()
    }
    function moved({ transaction }: { transaction: Transaction }) {
      if (!transaction.getMeta(remoteCursors)) cursors()
    }

    function sync() {
      if (writing) return true
      const body = live?.text.toString() ?? start.current
      if (receive(instance, body, shown)) {
        shown = body
        cursors()
        return true
      }
      instance.setEditable(false, false)
      source()
      return false
    }

    const ready = sync()
    if (ready) {
      live?.text.observe(sync)
      live?.awareness.on('change', othersMoved)
      instance.on('selectionUpdate', moved)
      instance.on('focus', moved)
      setEditor(instance)
      instance.commands.focus('end', { scrollIntoView: false })
    }
    return () => {
      if (ready) {
        live?.text.unobserve(sync)
        live?.awareness.off('change', othersMoved)
      }
      cancelAnimationFrame(frame)
      // The source editor publishes its own once it has the focus.
      if (live?.awareness.getLocalState()?.cursor) live.awareness.setLocalStateField('cursor', null)
      instance.destroy()
    }
  }, [live])

  // Links resolve against the latest titles, and follow to the note.
  useEffect(() => {
    if (editor) setWikilinkTitles(editor, titles)
  }, [editor, titles])

  return (
    <div className={firstLineIsTitle ? 'relative visual-title' : 'relative'}>
      <div ref={host} />
      {firstLineIsTitle && (
        <p className="visual-hint pointer-events-none mt-5 text-sm text-zinc-400">{t('editor.blockHint')}</p>
      )}
      {editor && (
        <>
          <BlockControls editor={editor} />
          <EditorMenus editor={editor} />
        </>
      )}
    </div>
  )
}
