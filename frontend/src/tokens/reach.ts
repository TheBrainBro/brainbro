import { t } from '../i18n/i18n'
import type { Collection } from '../items/api'

/** How a connection's reach reads in a list: "only Work, Reading". */
export function reachSummary(collectionIds: string[], collections: Collection[]) {
  const names = collections
    .filter((collection) => collectionIds.includes(collection.id))
    .map((collection) => collection.name)
  return names.length ? t('tokens.reachOnly', { names: names.join(', ') }) : t('tokens.reachNothing')
}
