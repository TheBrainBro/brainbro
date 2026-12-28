import { CodeXml, TextCursorInput } from 'lucide-react'
import { useRef, useState, type ComponentProps } from 'react'

import { useT } from '../i18n/i18n'
import { NoteEditor, type SourcePosition } from './NoteEditor'
import { VisualEditor } from './VisualEditor'

const PREFERENCE = 'brainbro:note-editor'
type Mode = 'visual' | 'markdown' | 'protected'
type Surface = { mode: Mode; initial: string; position?: SourcePosition }

function preferredMode(): Mode {
  try {
    return localStorage.getItem(PREFERENCE) === 'markdown' ? 'markdown' : 'visual'
  } catch {
    return 'visual'
  }
}

/** Both editors read the same Markdown. Only an explicit choice changes the next note. */
export function PageEditor(props: ComponentProps<typeof NoteEditor>) {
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

  return (
    <div className="relative">
      <div className="mb-3 flex min-h-8 items-center justify-end gap-2 text-xs text-zinc-500">
        {mode === 'protected' && <span role="status">{t('editor.protected')}</span>}
        <button
          type="button"
          className="button-ghost shrink-0"
          disabled={uploading || mode === 'protected'}
          onClick={toggle}
        >
          {visual ? <CodeXml className="size-4" /> : <TextCursorInput className="size-4" />}
          {visual ? t('editor.source') : t('editor.visual')}
        </button>
      </div>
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
