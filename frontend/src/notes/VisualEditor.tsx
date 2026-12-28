import type { ChangeDesc } from '@codemirror/state'
import { Editor } from '@tiptap/core'
import { TaskItem, TaskList } from '@tiptap/extension-list'
import { Placeholder } from '@tiptap/extensions'
import { Markdown } from '@tiptap/markdown'
import type { Transaction } from '@tiptap/pm/state'
import StarterKit from '@tiptap/starter-kit'
import { useEffect, useEffectEvent, useLayoutEffect, useRef, useState, type RefObject } from 'react'
import type { YTextEvent } from 'yjs'

import { claimEvent, isClaimed } from '../capture/claims'
import { t } from '../i18n/i18n'
import { BlockControls } from './BlockControls'
import { EditorMenus } from './EditorMenus'
import type { SourcePosition } from './NoteEditor'
import { noteFilesOf } from './imageUploads'
import { differingRange, remoteChange, type LiveNote } from './live'
import { publishCursor, remoteCursors, RemoteCursors, showRemoteCursors } from './visualCursors'
import { blocksOf, patchDocument, positionMap, sourceOnly } from './visualMarkdown'
import { setWikilinkTitles, Wikilink } from './visualWikilinks'
import { useNoteTitles } from './wikilinks'

/** Blank lines at the end mean nothing in Markdown: the document leaves them out and writes them back. */
function splitTail(body: string) {
  const content = body.replace(/\s+$/, '')
  return { content, tail: body.slice(content.length) }
}

/**
 * Parse off the editing surface. A lossy conversion must never reach Y.Text,
 * unless the user chose to edit the note visually anyway (`lossy`).
 * `shown` is what the current document reads as, without its tail: when
 * given, only the blocks around the change are parsed again.
 */
function readMarkdown(editor: Editor, body: string, shown: string | undefined, lossy: boolean) {
  if (sourceOnly(body)) return null
  const { content } = splitTail(body)
  if (!content) return editor.schema.topNodeType.createAndFill()
  try {
    const markdown = editor.markdown!
    const patched = shown === undefined ? null : patchDocument(editor, editor.state.doc, shown, content)
    if (patched && markdown.serialize(patched.toJSON()) === content) return patched
    const doc = editor.schema.nodeFromJSON(markdown.parse(content))
    doc.check()
    return lossy || markdown.serialize(doc.toJSON()) === content ? doc : null
  } catch {
    // A malformed or unsupported note is still editable as Markdown.
    return null
  }
}

// Keep the local selection mapped through the smallest changed range. A remote
// replacement must not trigger another save or become a local undo step.
function receive(editor: Editor, body: string, shown: string | undefined, lossy: boolean) {
  const next = readMarkdown(editor, body, shown, lossy)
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
  flushRef: RefObject<(() => void) | null>
  /** Open even when the visual editor would rewrite some of the note's formatting. */
  lossy?: boolean
  live?: LiveNote
  firstLineIsTitle?: boolean
  onChange: (body: string) => void
  onSave?: () => void
  onSource: (position?: SourcePosition) => void
}

export function VisualEditor({
  initial,
  flushRef,
  lossy = false,
  live,
  firstLineIsTitle,
  onChange,
  onSave,
  onSource,
}: Props) {
  const host = useRef<HTMLDivElement>(null)
  const start = useRef(initial)
  const [editor, setEditor] = useState<Editor | null>(null)
  const change = useEffectEvent(onChange)
  const save = useEffectEvent(() => onSave?.())
  const source = useEffectEvent(onSource)
  const titles = useNoteTitles()
  const titlesNow = useEffectEvent(() => titles)

  useLayoutEffect(() => {
    let frame = 0
    let writing = false
    // Set once a remote change can't be shown and the note goes to the Markdown editor.
    let stopped = false
    let dirty = false
    let incoming: ChangeDesc | undefined
    // Both the pending local edits and the first remote change start here.
    let shown = live?.text.toString() ?? start.current
    // The blank lines after the last block, kept as they are.
    let tail = splitTail(shown).tail
    const content = () => shown.slice(0, shown.length - tail.length)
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
          if (key === 'p') flush()
          if (key === 's') {
            flush()
            save()
            return true
          }
          if (!live || (key !== 'z' && key !== 'y')) return false
          flush()
          if (key === 'y' || event.shiftKey) live.undoManager.redo()
          else live.undoManager.undo()
          flush()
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
            if (!files && !sourceOnly(text)) return false
            event.preventDefault()
            flush()
            const { from, to } = view.state.selection
            source({
              at: offsetOf(from),
              to: from === to ? undefined : offsetOf(to),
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
            flush()
            const hit = view.posAtCoords({ left: event.clientX, top: event.clientY })
            source({ at: offsetOf(hit?.pos ?? view.state.selection.from), files })
            return true
          },
        },
      },
      onCreate({ editor }) {
        setEditor(editor)
      },
      onUpdate() {
        dirty = true
        schedule()
      },
    })

    setWikilinkTitles(instance, titlesNow())

    // One pass per frame, with the text settled before either cursor is mapped.
    function schedule() {
      if (frame) return
      frame = requestAnimationFrame(() => {
        frame = 0
        if (instance.isDestroyed) return
        flush()
        if (!live || !instance.isEditable) return
        const map = positionMap(instance, instance.state.doc, content())
        if (map && instance.isFocused) publishCursor(instance, live, map)
        showRemoteCursors(instance, live, map)
      })
    }
    function othersMoved(_changes: unknown, origin: unknown) {
      if (origin !== 'local') schedule()
    }
    function moved({ transaction }: { transaction: Transaction }) {
      if (!transaction.getMeta(remoteCursors)) schedule()
    }
    function received(event: YTextEvent) {
      if (writing || stopped) return
      const next = remoteChange(event, incoming?.newLength ?? shown.length)
      incoming = incoming ? incoming.composeDesc(next) : next
      schedule()
    }

    function write() {
      if (!dirty) return
      dirty = false
      const body = blocksOf(instance, instance.state.doc).join('\n\n') + tail
      if (live) {
        writing = true
        try {
          live.setText(body, shown, incoming)
        } finally {
          writing = false
        }
      } else {
        change(body)
      }
      shown = body
    }

    function flush() {
      write()
      if (!live || !incoming) return
      incoming = undefined
      const body = live.text.toString()
      if (body === shown) return
      if (receive(instance, body, content(), lossy)) {
        shown = body
        tail = splitTail(body).tail
      }
      else {
        stopped = true
        instance.setEditable(false, false)
        source()
      }
    }

    // Where a document position falls in the live text. After a fallback the
    // document lacks the remote change it could not show, so step over it.
    function offsetOf(pos: number) {
      const at = sourceOffset(instance, pos)
      if (!live) return at
      const { start, removed, inserted } = differingRange(shown, live.text.toString())
      return at <= start ? at : Math.max(at - removed, start) + inserted.length
    }

    // A background tab can stop receiving animation frames.
    function visibility() {
      if (document.hidden) flush()
    }

    const ready = receive(instance, shown, undefined, lossy)
    if (ready) {
      flushRef.current = write
      window.addEventListener('pagehide', flush, true)
      document.addEventListener('visibilitychange', visibility, true)
      live?.text.observe(received)
      live?.awareness.on('change', othersMoved)
      instance.on('selectionUpdate', moved)
      instance.on('focus', moved)
      instance.on('blur', flush)
      instance.commands.focus('end', { scrollIntoView: false })
      schedule()
    } else {
      instance.setEditable(false, false)
      source()
    }
    return () => {
      if (ready) {
        write()
        flushRef.current = null
        window.removeEventListener('pagehide', flush, true)
        document.removeEventListener('visibilitychange', visibility, true)
        live?.text.unobserve(received)
        live?.awareness.off('change', othersMoved)
        instance.off('blur', flush)
      }
      cancelAnimationFrame(frame)
      // The source editor publishes its own once it has the focus.
      if (live?.awareness.getLocalState()?.cursor) live.awareness.setLocalStateField('cursor', null)
      instance.destroy()
    }
  }, [flushRef, live, lossy])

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
