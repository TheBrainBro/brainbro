import { ArrowUpCircle } from 'lucide-react'

import { useSession } from '../auth/session'
import { useT } from '../i18n/i18n'

/**
 * Admins only, in About and Settings, Server, General: a newer release, and
 * where to read about it. `withCurrent` also says the version running, for
 * where it doesn't show already.
 */
export function UpdateAvailable({ withCurrent = false }: { withCurrent?: boolean }) {
  const t = useT()
  const { data: session } = useSession()
  const update = session?.update_available
  if (!update) return null

  return (
    <div
      role="note"
      className="flex items-start gap-2 rounded-lg border border-accent-200 bg-accent-50 p-3 text-sm text-accent-900 dark:border-accent-900/60 dark:bg-accent-950/30 dark:text-accent-200"
    >
      <ArrowUpCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <p className="mr-auto">
        {withCurrent
          ? t('updates.availableHere', { version: update.version, current: session.version ?? '' })
          : t('updates.available', { version: update.version })}
      </p>
      <a
        href={update.url}
        target="_blank"
        rel="noreferrer"
        className="shrink-0 rounded-md px-2 py-0.5 font-medium underline-offset-2 hover:underline"
      >
        {t('updates.whatsNew')}
      </a>
    </div>
  )
}
