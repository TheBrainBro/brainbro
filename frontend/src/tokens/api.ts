import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api } from '../lib/api'

/** What a connected assistant may do. */
export type Permission = 'read' | 'capture' | 'edit' | 'publish' | 'delete'

/** Publishing makes notes public, so it is only ever turned on by hand. */
export const DEFAULT_PERMISSIONS: Permission[] = ['read', 'capture', 'edit']

export type ApiToken = {
  id: string
  name: string
  /** The start of the token, to tell them apart. */
  prefix: string
  /** An app connected by signing in (OAuth), not a token made here. */
  connected_app: boolean
  permissions: Permission[]
  /** What it reaches: null is the whole account; otherwise these collections and the ones inside. */
  collection_ids: string[] | null
  created_at: string
  last_used_at: string | null
}

/** A token just made: the only time `token` itself comes back. */
export type NewApiToken = ApiToken & { token: string }

const tokensKey = ['api-tokens'] as const

export function useApiTokens() {
  return useQuery({ queryKey: tokensKey, queryFn: () => api<ApiToken[]>('/auth/tokens/') })
}

export function useCreateApiToken() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (data: { name: string; collection_ids: string[] | null }) =>
      api<NewApiToken>('/auth/tokens/', { method: 'POST', body: JSON.stringify(data) }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: tokensKey }),
  })
}

export function useRevokeApiToken() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api<void>(`/auth/tokens/${id}/`, { method: 'DELETE' }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: tokensKey }),
  })
}

/** Changes what a connected app may do, or what any token reaches. */
export function useUpdateToken(id: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (changes: Partial<Pick<ApiToken, 'permissions' | 'collection_ids'>>) =>
      api<ApiToken>(`/auth/tokens/${id}/`, {
        method: 'PATCH',
        body: JSON.stringify(changes),
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: tokensKey }),
  })
}

/** Who asks to connect through "Sign in to BrainBro", for the authorize page. */
export type AuthorizationAsk = {
  client_name: string
  redirect_host: string
  // It goes back to this same computer.
  local: boolean
  logo: string
}

/** The app's query, checked: an unknown app or return address is an error. */
export function useAuthorizationAsk(query: string) {
  return useQuery({
    queryKey: ['oauth-authorize', query],
    queryFn: () => api<AuthorizationAsk>(`/auth/oauth/authorize/?${query}`),
    retry: false,
  })
}

/** Allow or cancel: the answer is where to send the browser back to the app. */
export function useAnswerAuthorization(query: string) {
  return useMutation({
    mutationFn: ({
      allow,
      permissions,
      collection_ids,
    }: {
      allow: boolean
      permissions?: Permission[]
      collection_ids?: string[] | null
    }) =>
      api<{ redirect_to: string }>('/auth/oauth/authorize/', {
        method: 'POST',
        // Last, so nothing in the app's query can stand in for the user's choice.
        body: JSON.stringify({
          ...Object.fromEntries(new URLSearchParams(query)),
          allow,
          permissions,
          collection_ids,
        }),
      }),
    onSuccess: ({ redirect_to }) => window.location.assign(redirect_to),
  })
}
