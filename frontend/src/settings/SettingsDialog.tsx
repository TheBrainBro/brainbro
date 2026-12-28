import {
  Bot,
  FolderInput,
  Globe,
  HardDrive,
  Languages,
  Mail,
  PackageOpen,
  Palette,
  Send,
  Server,
  Settings,
  UserPlus,
  UserRound,
  X,
  type LucideIcon,
} from 'lucide-react'
import { useEffect, useMemo, useRef, useState, type ComponentType } from 'react'
import { Link, Navigate, useNavigate } from 'react-router'

import { AddressPanel } from '../address/AddressPanel'
import { useSession } from '../auth/session'
import { BlogsPanel } from '../blogs/BlogsPanel'
import { EmailPanel } from '../email/EmailPanel'
import { SampleContentPanel } from './SampleContentPanel'
import { ExportPanel } from '../exports/ExportPanel'
import { useT, type MessageKey } from '../i18n/i18n'
import { ImportPanel } from '../imports/ImportPanel'
import { InvitationsPanel } from '../invitations/InvitationsPanel'
import type { DialogState } from '../layout/accountDialog'
import { LanguagePanel } from './LanguagePanel'
import { TelegramPanel } from '../telegram/TelegramPanel'
import { AppearancePanel } from '../theme/AppearancePanel'
import { ProfilePanel } from './ProfilePanel'
import { SettingsFooterSlot, SettingsNavigation } from './navigation'
import { StoragePanel } from '../storage/StoragePanel'
import { TokensPanel } from '../tokens/TokensPanel'

type Page = { id: string; label: MessageKey; icon: LucideIcon; Panel: ComponentType }

const groups: { label: MessageKey; pages: Page[] }[] = [
  {
    label: 'settings.groups.app',
    pages: [
      { id: 'profile', label: 'settings.pages.profile', icon: UserRound, Panel: ProfilePanel },
      { id: 'appearance', label: 'settings.pages.appearance', icon: Palette, Panel: AppearancePanel },
      { id: 'language', label: 'settings.pages.language', icon: Languages, Panel: LanguagePanel },
      { id: 'blogs', label: 'settings.pages.blogs', icon: Globe, Panel: BlogsPanel },
      { id: 'sample-content', label: 'settings.pages.sampleContent', icon: PackageOpen, Panel: SampleContentPanel },
    ],
  },
  {
    label: 'settings.groups.data',
    pages: [
      { id: 'import', label: 'settings.pages.import', icon: FolderInput, Panel: ImportPanel },
      { id: 'export', label: 'settings.pages.export', icon: PackageOpen, Panel: ExportPanel },
      { id: 'storage', label: 'settings.pages.storage', icon: HardDrive, Panel: StoragePanel },
    ],
  },
  {
    label: 'settings.groups.integrations',
    pages: [
      { id: 'telegram', label: 'settings.pages.telegram', icon: Send, Panel: TelegramPanel },
      { id: 'assistants', label: 'settings.pages.assistants', icon: Bot, Panel: TokensPanel },
    ],
  },
]

// Admins only: the server's own settings, inviting people to it, and how it sends email.
const adminGroup = {
  label: 'settings.groups.server' as MessageKey,
  pages: [
    { id: 'general', label: 'settings.pages.general', icon: Server, Panel: AddressPanel },
    { id: 'invitations', label: 'settings.pages.invitations', icon: UserPlus, Panel: InvitationsPanel },
    { id: 'email', label: 'settings.pages.email', icon: Mail, Panel: EmailPanel },
  ] as Page[],
}

/** Import, export, integrations and appearance: a list of pages on the side, the open one next to it. */
export function SettingsDialog({
  page: openId,
  state,
  onClose,
}: {
  page?: string
  state: DialogState | null
  onClose: () => void
}) {
  const navigate = useNavigate()
  const t = useT()
  const close = useRef<HTMLButtonElement>(null)
  useEffect(() => close.current?.focus(), [])
  const { data: session } = useSession()
  const shown = useMemo(() => {
    const visibleGroups = groups
      .map((group) => ({
        ...group,
        pages: group.pages.filter(
          (page) => page.id !== 'sample-content' || session?.has_sample_content,
        ),
      }))
      .filter((group) => group.pages.length > 0)
    return session?.user?.is_staff ? [...visibleGroups, adminGroup] : visibleGroups
  }, [session?.has_sample_content, session?.user?.is_staff])
  const [footer, setFooter] = useState<HTMLDivElement | null>(null)
  const pages = useMemo(() => shown.flatMap((group) => group.pages), [shown])
  const page = pages.find((page) => page.id === openId) ?? pages[0]

  // Direct links and Back can select an off-screen tab on small screens.
  const activeTab = useRef<HTMLAnchorElement>(null)
  useEffect(() => {
    activeTab.current?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }, [page.id])

  const nextState = state && { ...state, depth: state.depth + 1 }
  function openPage(id: string) {
    if (id !== openId) navigate(`/settings/${id}`, { state: nextState })
  }

  return (
    <>
      {/* Bare /settings, unavailable admin pages and removed sample content. */}
      {openId !== page.id && <Navigate to={`/settings/${page.id}`} replace state={state} />}
      <div className="backdrop" onMouseDown={onClose} />
      <div className="pointer-events-none fixed inset-0 z-50 flex items-start justify-center p-4 pt-[6vh]">
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="settings-title"
          className="popover pointer-events-auto flex h-[min(88vh,52rem)] w-full max-w-3xl flex-col"
          // Keys stop here: the page's own shortcuts don't see them.
          onKeyDown={(event) => {
            event.stopPropagation()
            if (event.key === 'Escape') onClose()
          }}
        >
          <div className="flex items-center gap-2 border-b border-zinc-200 px-5 py-3 dark:border-zinc-800">
            <Settings className="size-5 text-accent-500" aria-hidden="true" />
            <h2 id="settings-title" className="mr-auto font-semibold">
              {t('settings.title')}
            </h2>
            <button
              ref={close}
              type="button"
              aria-label={t('common.close')}
              className="button-icon size-8"
              onClick={onClose}
            >
              <X className="size-4" aria-hidden="true" />
            </button>
          </div>

          <div className="flex min-h-0 flex-1 flex-col sm:flex-row">
            <nav
              aria-label={t('settings.title')}
              className="flex shrink-0 gap-1 overflow-x-auto border-b border-zinc-200 p-2 sm:w-52 sm:flex-col sm:border-r sm:border-b-0 dark:border-zinc-800"
            >
              {shown.map((group) => (
                <div key={group.label} className="flex shrink-0 gap-1 sm:flex-col">
                  <div className="hidden px-3 pt-2 pb-1 text-xs font-medium text-zinc-500 sm:block">
                    {t(group.label)}
                  </div>
                  {group.pages.map(({ id, label, icon: Icon }) => (
                    <Link
                      key={id}
                      ref={id === page.id ? activeTab : undefined}
                      to={`/settings/${id}`}
                      replace={id === page.id}
                      state={id === page.id ? state : nextState}
                      aria-current={id === page.id ? 'page' : undefined}
                      className="menu-item w-auto shrink-0 whitespace-nowrap sm:w-full aria-[current=page]:bg-zinc-100 aria-[current=page]:font-medium aria-[current=page]:text-zinc-900 dark:aria-[current=page]:bg-zinc-800 dark:aria-[current=page]:text-zinc-100"
                    >
                      <Icon className="size-4" aria-hidden="true" />
                      {t(label)}
                    </Link>
                  ))}
                </div>
              ))}
            </nav>

            <div className="flex min-h-0 min-w-0 flex-1 flex-col">
              <section aria-labelledby="settings-page-title" className="min-h-0 flex-1 overflow-y-auto p-5">
                <h3 id="settings-page-title" className="mb-2 font-semibold">
                  {t(page.label)}
                </h3>
                <SettingsNavigation.Provider value={openPage}>
                  <SettingsFooterSlot.Provider value={footer}>
                    {/* A new page, a new panel: its footer leaves with it. */}
                    <page.Panel key={page.id} />
                  </SettingsFooterSlot.Provider>
                </SettingsNavigation.Provider>
              </section>
              {/* Filled by the open page's SettingsFooter, hidden when it has none. */}
              <div
                ref={setFooter}
                className="flex flex-wrap items-center justify-end gap-x-3 gap-y-2 border-t border-zinc-200 px-5 py-3 empty:hidden dark:border-zinc-800"
              />
            </div>
          </div>
        </div>
      </div>
    </>
  )
}
