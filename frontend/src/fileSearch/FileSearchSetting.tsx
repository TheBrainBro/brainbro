import { CircleAlert, FileSearch, LoaderCircle } from 'lucide-react'
import { useId } from 'react'

import { useT } from '../i18n/i18n'
import { type FileSearch as State, useFileSearch, useSwitchFileSearch } from './api'

/**
 * Admins only, in Settings, Server, General: turns search inside files on or
 * off, and says how many files are ready. Where the server can't read files,
 * the switch stays off.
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
  const labelId = useId()
  const hintId = useId()
  const on = state.available && state.enabled

  return (
    <div className="flex items-start gap-3 text-sm">
      <FileSearch className="mt-0.5 size-4 shrink-0 text-accent-500" aria-hidden="true" />
      <div className="min-w-0 flex-1 space-y-1">
        <p id={labelId} className="font-medium">
          {t('fileSearch.label')}
        </p>
        <p id={hintId} className="text-zinc-600 dark:text-zinc-300">
          {t('fileSearch.intro')}
        </p>
        {!state.available ? (
          <p className="text-xs text-zinc-500">{t('fileSearch.unavailable')}</p>
        ) : toggle.isError ? (
          <p role="alert" className="flex items-center gap-1.5 text-red-600 dark:text-red-400">
            <CircleAlert className="size-4 shrink-0" aria-hidden="true" />
            {toggle.error.message}
          </p>
        ) : (
          on && <Progress state={state} />
        )}
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={on}
        aria-labelledby={labelId}
        aria-describedby={hintId}
        disabled={!state.available || toggle.isPending}
        onClick={() => toggle.mutate(!on)}
        className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent-500 disabled:cursor-not-allowed disabled:opacity-50 ${
          on ? 'bg-accent-500' : 'bg-zinc-300 dark:bg-zinc-700'
        }`}
      >
        <span
          aria-hidden="true"
          className={`inline-block size-5 rounded-full bg-white shadow transition-transform ${
            on ? 'translate-x-5.5' : 'translate-x-0.5'
          }`}
        />
      </button>
    </div>
  )
}

/** While files wait, a bar; once they're all done, a line that says so. */
function Progress({ state }: { state: State }) {
  const t = useT()
  if (state.total === 0) return null
  if (state.indexed >= state.total) return <p className="text-xs text-zinc-500">{t('fileSearch.done')}</p>
  const percent = Math.round((state.indexed / state.total) * 100)
  return (
    <div className="space-y-1.5 pt-1">
      <div
        role="progressbar"
        aria-label={t('fileSearch.preparing')}
        aria-valuemin={0}
        aria-valuemax={state.total}
        aria-valuenow={state.indexed}
        aria-valuetext={t('fileSearch.preparedCount', { indexed: state.indexed, count: state.total })}
        className="h-1.5 w-full overflow-hidden rounded-full bg-zinc-200 dark:bg-zinc-800"
      >
        <div className="h-full rounded-full bg-accent-500 transition-[width]" style={{ width: `${percent}%` }} />
      </div>
      <p className="text-xs text-zinc-500">{t('fileSearch.busy')}</p>
    </div>
  )
}
