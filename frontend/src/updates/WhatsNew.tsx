import { Sparkles, X } from 'lucide-react'

import { useSession } from '../auth/session'
import { useT } from '../i18n/i18n'
import { useMarkVersionSeen } from './updates'

/**
 * After an update, once per user: the version they have now, with a link to
 * what changed in it. Opening the link or closing it is the same "seen".
 */
export function WhatsNew() {
  const t = useT()
  const { data: session } = useSession()
  const markSeen = useMarkVersionSeen()
  const update = session?.updated_to
  if (!update) return null

  return (
    <div
      role="region"
      aria-label={t('updates.whatsNew')}
      className="welcome-rise fixed bottom-[max(1rem,env(safe-area-inset-bottom))] left-4 z-40 flex max-w-[calc(100vw-6rem)] items-center gap-2.5 rounded-full border border-zinc-200 bg-white p-1 pl-1 shadow-lg md:bottom-6 md:left-6 dark:border-zinc-700 dark:bg-zinc-900"
    >
      <span className="flex size-9 shrink-0 items-center justify-center rounded-full bg-accent-100 text-accent-700 dark:bg-accent-950 dark:text-accent-300">
        <Sparkles className="size-4" aria-hidden="true" />
      </span>
      <span className="min-w-0">
        <span className="block truncate text-sm font-medium">
          {t('updates.updatedTo', { version: update.version })}
        </span>
        <a
          href={update.url}
          target="_blank"
          rel="noreferrer"
          className="block text-xs text-accent-700 underline-offset-2 hover:underline dark:text-accent-300"
          onClick={() => markSeen.mutate()}
        >
          {t('updates.seeWhatsNew')}
        </a>
      </span>
      <button
        type="button"
        aria-label={t('common.close')}
        className="button-icon mr-0.5 size-7 shrink-0"
        onClick={() => markSeen.mutate()}
      >
        <X className="size-4" aria-hidden="true" />
      </button>
    </div>
  )
}
