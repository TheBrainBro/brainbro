import { useMutation, useQueryClient } from '@tanstack/react-query'

import { type Session, sessionKey } from '../auth/session'
import { api } from '../lib/api'

/** Remembers on the server that the user was told about the version running. */
export function useMarkVersionSeen() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => api<void>('/auth/version-seen/', { method: 'POST' }),
    onMutate: () =>
      queryClient.setQueryData<Session>(sessionKey, (session) =>
        session ? { ...session, updated_to: null } : session,
      ),
  })
}
