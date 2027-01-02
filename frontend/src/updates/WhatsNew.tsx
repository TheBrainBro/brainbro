import { Sparkles, Star, X } from 'lucide-react'
import { useState } from 'react'

import { useSession } from '../auth/session'
import { useT } from '../i18n/i18n'
import { REPOSITORY, type StarAnswer, useAnswerStar, useMarkVersionSeen } from './updates'

/** A computer with a mouse. Phones and tablets are never asked for a star. */
const POINTER = '(hover: hover) and (pointer: fine)'

/**
 * After an update, once per user: the version they have now, with a link to
 * what changed in it. Opening the link or closing it is the same "seen".
 * Then, when the server says so, one quiet ask for a star on GitHub in its
 * place: it only ever follows the news, so it never interrupts anything.
 */
export function WhatsNew() {
  const t = useT()
  const { data: session } = useSession()
  const markSeen = useMarkVersionSeen()
  const [askingForStar, setAskingForStar] = useState(false)
  const update = session?.updated_to

  if (askingForStar) return <StarAsk onDone={() => setAskingForStar(false)} />
  if (!update) return null

  const seen = () => {
    if (session?.ask_for_star && window.matchMedia(POINTER).matches) setAskingForStar(true)
    markSeen.mutate()
  }

  return (
    <div
      role="region"
      aria-label={t('updates.whatsNew')}
      className="welcome-rise fixed bottom-[max(1rem,env(safe-area-inset-bottom))] left-4 z-40 flex max-w-[calc(100vw-6rem)] items-center gap-2.5 rounded-full border border-zinc-200 bg-white p-1 pl-1 shadow-lg md:bottom-6 md:left-6 dark:border-zinc-700 dark:bg-zinc-900"
    >
      <span className="flex size-9 shrink-0 items-center justify-center rounded-full bg-accent-100 text-accent-700 dark:bg-accent-950 dark:text-accent-300">
        <Sparkles className="size-4" aria-hidden="true" />
      </span>
      <span className="min-w-0">
        <span className="block truncate text-sm font-medium">
          {t('updates.updatedTo', { version: update.version })}
        </span>
        <a
          href={update.url}
          target="_blank"
          rel="noreferrer"
          className="block text-xs text-accent-700 underline-offset-2 hover:underline dark:text-accent-300"
          onClick={seen}
        >
          {t('updates.seeWhatsNew')}
        </a>
      </span>
      <button type="button" aria-label={t('common.close')} className="button-icon mr-0.5 size-7 shrink-0" onClick={seen}>
        <X className="size-4" aria-hidden="true" />
      </button>
    </div>
  )
}

/** "Is BrainBro pulling its weight?": Star on GitHub, or Maybe later. Either answer is kept. */
function StarAsk({ onDone }: { onDone: () => void }) {
  const t = useT()
  const answerStar = useAnswerStar()
  const answer = (choice: StarAnswer) => {
    answerStar.mutate(choice)
    onDone()
  }

  return (
    <div
      role="region"
      aria-label={t('updates.starHeadline')}
      className="welcome-rise fixed bottom-6 left-6 z-40 w-80 rounded-2xl border border-zinc-200 bg-white p-4 shadow-lg dark:border-zinc-700 dark:bg-zinc-900"
    >
      <div className="flex items-start gap-3">
        <span className="flex size-9 shrink-0 items-center justify-center rounded-full bg-accent-100 text-accent-700 dark:bg-accent-950 dark:text-accent-300">
          <Star className="size-4" aria-hidden="true" />
        </span>
        <div className="min-w-0">
          <p className="text-sm font-medium">{t('updates.starHeadline')}</p>
          <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">{t('updates.starBody')}</p>
        </div>
      </div>
      <div className="mt-3 flex justify-end gap-2">
        <button type="button" className="button-ghost" onClick={() => answer('later')}>
          {t('updates.notNow')}
        </button>
        <a
          href={REPOSITORY}
          target="_blank"
          rel="noreferrer"
          className="button-primary"
          onClick={() => answer('starred')}
        >
          {t('updates.starOnGitHub')}
        </a>
      </div>
    </div>
  )
}
