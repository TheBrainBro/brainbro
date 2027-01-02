import { useMutation, useQueryClient } from '@tanstack/react-query'

import { type Session, sessionKey } from '../auth/session'
import { api } from '../lib/api'

/** BrainBro's own repository: stars go to the project, whatever server runs it. */
export const REPOSITORY = 'https://github.com/TheBrainBro/brainbro'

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

export type StarAnswer = 'starred' | 'later'

/** Remembers on the server what the user chose when asked for a star on GitHub. */
export function useAnswerStar() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (answer: StarAnswer) =>
      api<void>('/auth/star/', { method: 'POST', body: JSON.stringify({ answer }) }),
    onMutate: () =>
      queryClient.setQueryData<Session>(sessionKey, (session) =>
        session ? { ...session, ask_for_star: false } : session,
      ),
  })
}
