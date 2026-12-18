import { ChevronRight } from 'lucide-react'
import { useNavigate } from 'react-router'

import { useT } from '../i18n/i18n'
import { useRelated, type RelatedItem } from '../items/api'
import { ItemThumb } from '../items/ItemThumb'
import { itemLabel } from '../items/label'
import { useViewer } from '../viewer/context'

// Markdown at the start of a line (headings, quotes, lists, tasks), left out of passages.
const LINE_MARKERS = /^[ \t]*(?:[#>]+|[-*+]|\d+\.)[ \t]+(?:\[[ xX]\][ \t]+)?/gm

/**
 * Items close in meaning to the open note, each with the passage that makes
 * it related, so what was saved before turns up without a search. Hidden
 * when there are none.
 */
export function RelatedItems({ noteId }: { noteId: string }) {
  const t = useT()
  const navigate = useNavigate()
  const viewer = useViewer()
  const related = useRelated(noteId)
  const results = related.data ?? []
  if (!results.length) return null

  function open(index: number) {
    const { item } = results[index]
    if (item.kind === 'note') navigate(`/notes/${item.id}`)
    else viewer.open(results.map((result) => result.item), index)
  }

  return (
    <details open className="group mt-10 border-t border-zinc-200 pt-4 dark:border-zinc-800">
      <summary className="flex cursor-pointer list-none items-center gap-1.5 text-sm font-medium text-zinc-500 select-none hover:text-zinc-700 dark:hover:text-zinc-300 [&::-webkit-details-marker]:hidden">
        <ChevronRight className="size-4 transition-transform group-open:rotate-90" aria-hidden="true" />
        {t('note.related')}
      </summary>
      <ul className="mt-2 space-y-1">
        {results.map((result, index) => (
          <li key={result.item.id}>
            <Row result={result} onOpen={() => open(index)} />
          </li>
        ))}
      </ul>
    </details>
  )
}

function Row({ result, onOpen }: { result: RelatedItem; onOpen: () => void }) {
  const t = useT()
  const { item } = result
  return (
    <button
      type="button"
      onClick={onOpen}
      className="flex w-full items-start gap-3 rounded-lg px-2 py-2 text-left hover:bg-zinc-100 dark:hover:bg-zinc-900"
    >
      <ItemThumb item={item} className="size-9" />
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-2">
          <span className="truncate text-sm font-medium">{itemLabel(item)}</span>
          {item.status === 'archived' && (
            <span className="shrink-0 rounded bg-zinc-200 px-1.5 text-[11px] font-medium text-zinc-600 dark:bg-zinc-700 dark:text-zinc-300">
              {t('search.archived')}
            </span>
          )}
        </span>
        <span className="line-clamp-2 text-xs text-zinc-500">
          {result.passage.replace(LINE_MARKERS, '')}
        </span>
      </span>
    </button>
  )
}
