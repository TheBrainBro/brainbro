import { useQueryClient } from '@tanstack/react-query'
import { useState, type DragEvent } from 'react'

import { t } from '../i18n/i18n'
import { useFeedback } from '../ui/feedback'
import { collectionsKey, itemsKey, triageItems, type Collection } from './api'

/** What a drag of items carries: it tells them from files and other drags. */
const ITEMS_TYPE = 'application/x-brainbro-items'

/** Items dragged out of a collection: `ids` leave `from` when dropped on another. */
export type DraggedItems = { ids: string[]; from: string }

/** Marks a drag as these items, for the collections they can be dropped on. */
export function startItemsDrag(event: DragEvent, dragged: DraggedItems) {
  event.dataTransfer.setData(ITEMS_TYPE, JSON.stringify(dragged))
}

function carriesItems(event: DragEvent) {
  return Array.from(event.dataTransfer?.types ?? []).includes(ITEMS_TYPE)
}

function draggedItems(event: DragEvent): DraggedItems | null {
  try {
    const dragged = JSON.parse(event.dataTransfer.getData(ITEMS_TYPE)) as DraggedItems
    return Array.isArray(dragged.ids) && dragged.ids.length && dragged.from ? dragged : null
  } catch {
    return null
  }
}

/**
 * Moves `ids` from one collection to another: in first, then out, so if the
 * second call fails they are in both, never back in the inbox.
 */
async function moveItems(ids: string[], from: string, to: string) {
  await triageItems({ ids, action: 'organize', collections: [to] })
  await triageItems({ ids, action: 'unorganize', collections: [from] })
}

/**
 * `collection` as a place to drop items dragged out of another collection:
 * they move into it, with Undo. Spread `props` on the element; `over` is
 * whether items are held over it.
 */
export function useItemsDrop(collection: Collection) {
  const queryClient = useQueryClient()
  const { toast } = useFeedback()
  const [over, setOver] = useState(false)

  function refresh() {
    queryClient.invalidateQueries({ queryKey: itemsKey })
    queryClient.invalidateQueries({ queryKey: collectionsKey })
  }

  async function move(ids: string[], from: string, to: string) {
    try {
      await moveItems(ids, from, to)
      return true
    } catch (error) {
      toast({ message: (error as Error).message, tone: 'error' })
      return false
    } finally {
      refresh()
    }
  }

  const props = {
    onDragOver: (event: DragEvent) => {
      // Files from outside are captures; collections being sorted aren't items.
      if (!carriesItems(event)) return
      event.preventDefault()
      event.dataTransfer.dropEffect = 'move'
      setOver(true)
    },
    onDragLeave: (event: DragEvent) => {
      // Onto something inside it is still over it.
      if (event.currentTarget.contains(event.relatedTarget as Node | null)) return
      setOver(false)
    },
    onDrop: async (event: DragEvent) => {
      if (!carriesItems(event)) return
      event.preventDefault()
      setOver(false)
      const dragged = draggedItems(event)
      if (!dragged || dragged.from === collection.id) return
      const { ids, from } = dragged
      if (!(await move(ids, from, collection.id))) return
      toast({
        message: t('triage.movedInto', { count: ids.length, into: collection.name }),
        actions: [{ label: t('triage.undo'), onClick: () => move(ids, collection.id, from) }],
      })
    },
  }

  return { over, props }
}
