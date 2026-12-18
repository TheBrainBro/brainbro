import { Check, ListFilter } from 'lucide-react'

import { useT } from '../i18n/i18n'
import { Dropdown } from '../ui/Dropdown'
import { useItemApps, type ItemFilters } from './api'

export type OriginFilters = Pick<ItemFilters, 'origin' | 'app'>

/** As one value: "", "mine", "assistants" or "app:<name>". */
function encode({ origin, app }: OriginFilters) {
  return app ? `app:${app}` : (origin ?? '')
}

function decode(value: string): OriginFilters {
  if (value.startsWith('app:')) return { app: value.slice(4) }
  if (value === 'mine' || value === 'assistants') return { origin: value }
  return {}
}

/**
 * Picks whose items show: everyone's, only mine, any assistant's or one app's.
 * An icon while it shows everything; the choice's name once it filters.
 */
export function OriginFilter({
  value,
  onChange,
}: {
  value: OriginFilters
  onChange: (value: OriginFilters) => void
}) {
  const t = useT()
  const apps = useItemApps()
  const names = apps.data ?? []
  // Nothing an app made yet: nothing to filter by.
  if (names.length === 0 && !value.origin && !value.app) return null

  const options = [
    { value: '', label: t('items.everyone') },
    { value: 'mine', label: t('items.onlyMine') },
    { value: 'assistants', label: t('items.assistants') },
    ...names.map((name) => ({ value: `app:${name}`, label: name })),
  ]
  const selected = encode(value)
  const current = options.find((option) => option.value === selected)
  const active = selected !== ''

  return (
    <Dropdown
      label={t('items.madeBy')}
      className="max-h-80 w-48 overflow-y-auto"
      trigger={(props) => (
        <button
          type="button"
          aria-label={t('items.madeBy')}
          className={`group/tip relative flex h-9 max-w-32 shrink-0 items-center gap-1.5 rounded-lg px-2.5 text-sm font-medium transition ${
            active
              ? 'bg-accent-50 text-accent-700 hover:bg-accent-100 dark:bg-accent-500/15 dark:text-accent-300 dark:hover:bg-accent-500/25'
              : 'text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900 dark:hover:bg-zinc-900 dark:hover:text-zinc-100'
          }`}
          {...props}
        >
          <ListFilter className="size-4 shrink-0" aria-hidden="true" />
          {active && <span className="truncate">{current?.label}</span>}
          <span className="tooltip top-full mt-2 group-aria-expanded/tip:hidden">
            {t('items.madeBy')}
          </span>
        </button>
      )}
    >
      {(close) =>
        options.map((option) => (
          <button
            key={option.value}
            type="button"
            role="menuitemradio"
            aria-checked={option.value === selected}
            className="menu-item"
            onClick={() => {
              close()
              onChange(decode(option.value))
            }}
          >
            <span className="min-w-0 flex-1 truncate">{option.label}</span>
            {option.value === selected && (
              <Check className="size-4 shrink-0 text-accent-600" aria-hidden="true" />
            )}
          </button>
        ))
      }
    </Dropdown>
  )
}
