import { CircleAlert, FileSearch, LoaderCircle } from 'lucide-react'
import { useId } from 'react'

import { useT } from '../i18n/i18n'
import { type FileSearch as State, useFileSearch, useSwitchFileSearch } from './api'

/**
 * Admins only, in Settings, Server, General: turns search inside files on or
 * off, and says how far indexing has got. Without the extractor on the
 * server, the switch can't be turned on.
 */
export function FileSearchSetting() {
  const t = useT()
  const { data: state, isPending, error } = useFileSearch()

  if (isPending) {
    return <LoaderCircle className="size-5 animate-spin text-accent-500" aria-label={t('common.loading')} />
  }
  if (error) {
    return (
      <p role="alert" className="text-sm text-red-600 dark:text-red-400">
        {error.message}
      </p>
    )
  }
  return <FileSearchSwitch state={state} />
}

function FileSearchSwitch({ state }: { state: State }) {
  const t = useT()
  const toggle = useSwitchFileSearch()
  const hintId = useId()
  const on = state.available && state.enabled

  return (
    <div className="space-y-2">
      <label className="flex items-start gap-3 text-sm">
        <FileSearch className="mt-0.5 size-4 shrink-0 text-accent-500" aria-hidden="true" />
        <span className="min-w-0 flex-1">
          <span className="block font-medium">{t('fileSearch.label')}</span>
          <span id={hintId} className="block text-sm text-zinc-600 dark:text-zinc-300">
            {t('fileSearch.intro')}
          </span>
        </span>
        <input
          type="checkbox"
          role="switch"
          className="mt-0.5"
          checked={on}
          disabled={!state.available || toggle.isPending}
          aria-describedby={hintId}
          onChange={(event) => toggle.mutate(event.target.checked)}
        />
      </label>
      <div className="pl-7">
        {toggle.isError ? (
          <p role="alert" className="flex items-center gap-1.5 text-sm text-red-600 dark:text-red-400">
            <CircleAlert className="size-4 shrink-0" aria-hidden="true" />
            {toggle.error.message}
          </p>
        ) : (
          <p className="text-xs text-zinc-500">
            {status(t, state)}
          </p>
        )}
      </div>
    </div>
  )
}

function status(t: ReturnType<typeof useT>, state: State) {
  if (!state.available) return t('fileSearch.unavailable')
  if (!state.enabled) return t('fileSearch.off')
  if (state.total === 0) return t('fileSearch.nothingYet')
  return t('fileSearch.progress', { indexed: state.indexed, count: state.total })
}
