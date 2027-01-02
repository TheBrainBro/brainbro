import { ArrowUpCircle } from 'lucide-react'

import { useSession } from '../auth/session'
import { useT } from '../i18n/i18n'

/**
 * BrainBro's page in the Umbrel app store, on the dashboard of the device
 * this was opened from. From the public address (a tunnel, say), where the
 * dashboard isn't, the device's usual name on the local network.
 */
function umbrelStoreUrl(publicUrl?: string) {
  let host = window.location.hostname
  try {
    if (publicUrl && new URL(publicUrl).hostname === host) host = 'umbrel.local'
  } catch {
    // An unreadable public address: keep this one.
  }
  return `http://${host}/community-app-store/brainbro/brainbro-app`
}

/**
 * Admins only, in About and Settings, Server, General: a newer release, and
 * where to read about it. On Umbrel, also where to install it, in its app
 * store. `withCurrent` also says the version running, for where it doesn't
 * show already.
 */
export function UpdateAvailable({ withCurrent = false }: { withCurrent?: boolean }) {
  const t = useT()
  const { data: session } = useSession()
  const update = session?.update_available
  if (!update) return null

  return (
    <div
      role="note"
      className="flex items-start gap-2.5 rounded-lg border border-accent-200 bg-accent-50 p-3 text-sm text-accent-900 dark:border-accent-900/60 dark:bg-accent-950/30 dark:text-accent-200"
    >
      <ArrowUpCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <p className="font-medium">
          {withCurrent
            ? t('updates.availableHere', { version: update.version, current: session.version ?? '' })
            : t('updates.available', { version: update.version })}
        </p>
        <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1">
          {update.source === 'umbrel' && (
            <a
              href={umbrelStoreUrl(session.public_url)}
              target="_blank"
              rel="noreferrer"
              className="rounded-md bg-accent-600 px-2.5 py-1 font-medium text-white transition hover:bg-accent-500"
            >
              {t('updates.update')}
            </a>
          )}
          <a
            href={update.url}
            target="_blank"
            rel="noreferrer"
            className="font-medium underline decoration-accent-400/60 underline-offset-2 hover:decoration-current"
          >
            {t('updates.whatsNew')}
          </a>
        </div>
      </div>
    </div>
  )
}
