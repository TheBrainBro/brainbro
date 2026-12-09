import { useEffect, useRef } from 'react'

import { t, useT } from '../i18n/i18n'
import { useCollections, type Collection } from './api'
import { withDescendants } from './collectionTree'

/**
 * Confirms deleting `collection`, and says what goes to the trash with it:
 * the collections inside it and the items only in them.
 */
export function DeleteCollectionDialog({
  collection,
  deleting,
  onDelete,
  onClose,
}: {
  collection: Collection
  deleting: boolean
  onDelete: () => void
  onClose: () => void
}) {
  useT()
  const all = useCollections().data ?? []
  const inside = withDescendants(all, collection.id).size - 1
  const confirmButton = useRef<HTMLButtonElement>(null)
  useEffect(() => confirmButton.current?.focus(), [])

  return (
    <div
      className="backdrop flex items-start justify-center p-4 pt-[15vh]"
      onMouseDown={(event) => event.target === event.currentTarget && onClose()}
    >
      <form
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="delete-collection-title"
        aria-describedby="delete-collection-what"
        className="popover w-full max-w-sm p-5"
        onKeyDown={(event) => {
          event.stopPropagation()
          if (event.key === 'Escape') onClose()
        }}
        onSubmit={(event) => {
          event.preventDefault()
          onDelete()
        }}
      >
        <h2 id="delete-collection-title" className="font-semibold">
          {t('deleteCollection.title', { name: collection.name })}
        </h2>
        <div id="delete-collection-what" className="mt-2 space-y-2 text-sm text-zinc-500 dark:text-zinc-400">
          <p>
            {inside > 0
              ? t('deleteCollection.toTrashWithInside', { count: inside })
              : t('deleteCollection.toTrash')}
          </p>
          <p>{t('deleteCollection.elsewhere')}</p>
        </div>
        <div className="mt-5 flex justify-end gap-2">
          <button type="button" className="button-secondary" onClick={onClose}>
            {t('common.cancel')}
          </button>
          <button ref={confirmButton} type="submit" className="button-danger" disabled={deleting}>
            {t('deleteCollection.confirm')}
          </button>
        </div>
      </form>
    </div>
  )
}
