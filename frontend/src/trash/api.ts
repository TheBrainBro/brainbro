import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'

import { t } from '../i18n/i18n'
import { collectionsKey, itemsKey, type ItemKind, type ItemSource } from '../items/api'
import { api } from '../lib/api'
import type { ToastAction } from '../ui/feedback'
import { useFeedback } from '../ui/feedback'

/**
 * Something deleted (backend apps.items.trash): an item, an album with its
 * images, or a collection with the collections inside it and the items only
 * in them. It is deleted for good at `expires_at`.
 */
export type TrashEntry = {
  id: string
  kind: ItemKind | 'collection'
  title: string
  deleted_at: string
  expires_at: string
  /** The app that deleted it; empty for the user. */
  deleted_by: string
  deleted_via: ItemSource
  deleted_logo: string
  item_count: number
  collection_count: number
}

type Page<T> = { count: number; results: T[] }

export const trashKey = ['trash']

export function useTrash() {
  return useQuery({
    queryKey: trashKey,
    queryFn: () => api<Page<TrashEntry>>('/trash/?limit=500'),
  })
}

/** What restoring or deleting from the trash changes on screen. */
function refresh(queryClient: QueryClient) {
  queryClient.invalidateQueries({ queryKey: trashKey })
  queryClient.invalidateQueries({ queryKey: itemsKey })
  queryClient.invalidateQueries({ queryKey: collectionsKey })
}

export function restoreFromTrash(id: string) {
  return api<{ items: string[] }>(`/trash/${id}/restore/`, { method: 'POST' })
}

export function useRestore() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: restoreFromTrash,
    onSuccess: () => refresh(queryClient),
  })
}

export function useDeleteForever() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api<void>(`/trash/${id}/`, { method: 'DELETE' }),
    onSuccess: () => refresh(queryClient),
  })
}

export function useEmptyTrash() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => api<{ deleted: number }>('/trash/empty/', { method: 'POST' }),
    onSuccess: () => refresh(queryClient),
  })
}

/**
 * The toast's Undo after a delete: restores `entries` from the trash. It
 * doesn't depend on the component that showed it, which may be gone by then.
 */
export function useUndoDelete() {
  const queryClient = useQueryClient()
  const { toast } = useFeedback()
  return (entries: string[] | undefined): ToastAction[] | undefined => {
    if (!entries?.length) return undefined
    return [
      {
        label: t('triage.undo'),
        onClick: async () => {
          try {
            for (const id of entries) await restoreFromTrash(id)
          } catch (error) {
            toast({ message: (error as Error).message, tone: 'error' })
          }
          refresh(queryClient)
        },
      },
    ]
  }
}
