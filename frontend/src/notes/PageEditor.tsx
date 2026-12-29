import { useEffect, useEffectEvent, useRef, useState, type ComponentProps } from 'react'

import type { EditorMode as Mode, EditorSwitch } from './editorSwitch'
import { NoteEditor, type SourcePosition } from './NoteEditor'
import { VisualEditor } from './VisualEditor'
import { sourceOnly } from './visualMarkdown'

const PREFERENCE = 'brainbro:note-editor'
// `lossy`: in the visual editor although it rewrites some formatting, as the user chose.
type Surface = { mode: Mode; initial: string; position?: SourcePosition; lossy?: boolean }

function preferredMode(): Mode {
  try {
    return localStorage.getItem(PREFERENCE) === 'markdown' ? 'markdown' : 'visual'
  } catch {
    return 'visual'
  }
}

/** Both editors read the same Markdown. Only an explicit choice changes the next note. */
export function PageEditor({
  control,
  ...props
}: ComponentProps<typeof NoteEditor> & { control?: EditorSwitch }) {
  const [{ mode, initial, position, lossy }, setSurface] = useState<Surface>(() => ({
    mode: preferredMode(),
    initial: props.initial ?? '',
  }))
  const [uploading, setUploading] = useState(false)
  const [hasSourceOnly, setHasSourceOnly] = useState(() =>
    sourceOnly(props.live?.text.toString() ?? props.initial ?? ''),
  )
  const draft = useRef(initial)
  const flushRef = useRef<(() => void) | null>(null)
  const visual = mode === 'visual'

  // A live note changes without onChange: the visual editor writes to it, and so do others.
  const live = props.live
  useEffect(() => {
    if (!live) return
    const update = () => setHasSourceOnly(sourceOnly(live.text.toString()))
    update()
    live.text.observe(update)
    return () => live.text.unobserve(update)
  }, [live])

  function change(body: string) {
    draft.current = body
    setHasSourceOnly(sourceOnly(body))
    props.onChange?.(body)
  }

  function toggle() {
    flushRef.current?.()
    const next = visual ? 'markdown' : 'visual'
    // From a note kept in Markdown, the user asked for the visual editor anyway.
    setSurface({ mode: next, initial: draft.current, lossy: mode === 'protected' })
    try {
      localStorage.setItem(PREFERENCE, next)
    } catch {
      // A blocked preference store doesn't prevent switching this note.
    }
  }

  const switcher = useEffectEvent(toggle)
  // What the page's menu can offer. Images, attachments, tables or HTML keep the note in Markdown.
  const locked = mode === 'protected' && hasSourceOnly
  useEffect(() => {
    control?.attach({ mode, uploading, sourceOnly: locked }, locked || uploading ? null : switcher)
  }, [control, mode, uploading, locked])
  useEffect(() => () => control?.attach(null, null), [control])

  return (
    <div className="relative">
      {visual ? (
        <VisualEditor
          flushRef={flushRef}
          lossy={lossy}
          initial={initial}
          live={props.live}
          firstLineIsTitle={props.firstLineIsTitle}
          onChange={change}
          onSave={props.onSave}
          onSource={(target) =>
            setSurface({
              mode: target?.files ? 'markdown' : 'protected',
              initial: draft.current,
              position: target,
            })
          }
        />
      ) : (
        <NoteEditor
          {...props}
          initial={initial}
          onChange={change}
          position={position}
          onUploadingChange={(pending) => {
            setUploading(pending)
            props.onUploadingChange?.(pending)
          }}
        />
      )}
    </div>
  )
}
