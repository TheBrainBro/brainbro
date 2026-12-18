import {
  AudioLines,
  File,
  Image as ImageIcon,
  Images,
  Library,
  Link2,
  NotebookText,
  RotateCcw,
  Trash2,
  type LucideIcon,
} from 'lucide-react'

import { currentLanguage, t, useT } from '../i18n/i18n'
import { KIND_LABEL } from '../items/label'
import { MODE_WIDTH } from '../items/viewMode'
import { timeAgo } from '../lib/time'
import { AppLogo } from '../tokens/AppLogo'
import {
  useDeleteForever,
  useEmptyTrash,
  useRestore,
  useTrash,
  type TrashEntry,
} from '../trash/api'
import { useFeedback } from '../ui/feedback'
import { EmptyState, ErrorState } from '../ui/states'
import { InboxTitle, InboxViews } from './InboxPage'

const ICONS: Record<TrashEntry['kind'], LucideIcon> = {
  note: NotebookText,
  link: Link2,
  image: ImageIcon,
  file: File,
  audio: AudioLines,
  album: Images,
  collection: Library,
}

/**
 * What was deleted, newest first, for 30 days: restore it, delete it for
 * good, or empty the trash.
 */
export function TrashPage() {
  useT()
  const trash = useTrash()
  const entries = trash.data?.results ?? []
  const empty = useEmptyTrash()
  const { toast, confirm } = useFeedback()

  async function emptyTrash() {
    const confirmed = await confirm({
      title: t('trash.emptyTitle', { count: entries.length }),
      message: t('itemList.cantUndo'),
      confirm: t('trash.empty'),
      danger: true,
    })
    if (!confirmed) return
    empty.mutate(undefined, {
      onSuccess: () => toast({ message: t('trash.emptied') }),
      onError: (error) => toast({ message: error.message, tone: 'error' }),
    })
  }

  return (
    <div className="keep-gutter px-4 pb-8">
      <div className="sticky top-0 z-10 -mx-4 bg-zinc-50/90 px-4 pt-8 pb-4 backdrop-blur dark:bg-zinc-950/90">
        <div className={`mx-auto ${MODE_WIDTH.cards}`}>
          <div className="mb-3 flex min-h-9 flex-wrap items-center gap-x-2 gap-y-3">
            <InboxTitle current="deleted" />
            <div className="ml-auto flex items-center gap-2">
              {entries.length > 0 && (
                <button
                  type="button"
                  className="button-danger-ghost px-3 py-1.5"
                  disabled={empty.isPending}
                  onClick={emptyTrash}
                >
                  <Trash2 className="size-4" aria-hidden="true" />
                  {t('trash.empty')}
                </button>
              )}
              <InboxViews />
            </div>
          </div>
          <p className="text-sm text-zinc-500 dark:text-zinc-400">{t('trash.hint')}</p>
        </div>
      </div>

      <div className={`mx-auto ${MODE_WIDTH.cards}`}>
        {trash.isError && <ErrorState error={trash.error} onRetry={() => trash.refetch()} />}
        {trash.isSuccess && entries.length === 0 && (
          <EmptyState icon={Trash2} title={t('trash.nothing')}>
            {t('trash.nothingHint')}
          </EmptyState>
        )}
        {entries.length > 0 && (
          <ul className="divide-y divide-zinc-200 rounded-xl border border-zinc-200 bg-white dark:divide-zinc-800 dark:border-zinc-800 dark:bg-zinc-900">
            {entries.map((entry) => (
              <TrashRow key={entry.id} entry={entry} />
            ))}
          </ul>
        )}
      </div>
    </div>
  )
}

function TrashRow({ entry }: { entry: TrashEntry }) {
  const restore = useRestore()
  const deleteForever = useDeleteForever()
  const { toast, confirm } = useFeedback()
  const Icon = ICONS[entry.kind]
  const name = entry.title || t('trash.untitled')
  const busy = restore.isPending || deleteForever.isPending
  const kind = entry.kind === 'collection' ? t('trash.collection') : KIND_LABEL[entry.kind]
  const format = new Intl.DateTimeFormat(currentLanguage(), { dateStyle: 'medium', timeStyle: 'short' })

  function putBack() {
    restore.mutate(entry.id, {
      onSuccess: () => toast({ message: t('trash.restored', { name }) }),
      onError: (error) => toast({ message: error.message, tone: 'error' }),
    })
  }

  async function remove() {
    const confirmed = await confirm({
      title: t('trash.deleteTitle', { name }),
      message: t('itemList.cantUndo'),
      confirm: t('trash.deleteForever'),
      danger: true,
    })
    if (!confirmed) return
    deleteForever.mutate(entry.id, {
      onSuccess: () => toast({ message: t('trash.deleted', { name }) }),
      onError: (error) => toast({ message: error.message, tone: 'error' }),
    })
  }

  return (
    <li className="flex items-center gap-3 px-4 py-3">
      <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-zinc-100 text-zinc-500 dark:bg-zinc-800">
        <Icon className="size-5" strokeWidth={1.75} aria-hidden="true" />
      </div>
      <div className="min-w-0 flex-1">
        <div className="truncate text-sm font-medium">{name}</div>
        <div className="flex flex-wrap items-center gap-x-1.5 text-xs text-zinc-500">
          <span>{kind}</span>
          {contents(entry) && <span>· {contents(entry)}</span>}
          <span>·</span>
          <time dateTime={entry.deleted_at} title={format.format(new Date(entry.deleted_at))}>
            {t('trash.deletedAgo', { when: timeAgo(entry.deleted_at) })}
          </time>
          {entry.deleted_by && (
            <span className="inline-flex items-center gap-1">
              {`${t('trash.by')} `}
              <AppLogo logo={entry.deleted_logo} className="size-3.5" />
              {entry.deleted_by}
            </span>
          )}
          <span>·</span>
          <time dateTime={entry.expires_at} title={format.format(new Date(entry.expires_at))}>
            {t('trash.goesAway', { when: timeAgo(entry.expires_at) })}
          </time>
        </div>
      </div>
      <button
        type="button"
        className="button-outline px-3 py-1.5"
        disabled={busy}
        onClick={putBack}
      >
        <RotateCcw className="size-4" aria-hidden="true" />
        <span className="hidden sm:inline">{t('trash.restore')}</span>
      </button>
      <button
        type="button"
        aria-label={t('trash.deleteForever')}
        className="button-icon group/tip relative text-zinc-500 hover:text-red-600"
        disabled={busy}
        onClick={remove}
      >
        <Trash2 className="size-4" aria-hidden="true" />
        <span role="tooltip" className="tooltip top-full mt-2">
          {t('trash.deleteForever')}
        </span>
      </button>
    </li>
  )
}

/** "3 images", "2 collections, 5 items": what else went with it. */
function contents(entry: TrashEntry) {
  if (entry.kind === 'album') return t('trash.images', { count: entry.item_count - 1 })
  if (entry.kind !== 'collection') return ''
  const parts = []
  if (entry.collection_count > 1) {
    parts.push(t('trash.collectionsInside', { count: entry.collection_count - 1 }))
  }
  if (entry.item_count) parts.push(t('trash.items', { count: entry.item_count }))
  return parts.join(', ')
}
