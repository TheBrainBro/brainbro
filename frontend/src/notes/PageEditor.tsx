import { useEffect, useEffectEvent, useRef, useState, type ComponentProps } from 'react'

import { useT } from '../i18n/i18n'
import type { EditorMode as Mode, EditorSwitch } from './editorSwitch'
import { NoteEditor, type SourcePosition } from './NoteEditor'
import { VisualEditor } from './VisualEditor'

const PREFERENCE = 'brainbro:note-editor'
type Surface = { mode: Mode; initial: string; position?: SourcePosition }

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
  const t = useT()
  const [{ mode, initial, position }, setSurface] = useState<Surface>(() => ({
    mode: preferredMode(),
    initial: props.initial ?? '',
  }))
  const [uploading, setUploading] = useState(false)
  const draft = useRef(initial)
  const flushRef = useRef<(() => void) | null>(null)
  const visual = mode === 'visual'

  function change(body: string) {
    draft.current = body
    // Let the user retry after editing out an unsupported construct.
    if (mode === 'protected') setSurface({ mode: 'markdown', initial: body })
    props.onChange?.(body)
  }

  function toggle() {
    flushRef.current?.()
    const next = visual ? 'markdown' : 'visual'
    setSurface({ mode: next, initial: draft.current })
    try {
      localStorage.setItem(PREFERENCE, next)
    } catch {
      // A blocked preference store doesn't prevent switching this note.
    }
  }

  const switcher = useEffectEvent(toggle)
  useEffect(() => {
    control?.attach({ mode, uploading }, mode === 'protected' || uploading ? null : switcher)
  }, [control, mode, uploading])
  useEffect(() => () => control?.attach(null, null), [control])

  return (
    <div className="relative">
      {mode === 'protected' && (
        <p role="status" className="mb-3 text-xs text-zinc-500">
          {t('editor.protected')}
        </p>
      )}
      {visual ? (
        <VisualEditor
          flushRef={flushRef}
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
