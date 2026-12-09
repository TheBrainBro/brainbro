import { t, useT } from '../i18n/i18n'
import { useCollections, type Collection } from '../items/api'
import { CollectionAvatar } from '../items/CollectionAvatar'
import { childrenOf } from '../items/collectionTree'

/** The user's collections in tree order, each with how deep it sits. */
function inTreeOrder(collections: Collection[]) {
  const rows: { collection: Collection; depth: number }[] = []
  const add = (parent: string | null, depth: number) => {
    for (const collection of childrenOf(collections, parent)) {
      rows.push({ collection, depth })
      add(collection.id, depth + 1)
    }
  }
  add(null, 0)
  return rows
}

/**
 * What a connection reaches: the whole account (`null`), or some
 * collections and the ones inside them. While "some" has none picked yet
 * the value is an empty list, which isn't valid to save.
 */
export function ReachChoices({
  value,
  onChange,
  disabled = false,
}: {
  value: string[] | null
  onChange: (collectionIds: string[] | null) => void
  disabled?: boolean
}) {
  useT()
  const { data } = useCollections()
  const collections = (data ?? []).filter((collection) => !collection.is_sample)
  const rows = inTreeOrder(collections)
  const chosen = new Set(value ?? [])
  const byId = new Map(collections.map((collection) => [collection.id, collection]))
  // Under a chosen collection, it is reached anyway.
  const inside = (collection: Collection) => {
    let parent = collection.parent
    while (parent) {
      if (chosen.has(parent)) return true
      parent = byId.get(parent)?.parent ?? null
    }
    return false
  }
  const deleted = (value ?? []).some((id) => !byId.has(id))

  function toggle(id: string) {
    onChange(chosen.has(id) ? [...chosen].filter((other) => other !== id) : [...chosen, id])
  }

  return (
    <fieldset className="space-y-2" disabled={disabled}>
      <legend className="sr-only">{t('tokens.reachLegend')}</legend>
      <label className="flex items-start gap-2 text-sm">
        <input
          type="radio"
          className="mt-0.5"
          checked={value === null}
          onChange={() => onChange(null)}
        />
        <span>
          <span className="block font-medium">{t('tokens.reachAll')}</span>
          <span className="block text-xs text-zinc-500">{t('tokens.reachAllHint')}</span>
        </span>
      </label>
      <label className="flex items-start gap-2 text-sm">
        <input
          type="radio"
          className="mt-0.5"
          checked={value !== null}
          onChange={() => onChange([])}
        />
        <span>
          <span className="block font-medium">{t('tokens.reachSome')}</span>
          <span className="block text-xs text-zinc-500">{t('tokens.reachSomeHint')}</span>
        </span>
      </label>
      {value !== null && (
        <div className="ml-6 space-y-1">
          {rows.length === 0 ? (
            <p className="text-sm text-zinc-500">{t('tokens.reachNone')}</p>
          ) : (
            <ul aria-label={t('tokens.collections')} className="max-h-56 overflow-auto">
              {rows.map(({ collection, depth }) => {
                const implied = inside(collection)
                return (
                  <li key={collection.id}>
                    <label
                      className="flex items-center gap-2 rounded-lg py-1 pr-2 text-sm"
                      style={{ paddingLeft: `${depth * 1.25 + 0.25}rem` }}
                      title={implied ? t('tokens.reachInside') : undefined}
                    >
                      <input
                        type="checkbox"
                        className="accent-accent-600"
                        checked={implied || chosen.has(collection.id)}
                        disabled={implied}
                        onChange={() => toggle(collection.id)}
                      />
                      <CollectionAvatar collection={collection} size="sm" />
                      <span className="truncate">{collection.name}</span>
                    </label>
                  </li>
                )
              })}
            </ul>
          )}
          {deleted && <p className="text-xs text-amber-700 dark:text-amber-400">{t('tokens.reachDeleted')}</p>}
          {value.length === 0 && rows.length > 0 && (
            <p className="text-xs text-zinc-500">{t('tokens.reachPick')}</p>
          )}
        </div>
      )}
    </fieldset>
  )
}
