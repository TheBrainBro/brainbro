import { CodeXml, TextCursorInput } from 'lucide-react'
import { useRef, useState, type ComponentProps } from 'react'

import { useT } from '../i18n/i18n'
import { NoteEditor, type SourcePosition } from './NoteEditor'
import { VisualEditor } from './VisualEditor'

const PREFERENCE = 'brainbro:note-editor'
type Mode = 'visual' | 'markdown' | 'protected'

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
  const [mode, setMode] = useState(preferredMode)
  const [position, setPosition] = useState<SourcePosition>()
  const draft = useRef(props.initial ?? '')
  const visual = mode === 'visual'

  function change(body: string) {
    draft.current = body
    props.onChange?.(body)
  }

  function toggle() {
    const next = visual ? 'markdown' : 'visual'
    setPosition(undefined)
    setMode(next)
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
        <button type="button" className="button-ghost shrink-0" onClick={toggle}>
          {visual ? <CodeXml className="size-4" /> : <TextCursorInput className="size-4" />}
          {visual ? t('editor.source') : t('editor.visual')}
        </button>
      </div>
      {visual ? (
        <VisualEditor
          initial={draft.current}
          live={props.live}
          firstLineIsTitle={props.firstLineIsTitle}
          onChange={change}
          onSave={props.onSave}
          onSource={(target) => {
            setPosition(target)
            setMode('protected')
          }}
        />
      ) : (
        <NoteEditor {...props} initial={draft.current} onChange={change} position={position} />
      )}
    </div>
  )
}
