import { ArrowUpCircle } from 'lucide-react'

import { useSession } from '../auth/session'
import { useT } from '../i18n/i18n'
import { REPOSITORY } from './updates'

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

/** How to update a server installed with Docker Compose or Portainer. */
const UPGRADING = `${REPOSITORY}/blob/main/docs/deployment.md#upgrading`

/**
 * Admins only, in About and Settings, Server, General: a newer release,
 * where to update to it (the app store on Umbrel, the upgrade steps
 * elsewhere) and what changed in it. `withCurrent` also says the version
 * running, for where it doesn't show already; `centered` lays it out for
 * About, where everything else is centered.
 */
export function UpdateAvailable({
  withCurrent = false,
  centered = false,
}: {
  withCurrent?: boolean
  centered?: boolean
}) {
  const t = useT()
  const { data: session } = useSession()
  const update = session?.update_available
  if (!update) return null

  const text = withCurrent
    ? t('updates.availableHere', { version: update.version, current: session.version ?? '' })
    : t('updates.available', { version: update.version })
  const umbrel = update.source === 'umbrel'
  const primary = (className: string) => (
    <a
      href={umbrel ? umbrelStoreUrl(session.public_url) : UPGRADING}
      target="_blank"
      rel="noreferrer"
      className={className}
    >
      {umbrel ? t('updates.update') : t('updates.howToUpdate')}
    </a>
  )
  const box =
    'rounded-lg border border-accent-200 bg-accent-50 text-sm text-accent-900 dark:border-accent-900/60 dark:bg-accent-950/30 dark:text-accent-200'

  if (centered) {
    return (
      <div role="note" className={`${box} p-4 text-center`}>
        <p className="flex items-center justify-center gap-2 font-medium">
          <ArrowUpCircle className="size-4 shrink-0" aria-hidden="true" />
          {text}
        </p>
        <div className="mt-3 grid grid-cols-2 gap-2">
          {primary('button-primary inline-flex items-center justify-center')}
          <a href={update.url} target="_blank" rel="noreferrer" className="button-outline">
            {t('updates.whatsNew')}
          </a>
        </div>
      </div>
    )
  }

  return (
    <div role="note" className={`${box} flex items-start gap-2.5 p-3`}>
      <ArrowUpCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <p className="font-medium">{text}</p>
        <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1">
          {primary(
            'rounded-md bg-accent-600 px-2.5 py-1 font-medium text-white transition hover:bg-accent-500',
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
