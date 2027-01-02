import { defaultKeymap, history, historyKeymap } from '@codemirror/commands'
import { markdown, markdownKeymap, markdownLanguage } from '@codemirror/lang-markdown'
import { HighlightStyle, syntaxHighlighting } from '@codemirror/language'
import { Compartment, EditorState } from '@codemirror/state'
import { dropCursor, EditorView, keymap, placeholder } from '@codemirror/view'
import { tags } from '@lezer/highlight'
import { useEffect, useEffectEvent, useRef } from 'react'
import { yCollab, yUndoManagerKeymap } from 'y-codemirror.next'

import { t } from '../i18n/i18n'
import type { NoteImages, NoteLinks } from '../items/api'
import { codeLanguage } from '../lib/codeGrammars'
import { hasPendingUploads, imageUploads, insertImages } from './imageUploads'
import { setNoteLinks } from './linkWidgets'
import type { LiveNote } from './live'
import { livePreview, setNoteImages } from './livePreview'
import { firstLineTitle } from './titleLine'
import { setNoteTitles, wikilinks } from './wikilinkEditor'
import { useNoteTitles } from './wikilinks'

// The text is the note. Live preview renders it around the cursor; this
// styles what stays visible: headings large, emphasis emphasized, markers
// faded where they show.
const highlight = HighlightStyle.define([
  { tag: tags.heading1, fontSize: '1.6em', fontWeight: '700' },
  { tag: tags.heading2, fontSize: '1.35em', fontWeight: '700' },
  { tag: tags.heading3, fontSize: '1.15em', fontWeight: '600' },
  { tag: [tags.heading4, tags.heading5, tags.heading6], fontWeight: '600' },
  { tag: tags.strong, fontWeight: '700' },
  { tag: tags.emphasis, fontStyle: 'italic' },
  { tag: tags.strikethrough, textDecoration: 'line-through' },
  { tag: [tags.link, tags.url], class: 'cm-md-link' },
  { tag: tags.monospace, class: 'cm-md-code' },
  { tag: tags.quote, class: 'cm-md-quote' },
  { tag: [tags.processingInstruction, tags.meta, tags.contentSeparator], class: 'cm-md-mark' },
  // Code blocks: each language's grammar loads the first time a note uses it.
  { tag: [tags.keyword, tags.controlKeyword, tags.modifier], color: 'var(--code-keyword)' },
  { tag: [tags.string, tags.regexp, tags.special(tags.string)], color: 'var(--code-string)' },
  // `character` derives from `string`, but in notes it's `:emoji:` shortcodes.
  { tag: tags.character, color: 'var(--md-muted)' },
  { tag: [tags.number, tags.bool, tags.null, tags.atom], color: 'var(--code-number)' },
  { tag: [tags.comment, tags.lineComment, tags.blockComment], color: 'var(--code-comment)' },
  {
    tag: [tags.function(tags.variableName), tags.function(tags.propertyName)],
    color: 'var(--code-function)',
  },
  { tag: [tags.typeName, tags.className, tags.tagName], color: 'var(--code-type)' },
])

const theme = EditorView.theme({
  '&': { fontSize: 'var(--note-editor-font-size, 1rem)', backgroundColor: 'transparent' },
  '&.cm-focused': { outline: 'none' },
  '.cm-scroller': { fontFamily: 'var(--font-sans)', lineHeight: '1.65' },
  // Set --note-editor-min-height (and --note-editor-font-size) on a parent
  // for a smaller editor, as in a card.
  '.cm-content': {
    minHeight: 'var(--note-editor-min-height, 60vh)',
    padding: '0.5rem 0',
    caretColor: 'currentColor',
  },
  '.cm-line': { padding: '0' },
  '.cm-line.cm-note-title': {
    fontSize: '1.5rem',
    fontWeight: '600',
    lineHeight: '1.35',
    paddingBottom: '0.5rem',
  },
  // One size for the whole title, whether or not it's written as a heading.
  '.cm-note-title span': { fontSize: 'inherit', fontWeight: 'inherit' },
  '.cm-cursor, .cm-dropCursor': { borderLeftColor: 'currentColor' },
  // Others' cursors: their name shows on hover, in their color.
  '.cm-ySelectionInfo': { fontFamily: 'var(--font-sans)', fontSize: '0.7rem', borderRadius: '0.25rem' },
})

// A handoff from the visual editor when the note needs a Markdown-only feature.
export type SourcePosition = { at: number; to?: number; files?: File[]; text?: string }

const titling = new Compartment()

function titlingOf(firstLineIsTitle: boolean) {
  return firstLineIsTitle
    ? [firstLineTitle, placeholder(t('note.titlePlaceholder'))]
    : placeholder(t('editor.placeholder'))
}

/**
 * CodeMirror over the raw Markdown: the document is the stored text, so what
 * comes in is exactly what goes out, and it reads rendered except where the
 * cursor is (live preview). `initial` is read once; remount (key)
 * to load other text. With `live`, the text is the live note's instead,
 * edited together with its other sessions, whose cursors show. Images show
 * the note's stored copies (`images`); pasted or dropped ones are uploaded
 * with `uploadImage` and linked. `[[Title]]` links resolve against the
 * user's notes, Mod-click opens them, and typing `[[` suggests titles. With
 * `firstLineIsTitle`, for a note with no saved title, its first line reads as one.
 */
export function NoteEditor({
  initial = '',
  position,
  live,
  onChange,
  onSave,
  autoFocus = false,
  firstLineIsTitle = false,
  images,
  links,
  uploadImage,
  onUploadError,
  onUploadingChange,
}: {
  initial?: string
  position?: SourcePosition
  live?: LiveNote
  onChange?: (body: string) => void
  /** Mod-S: save now instead of waiting for the debounce. */
  onSave?: () => void
  autoFocus?: boolean
  firstLineIsTitle?: boolean
  images?: NoteImages | null
  /** The previews of its card and embed links, by URL. */
  links?: NoteLinks | null
  uploadImage?: (file: File) => Promise<{ src: string }>
  onUploadError?: (message: string) => void
  onUploadingChange?: (pending: boolean) => void
}) {
  const host = useRef<HTMLDivElement>(null)
  const view = useRef<EditorView>(null)
  // Only the starting text and focus: the editor owns the document from here.
  const titles = useNoteTitles()
  const startup = useRef({
    initial,
    position,
    live,
    autoFocus,
    firstLineIsTitle,
    images,
    links,
    uploads: Boolean(uploadImage),
    titles: titles?.titles ?? null,
  })
  const changed = useEffectEvent((body: string) => onChange?.(body))
  const save = useEffectEvent(() => onSave?.())
  const upload = useEffectEvent((file: File) => uploadImage!(file))
  const uploadingChanged = useEffectEvent((pending: boolean) => onUploadingChange?.(pending))
  const uploadFailed = useEffectEvent((message: string) => onUploadError?.(message))
  const openNote = useEffectEvent((id: string) => titles?.open(id))

  useEffect(() => {
    const { live } = startup.current
    const editor = new EditorView({
      parent: host.current!,
      state: EditorState.create({
        doc: live ? live.text.toString() : startup.current.initial,
        extensions: [
          live
            ? yCollab(live.text, live.awareness, { undoManager: live.undoManager })
            : history(),
          markdown({ base: markdownLanguage, codeLanguages: codeLanguage }),
          syntaxHighlighting(highlight),
          livePreview(startup.current.images ?? {}, startup.current.links ?? {}),
          wikilinks(openNote, startup.current.titles),
          startup.current.uploads
            ? [imageUploads({ upload, onError: uploadFailed }), dropCursor()]
            : [],
          theme,
          EditorView.lineWrapping,
          // lang="": what people write isn't in the UI language, so the
          // browser spellchecks with the user's own dictionary (Firefox
          // otherwise picks it from <html lang>).
          EditorView.contentAttributes.of({
            'aria-label': t('editor.label'),
            spellcheck: 'true',
            lang: '',
          }),
          titling.of(titlingOf(startup.current.firstLineIsTitle)),
          keymap.of([
            { key: 'Mod-s', preventDefault: true, run: () => (save(), true) },
            ...markdownKeymap,
            ...(live ? yUndoManagerKeymap : historyKeymap),
            ...defaultKeymap,
          ]),
          EditorView.updateListener.of((update) => {
            if (update.docChanged) changed(update.state.doc.toString())
            const pending = hasPendingUploads(update.state)
            if (pending !== hasPendingUploads(update.startState)) uploadingChanged(pending)
          }),
        ],
      }),
    })
    view.current = editor
    if (startup.current.autoFocus) {
      editor.focus()
      const target = startup.current.position
      const anchor = Math.min(target?.at ?? editor.state.doc.length, editor.state.doc.length)
      editor.dispatch({ selection: { anchor }, scrollIntoView: Boolean(target) })
      if (target) {
        // Strict Mode can dispose the first view immediately. Only paste once.
        queueMicrotask(() => {
          if (view.current !== editor) return
          const { files, text = '', to = anchor } = target
          editor.dispatch({
            changes: { from: anchor, to: Math.min(to, editor.state.doc.length), insert: text },
            selection: { anchor: anchor + text.length },
            userEvent: 'input.type',
          })
          if (files) insertImages(editor, files, anchor, { upload, onError: uploadFailed })
        })
      }
    }
    return () => {
      view.current = null
      editor.destroy()
    }
  }, [])

  // A title can be saved or cleared while the note is open.
  useEffect(() => {
    view.current?.dispatch({ effects: titling.reconfigure(titlingOf(firstLineIsTitle)) })
  }, [firstLineIsTitle])

  // Copies made since (fetched, or pasted ones re-encoded) replace the placeholders.
  useEffect(() => {
    view.current?.dispatch({ effects: setNoteImages.of(images ?? {}) })
  }, [images])

  useEffect(() => {
    view.current?.dispatch({ effects: setNoteLinks.of(links ?? {}) })
  }, [links])

  const titleList = titles?.titles
  useEffect(() => {
    if (titleList) view.current?.dispatch({ effects: setNoteTitles.of(titleList) })
  }, [titleList])

  return <div ref={host} className="note-editor" />
}
