import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
  type QueryClient,
} from '@tanstack/react-query'

import { api } from '../lib/api'
import type { LinkPreview } from '../lib/linkPreviews'
import type { NoteTitle } from '../notes/wikilinks'
import { moveCollection } from './collectionTree'

export type ItemKind = 'note' | 'link' | 'image' | 'file' | 'audio' | 'album'
export type ItemStatus = 'inbox' | 'organized' | 'archived'
export type PreviewStatus = '' | 'pending' | 'ready' | 'failed'

export type ItemMetadata = {
  // Links
  title?: string
  description?: string
  site_name?: string
  author?: string
  favicon_url?: string
  final_url?: string
  image_url?: string
  preview_error?: string
  // Uploads (images, audio and files)
  filename?: string
  mime?: string
  size?: number
  width?: number
  height?: number
}

export type Item = {
  id: string
  kind: ItemKind
  is_sample?: boolean
  status: ItemStatus
  title: string
  body: string
  url: string
  metadata: ItemMetadata
  preview_status: PreviewStatus
  preview_image_url: string | null
  file_url: string | null
  collections: string[]
  /** The album this image is in, if any (it then only shows up through it). */
  album?: string | null
  /** Albums only: their images, in order. */
  album_items?: Item[] | null
  /** Notes only: the stored copy of each image, by its `src` as in the Markdown. */
  images?: NoteImages | null
  /** Notes only: the preview of each card or embed link, by URL. */
  links?: NoteLinks | null
  /** Fingerprint of title and body, sent back as If-Match when saving. */
  version: string
  created_at: string
  updated_at: string
  /** The app that made it (its OAuth name or the token's); empty for the user. */
  created_by: string
  created_via: ItemSource
  /** Which assistant's logo goes with it; empty for the generic icon. */
  created_logo: string
  /** The same for the last edit of its content; `edited_at` is null until then. */
  edited_by: string
  edited_via: ItemSource
  edited_logo: string
  edited_at: string | null
  /** Notes only: the last part of its address, kept while unpublished. */
  public_slug: string | null
  /** When it was published; null while it isn't. */
  published_at: string | null
  /** False while unlisted: read at its address, but on no list or feed. */
  public_listed: boolean
  /** Where it is published: `/@<handle>/<slug>`, or its blog's full URL. */
  public_url: string | null
}

/** Where an item came from; empty for items from before this was recorded. */
export type ItemSource = '' | 'web' | 'telegram' | 'mcp' | 'api' | 'import'

/** A copy the app keeps of an image in a note; `url` once it is ready. */
export type NoteImage = { status: PreviewStatus; url: string | null }
export type NoteImages = Record<string, NoteImage>

/** The preview of a card or embed link in a note (see lib/linkPreviews). */
export type NoteLinks = Record<string, LinkPreview>

/** Something about the item is still being made in the background. */
export function isProcessing(item: Item) {
  return (
    item.preview_status === 'pending' ||
    Object.values(item.images ?? {}).some((image) => image.status === 'pending') ||
    Object.values(item.links ?? {}).some((link) => link.status === 'pending')
  )
}

type Page<T> = { count: number; next: string | null; previous: string | null; results: T[] }

const PAGE_SIZE = 50
const PREVIEW_POLL_MS = 2000

export const itemsKey = ['items']

export type ItemFilters = {
  status?: ItemStatus
  collection?: string
  kind?: ItemKind
  /** Search text: items with every word first, then with some (typos allowed). */
  q?: string
  /** Who made or last edited them: only the user, or an app. */
  origin?: 'mine' | 'assistants'
  /** This app made or last edited them. */
  app?: string
}

export function useItems(filters: ItemFilters) {
  return useInfiniteQuery({
    queryKey: [...itemsKey, filters],
    queryFn: ({ pageParam }) => {
      const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(pageParam) })
      if (filters.status) params.set('status', filters.status)
      if (filters.collection) params.set('collection', filters.collection)
      if (filters.kind) params.set('kind', filters.kind)
      if (filters.q) params.set('q', filters.q)
      if (filters.origin) params.set('origin', filters.origin)
      if (filters.app) params.set('app', filters.app)
      return api<Page<Item>>(`/items/?${params}`)
    },
    initialPageParam: 0,
    getNextPageParam: (last, pages) => (last.next ? pages.length * PAGE_SIZE : undefined),
    // Previews, thumbnails and note images are made in the background:
    // poll until none is pending.
    refetchInterval: (query) =>
      query.state.data?.pages.some((page) => page.results.some(isProcessing))
        ? PREVIEW_POLL_MS
        : false,
  })
}

/** Whether there is anything at all, in any state: tells a new inbox from a sorted one. */
export function useHasItems(enabled: boolean) {
  return useQuery({
    queryKey: [...itemsKey, 'any'],
    queryFn: () => api<Page<Item>>('/items/?limit=1'),
    select: (page) => page.count > 0,
    enabled,
  })
}

/** The apps that made or edited items, to filter by. */
export function useItemApps() {
  return useQuery({
    queryKey: [...itemsKey, 'apps'],
    queryFn: () => api<{ apps: string[] }>('/items/apps/'),
    select: (data) => data.apps,
  })
}

export type ContentMatch = {
  text: string
  page: number | null
  start_seconds: number | null
  end_seconds: number | null
  album_image?: string
}

/** An album's image shows up as its album, saying which image. */
export type SearchResult = { item: Item; album_image: string | null; matches?: ContentMatch[] }

/** The best matches for `q` (archived included); the last results stay while typing. */
export function useSearch(q: string) {
  return useQuery({
    queryKey: [...itemsKey, 'search', q],
    queryFn: () => api<SearchResult[]>(`/items/search/?${new URLSearchParams({ q })}`),
    enabled: Boolean(q),
    placeholderData: keepPreviousData,
  })
}

/** An item close in meaning to another, with the passage that makes it so. */
export type RelatedItem = { item: Item; passage: string }

// Its chunks are remade about a minute after it changes.
const RELATED_POLL_MS = 60_000

/** Items related to `id` by what they mean (archived included); empty without the embedder. */
export function useRelated(id: string | null) {
  return useQuery({
    queryKey: [...itemKey(id ?? ''), 'related'],
    queryFn: () => api<RelatedItem[]>(`/items/${id}/related/`),
    enabled: Boolean(id),
    refetchInterval: RELATED_POLL_MS,
  })
}

/** The titles `[[Title]]` links find notes by, in the order they are tried. */
export function useNoteTitleList() {
  return useQuery({
    queryKey: [...itemsKey, 'note-titles'],
    queryFn: () => api<NoteTitle[]>('/items/note-titles/'),
  })
}

export const itemKey = (id: string) => [...itemsKey, 'detail', id]

/**
 * One item, refetched when the window regains focus so other tabs' edits
 * show up, and while its note images are being fetched.
 */
export function useItem(id: string | undefined) {
  return useQuery({
    queryKey: itemKey(id ?? ''),
    queryFn: () => api<Item>(`/items/${id}/`),
    enabled: Boolean(id),
    refetchOnWindowFocus: true,
    refetchInterval: (query) =>
      query.state.data && isProcessing(query.state.data) ? PREVIEW_POLL_MS : false,
  })
}

/** An image pasted or dropped into a note: uploaded first, then linked by `src`. */
export type UploadedNoteImage = { id: string; src: string; status: PreviewStatus; url: string | null }

export function uploadNoteImage(file: File) {
  const form = new FormData()
  form.append('file', file)
  return api<UploadedNoteImage>('/note-images/', { method: 'POST', body: form })
}

/** Saves a note's body unless someone else saved since `version` (412, with their item). */
export function updateNoteBody(
  id: string,
  body: string,
  version: string,
  { keepalive = false } = {},
) {
  return api<Item>(`/items/${id}/`, {
    method: 'PATCH',
    body: JSON.stringify({ body }),
    headers: { 'If-Match': `"${version}"` },
    keepalive,
  })
}

/** Saves a note's separate title, rejecting a stale version just like its body. */
export function updateNoteTitle(item: Item, title: string) {
  return api<Item>(`/items/${item.id}/`, {
    method: 'PATCH',
    body: JSON.stringify({ title }),
    headers: { 'If-Match': `"${item.version}"` },
  })
}

/** A file's or image's new name; without an extension it keeps the old one. */
export function renameItem(id: string, filename: string) {
  return api<Item>(`/items/${id}/`, { method: 'PATCH', body: JSON.stringify({ filename }) })
}

/** Puts a newer copy of an item into every cached list and its detail. */
function patchCachedItem(queryClient: QueryClient, item: Item) {
  queryClient.setQueriesData({ queryKey: itemsKey }, (data: unknown) => {
    if (data && typeof data === 'object' && 'pages' in data) {
      const lists = data as InfiniteData<Page<Item>>
      return {
        ...lists,
        pages: lists.pages.map((page) => ({
          ...page,
          results: page.results.map((cached) => (cached.id === item.id ? item : cached)),
        })),
      }
    }
    return (data as Item | undefined)?.id === item.id ? item : data
  })
}

/** Saves the separate title field shown above a note's Markdown editor. */
export function useSaveNoteTitle() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ item, title }: { item: Item; title: string }) =>
      updateNoteTitle(item, title),
    onSuccess: (item) => patchCachedItem(queryClient, item),
    onError: () => queryClient.invalidateQueries({ queryKey: itemsKey }),
  })
}

/** Saves a new body from a card (ticking a task), shown at once. */
export function useSaveNoteBody() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ item, body }: { item: Item; body: string }) =>
      updateNoteBody(item.id, body, item.version),
    onMutate: ({ item, body }) => patchCachedItem(queryClient, { ...item, body }),
    onSuccess: (saved) => patchCachedItem(queryClient, saved),
    // Changed elsewhere (412) or failed: show what the server has.
    onError: () => queryClient.invalidateQueries({ queryKey: itemsKey }),
  })
}

export type Visibility = 'private' | 'unlisted' | 'public'

/** Makes a note public or unlisted at `/@<handle>/<slug>` (or on its blog), or private again. */
export function usePublication() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ id, visibility }: { id: string; visibility: Visibility }) =>
      api<Item>(
        `/items/${id}/publication/`,
        visibility === 'private'
          ? { method: 'DELETE' }
          : { method: 'PUT', body: JSON.stringify({ listed: visibility === 'public' }) },
      ),
    onSuccess: (item) => {
      patchCachedItem(queryClient, item)
      void queryClient.invalidateQueries({ queryKey: pageKey(item.id) })
    },
  })
}

/**
 * A public note's page: its address and how it shows in search results and
 * shared links. Empty values take the `defaults`; `preview` is the result.
 * `image` is the `src` of one of the note's images, or "none".
 */
export type PageSettings = {
  slug: string | null
  /** What comes before the slug: `/@<handle>/`, or its blog's `https://<host>/`. */
  address: string
  title: string
  description: string
  image: string
  defaults: { title: string; description: string; image: string | null }
  preview: { title: string; description: string; image_url: string | null }
}

export type PageChanges = Partial<Pick<PageSettings, 'slug' | 'title' | 'description' | 'image'>>

const pageKey = (id: string) => [...itemKey(id), 'page']

export function usePageSettings(id: string) {
  return useQuery({
    queryKey: pageKey(id),
    queryFn: () => api<PageSettings>(`/items/${id}/page/`),
  })
}

/** Saves page settings; rejects with the reason when the slug is taken or not an address. */
export function useSavePage(id: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (changes: PageChanges) =>
      api<PageSettings>(`/items/${id}/page/`, { method: 'PATCH', body: JSON.stringify(changes) }),
    onSuccess: (page) => {
      queryClient.setQueryData(pageKey(id), page)
      // The note's slug shows elsewhere (the link in its menu).
      void queryClient.invalidateQueries({ queryKey: itemKey(id), exact: true })
    },
  })
}

/** The list an item is moved within: a collection, or else the inbox. */
export type MoveTarget = { collection?: string }

/** Its list as cached: the same filters the inbox and collection pages ask with. */
function listKey({ collection }: MoveTarget) {
  return [...itemsKey, collection ? { collection } : { status: 'inbox' }]
}

/**
 * Puts an item right after `after` (null: on top) in the inbox or a
 * collection, shown at once.
 */
export function useMoveItem() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ id, after, collection }: { id: string; after: string | null } & MoveTarget) =>
      api<void>(`/items/${id}/move/`, {
        method: 'POST',
        body: JSON.stringify({ after, ...(collection ? { collection } : {}) }),
      }),
    onMutate: ({ id, after, collection }) => {
      queryClient.setQueryData(listKey({ collection }), (data: InfiniteData<Page<Item>> | undefined) => {
        if (!data) return data
        const all = data.pages.flatMap((page) => page.results)
        const moving = all.find((item) => item.id === id)
        if (!moving) return data
        const rest = all.filter((item) => item !== moving)
        rest.splice(after ? rest.findIndex((item) => item.id === after) + 1 : 0, 0, moving)
        // Same pages, same sizes: only the order changes.
        let start = 0
        const pages = data.pages.map((page) => {
          const results = rest.slice(start, start + page.results.length)
          start += page.results.length
          return { ...page, results }
        })
        return { ...data, pages }
      })
    },
    onSettled: (_data, _error, { collection }) =>
      queryClient.invalidateQueries({ queryKey: listKey({ collection }) }),
  })
}

export function useRefreshPreview() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api<Item>(`/items/${id}/refresh-preview/`, { method: 'POST' }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: itemsKey }),
  })
}

export type TriageAction = 'organize' | 'unorganize' | 'archive' | 'inbox' | 'delete'

export type TriagePayload = { ids: string[]; action: TriageAction; collections?: string[] }

/** What `delete` answers: how many went to the trash, and their entries there (to undo). */
export type TrashResult = { deleted: number; trash: string[] }

export function triageItems(payload: TriagePayload) {
  return api<unknown>('/items/triage/', { method: 'POST', body: JSON.stringify(payload) })
}

export function useTriage() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: triageItems,
    onSuccess: (_data, { action }) => {
      queryClient.invalidateQueries({ queryKey: itemsKey })
      queryClient.invalidateQueries({ queryKey: collectionsKey })
      if (action === 'delete') queryClient.invalidateQueries({ queryKey: ['trash'] })
    },
  })
}

export type CollectionKind = 'project' | 'area' | 'resource'

export type Collection = {
  id: string
  name: string
  is_sample?: boolean
  kind: CollectionKind
  /** Hex color behind the emoji, optional. */
  color: string
  /** An emoji, optional. */
  icon: string
  /** An uploaded square image, shown instead of the emoji. */
  image_url: string | null
  /** The collection it sits in; null at the top. */
  parent: string | null
  /** Organized items directly in it, not in its subcollections. */
  item_count: number
  created_at: string
  updated_at: string
}

export const collectionsKey = ['collections']

export function useCollections() {
  return useQuery({
    queryKey: collectionsKey,
    // A personal app has few collections: one large page is enough for now.
    queryFn: () => api<Page<Collection>>('/collections/?limit=500').then((page) => page.results),
  })
}

export function useCreateCollection() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (data: { name: string; kind?: CollectionKind; parent?: string | null }) =>
      api<Collection>('/collections/', { method: 'POST', body: JSON.stringify(data) }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: collectionsKey }),
  })
}

export type CollectionChanges = Partial<
  Pick<Collection, 'name' | 'kind' | 'color' | 'icon' | 'parent'>
>

export function useUpdateCollection() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ id, ...changes }: CollectionChanges & { id: string }) =>
      api<Collection>(`/collections/${id}/`, { method: 'PATCH', body: JSON.stringify(changes) }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: collectionsKey }),
  })
}

/** Puts a collection inside `parent` (null: at the top), right after `after` there (null: first). */
export function useMoveCollection() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ id, parent, after }: { id: string; parent: string | null; after: string | null }) =>
      api<void>(`/collections/${id}/move/`, {
        method: 'POST',
        body: JSON.stringify({ parent, after }),
      }),
    onMutate: ({ id, parent, after }) =>
      queryClient.setQueryData(
        collectionsKey,
        (data: Collection[] | undefined) => data && moveCollection(data, id, parent, after),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: collectionsKey }),
  })
}

/** Sets (a square image, already small) or removes a collection's image. */
export function setCollectionImage(id: string, image: Blob | null) {
  if (!image) return api<Collection>(`/collections/${id}/image/`, { method: 'DELETE' })
  const form = new FormData()
  form.append('file', image, 'image.webp')
  return api<Collection>(`/collections/${id}/image/`, { method: 'POST', body: form })
}

/**
 * Moves a collection to the trash, with the collections inside it and the
 * items only in them.
 */
export function useDeleteCollection() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api<void>(`/collections/${id}/`, { method: 'DELETE' }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: collectionsKey })
      queryClient.invalidateQueries({ queryKey: itemsKey })
      queryClient.invalidateQueries({ queryKey: ['trash'] })
    },
  })
}

function refreshLists(queryClient: QueryClient) {
  queryClient.invalidateQueries({
    queryKey: itemsKey,
    predicate: (query) => query.queryKey[1] !== 'detail',
  })
}

export function makeAlbum(ids: string[], title = '') {
  return api<Item>('/items/albums/', {
    method: 'POST',
    body: JSON.stringify({ items: ids, title }),
  })
}

/** Keeps several images as one item, in this order. */
export function useMakeAlbum() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ ids, title }: { ids: string[]; title?: string }) => makeAlbum(ids, title),
    onSuccess: () => refreshLists(queryClient),
  })
}

/** What an album holds, in order: reorders, and images left out go back on their own. */
export function useSetAlbumItems() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ album, ids }: { album: string; ids: string[] }) =>
      api<Item>(`/items/${album}/album-items/`, {
        method: 'PUT',
        body: JSON.stringify({ items: ids }),
      }),
    onSuccess: (album) => {
      queryClient.setQueryData(itemKey(album.id), album)
      refreshLists(queryClient)
    },
  })
}

export function ungroupAlbum(album: string) {
  return api<Item[]>(`/items/${album}/ungroup/`, { method: 'POST' })
}

/** Takes an album away; its images stay, on their own. */
export function useUngroupAlbum() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ungroupAlbum,
    onSuccess: () => refreshLists(queryClient),
  })
}
