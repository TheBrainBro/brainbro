import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api } from '../lib/api'

/**
 * Search inside files on this server: whether it runs the extractor, the
 * admin's switch, and how many readable uploads are done out of all of them.
 */
export type FileSearch = { available: boolean; enabled: boolean; indexed: number; total: number }

const fileSearchKey = ['server-file-search'] as const

/** Polled while files are waiting, so the count moves as they get indexed. */
export function useFileSearch() {
  return useQuery({
    queryKey: fileSearchKey,
    queryFn: () => api<FileSearch>('/server/file-search/'),
    refetchInterval: (query) => {
      const state = query.state.data
      return state?.available && state.enabled && state.indexed < state.total ? 15_000 : false
    },
  })
}

export function useSwitchFileSearch() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (enabled: boolean) =>
      api<FileSearch>('/server/file-search/', { method: 'PUT', body: JSON.stringify({ enabled }) }),
    onSuccess: (state) => queryClient.setQueryData(fileSearchKey, state),
  })
}
